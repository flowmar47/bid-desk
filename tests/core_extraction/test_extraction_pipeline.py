from pathlib import Path

import pytest
from pydantic import JsonValue

from bidesk.contracts.extraction import Citation, Qualification
from bidesk.contracts.provider import (
    EscalationConfig,
    ExtractionRequest,
    ProviderName,
    ProviderResult,
    ProviderUnavailable,
    StaleRecording,
)
from bidesk.core.extract import FAILED_MODEL_REASON, run_extraction
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers import FakeProvider, RecordingStore, ReplayProvider
from bidesk.core.providers.free_form import REQUIRED_KEYS
from tests.core_extraction.extraction_builders import (
    body_json,
    found,
    make_body,
    make_config,
    make_packet,
    make_result,
    make_solicitation,
)

PACKET = make_packet()
SOLICITATION = make_solicitation()
ESCALATION = EscalationConfig(config_id="C3", model_alias="sonnet", prompt_version="v2")


class SequenceProvider:
    """Answers each call with the next scripted result, or raises it, and keeps the requests it saw."""

    name: ProviderName = "fake"

    def __init__(self, results: list[ProviderResult | ProviderUnavailable]) -> None:
        self.results = results
        self.requests: list[ExtractionRequest] = []

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        self.requests.append(request)
        result = self.results.pop(0)
        if isinstance(result, ProviderUnavailable):
            raise result
        return result


def invalid_body() -> dict[str, JsonValue]:
    broken = body_json()
    broken["total_words"] = "One Million"
    return broken


def unverified_body() -> dict[str, JsonValue]:
    return body_json(
        make_body({"total_figures": found("$1,243,000.00", 1, 3, 3, "Total Bid (figures): $1,243,000.00")})
    )


def test_valid_structured_output_is_verified_and_recorded() -> None:
    provider = SequenceProvider([make_result(body_json())])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config())
    assert outcome.status == "OK"
    assert outcome.extraction is not None
    assert outcome.extraction.packet_id == PACKET.packet_id
    assert outcome.extraction.total_figures.status == "FOUND"
    assert outcome.recording_keys == [provider.requests[0].key()]
    assert outcome.calls[0].config_id == "C2"
    assert outcome.calls[0].recording_key == outcome.recording_keys[0]
    assert not outcome.schema_repair_used
    assert not outcome.escalated


def test_schema_failure_gets_exactly_one_repair_carrying_the_errors() -> None:
    provider = SequenceProvider([make_result(invalid_body()), make_result(body_json())])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config())
    assert outcome.status == "OK"
    assert outcome.schema_repair_used
    assert len(outcome.calls) == 2
    repair = provider.requests[1]
    assert repair.key() != provider.requests[0].key()
    assert "- total_words: Input should be a valid dictionary" in repair.user_prompt
    assert "https://errors.pydantic.dev" not in repair.user_prompt


def test_second_schema_failure_is_failed_model() -> None:
    provider = SequenceProvider([make_result(invalid_body()), make_result(None)])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config())
    assert outcome.status == "FAILED_MODEL"
    assert outcome.failure_reason == FAILED_MODEL_REASON == "not reviewed by model; manual review required"
    assert outcome.extraction is None
    assert outcome.schema_repair_used
    assert len(outcome.recording_keys) == 2


def test_model_failure_fails_immediately_without_a_repair() -> None:
    provider = SequenceProvider([make_result(None, error="timed out after 600s")])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config())
    assert outcome.status == "FAILED_MODEL"
    assert outcome.failure_detail == "timed out after 600s"
    assert outcome.calls[0].error == "timed out after 600s"
    assert len(provider.requests) == 1
    assert not outcome.schema_repair_used


def test_a_call_that_never_reached_a_model_propagates_instead_of_failing_the_packet() -> None:
    provider = SequenceProvider([ProviderUnavailable("claude exited 1 without a result: Not logged in")])
    with pytest.raises(ProviderUnavailable, match="Not logged in"):
        run_extraction(PACKET, SOLICITATION, provider, make_config(escalation=ESCALATION))
    assert len(provider.requests) == 1


def test_the_cli_turn_count_reaches_the_call_record() -> None:
    provider = SequenceProvider([make_result(body_json()).model_copy(update={"cli_turns": 3})])
    assert run_extraction(PACKET, SOLICITATION, provider, make_config()).calls[0].cli_turns == 3


def test_each_attempt_carries_its_own_configs_effort_into_the_repair_too() -> None:
    provider = SequenceProvider(
        [make_result(invalid_body()), make_result(unverified_body()), make_result(invalid_body()), make_result(None)]
    )
    escalation = ESCALATION.model_copy(update={"effort": "high"})
    run_extraction(PACKET, SOLICITATION, provider, make_config("C4", escalation=escalation, effort="low"))
    assert [(request.config_id, request.effort) for request in provider.requests] == [
        ("C4", "low"),
        ("C4", "low"),
        ("C3", "high"),
        ("C3", "high"),
    ]
    unpinned = SequenceProvider([make_result(body_json())])
    run_extraction(PACKET, SOLICITATION, unpinned, make_config())
    assert unpinned.requests[0].effort is None


def test_v1_free_form_output_is_parsed_leniently() -> None:
    nulls = "".join(f', "{key}": null' for key in REQUIRED_KEYS if key != "total_figures")
    text = 'Sure. {"total_figures": {"value": "$1,234,000.00", "page": 1}' + nulls + "}"
    provider = SequenceProvider([make_result(None, raw={"result": text})])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config("C1", "v1"))
    assert outcome.status == "OK"
    assert outcome.extraction is not None
    assert outcome.extraction.total_figures.status == "FOUND"
    assert outcome.extraction.total_words.status == "NOT_FOUND"
    assert provider.requests[0].json_schema is None


def test_v2_without_structured_output_never_falls_back_to_the_lenient_parser() -> None:
    text = '{"total_figures": {"value": "$1,234,000.00", "page": 1}}'
    provider = SequenceProvider([make_result(None, raw={"result": text}), make_result(None, raw={"result": "{}"})])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config())
    assert outcome.status == "FAILED_MODEL"
    assert outcome.schema_repair_used
    assert len(provider.requests) == 2
    assert "no structured output matching the extraction schema" in provider.requests[1].user_prompt
    assert text in provider.requests[1].user_prompt


def test_unverified_primary_escalates_on_the_same_provider_and_keeps_every_call() -> None:
    provider = SequenceProvider(
        [make_result(unverified_body()), make_result(body_json(), model_id="fixture-model-sonnet")]
    )
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config("C4", escalation=ESCALATION))
    assert outcome.escalated
    assert outcome.status == "OK"
    assert outcome.extraction is not None
    assert outcome.extraction.total_figures.status == "FOUND"
    assert [call.config_id for call in outcome.calls] == ["C4", "C4"]
    assert provider.requests[1].model_alias == "sonnet"
    assert provider.requests[1].config_id == "C3"
    assert outcome.recording_keys == [request.key() for request in provider.requests]


def test_failed_primary_escalates_and_an_unverified_qualification_escalates() -> None:
    failing = SequenceProvider([make_result(None, error="boom"), make_result(body_json())])
    assert run_extraction(PACKET, SOLICITATION, failing, make_config(escalation=ESCALATION)).escalated
    forged = Qualification(
        category="escalation", citation=Citation(page=3, line_start=1, line_end=1, quote="Steel escalation applies.")
    )
    qualified = body_json(make_body({"qualifications": [forged]}))
    provider = SequenceProvider([make_result(qualified), make_result(body_json())])
    assert run_extraction(PACKET, SOLICITATION, provider, make_config(escalation=ESCALATION)).escalated


def test_clean_primary_does_not_escalate() -> None:
    provider = SequenceProvider([make_result(body_json())])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config(escalation=ESCALATION))
    assert not outcome.escalated
    assert len(provider.requests) == 1


def test_disabled_verifier_keeps_unverifiable_fields_found_and_never_escalates() -> None:
    provider = SequenceProvider([make_result(unverified_body())])
    outcome = run_extraction(PACKET, SOLICITATION, provider, make_config(verifier_enabled=False, escalation=ESCALATION))
    assert outcome.extraction is not None
    assert outcome.extraction.total_figures.status == "FOUND"
    assert not outcome.escalated


def test_routed_config_replays_from_two_configs_recordings_with_no_new_calls(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)

    def request(config_id: str, alias: str) -> ExtractionRequest:
        return build_extraction_request(
            PACKET, SOLICITATION, config_id=config_id, provider="claude-cli", model_alias=alias, prompt_version="v2"
        )

    store.save(request("C2", "haiku"), make_result(unverified_body()))
    store.save(request("C3", "sonnet"), make_result(body_json(), model_id="fixture-model-sonnet"))
    outcome = run_extraction(PACKET, SOLICITATION, ReplayProvider(store), make_config("C2", escalation=ESCALATION))
    assert outcome.escalated
    assert [call.resolved_model_ids for call in outcome.calls] == [["fixture-model-haiku"], ["fixture-model-sonnet"]]


def test_missing_recording_under_replay_raises_instead_of_failing_the_packet(tmp_path: Path) -> None:
    with pytest.raises(StaleRecording):
        run_extraction(PACKET, SOLICITATION, ReplayProvider(RecordingStore(tmp_path)), make_config())


def test_fake_provider_answers_by_packet_id() -> None:
    provider = FakeProvider({PACKET.packet_id: make_result(body_json())})
    assert run_extraction(PACKET, SOLICITATION, provider, make_config()).status == "OK"
    assert len(provider.requests) == 1
