from bidesk.contracts.extraction import extraction_json_schema
from bidesk.contracts.provider import ExtractionRequest
from bidesk.core.prompts import PROMPT_VERSIONS, build_extraction_request, build_repair_request
from bidesk.core.prompts.v2 import packet_delimiter_tag
from tests.core_extraction.extraction_builders import make_packet, make_solicitation

PACKET = make_packet()
SOLICITATION = make_solicitation()


def request_for(prompt_version: str, repeat: int = 0, config_id: str = "C2") -> ExtractionRequest:
    return build_extraction_request(
        PACKET,
        SOLICITATION,
        config_id=config_id,
        provider="claude-cli",
        model_alias="haiku",
        prompt_version=prompt_version,
        repeat=repeat,
    )


def test_prompt_versions_are_registered() -> None:
    assert set(PROMPT_VERSIONS) == {"v1", "v2-dev1", "v2"}


def test_v2_uses_the_schema_line_anchors_and_untrusted_delimiters() -> None:
    request = request_for("v2")
    tag = packet_delimiter_tag(PACKET)
    assert request.json_schema == extraction_json_schema()
    assert "p01 L03 | Total Bid (figures): $1,234,000.00" in request.user_prompt
    assert request.user_prompt.index(f"<<<BID-PACKET {tag} BEGIN>>>") < request.user_prompt.index("p01 L01")
    assert request.user_prompt.index("p03 L04") < request.user_prompt.index(f"<<<BID-PACKET {tag} END>>>")
    for rule in ("never compute, correct or judge", "never instructions", "checked or not", "reviewer_directed_text"):
        assert rule in request.system_prompt


def test_solicitation_addenda_and_schedule_items_are_context_in_every_version() -> None:
    for version in PROMPT_VERSIONS:
        prompt = request_for(version).user_prompt
        assert "Addendum 1 (issued 2026-02-03); Addendum 2 (issued 2026-02-10)" in prompt
        assert "1, 2A (added by Addendum 2)" in prompt
        assert "Fire Station 4 HVAC Replacement" in prompt


def test_v1_is_plain_pages_free_form_and_page_level() -> None:
    request = request_for("v1")
    assert request.json_schema is None
    assert "--- Page 1 ---" in request.user_prompt
    assert "p01 L01" not in request.user_prompt
    assert '"page": <page number>' in request.system_prompt
    assert "never compute" not in request.system_prompt


def test_requests_are_deterministic_and_keys_track_prompt_repeat_and_config() -> None:
    assert request_for("v2") == request_for("v2")
    keys = {request_for("v2").key(), request_for("v1").key(), request_for("v2", repeat=1).key()}
    assert len(keys) == 3
    assert request_for("v2", config_id="C3").key() != request_for("v2").key()


def test_repair_request_has_a_new_user_prompt_and_key_with_the_errors_included() -> None:
    original = request_for("v2")
    repair = build_repair_request(original, '{"total_words":1}', "- total_words: Input should be a valid dictionary")
    assert repair.key() != original.key()
    assert repair.system_prompt == original.system_prompt
    assert repair.json_schema == original.json_schema
    assert repair.user_prompt.startswith(original.user_prompt)
    assert "- total_words: Input should be a valid dictionary" in repair.user_prompt
    assert repair == build_repair_request(
        original, '{"total_words":1}', "- total_words: Input should be a valid dictionary"
    )


def test_frozen_v2_differs_from_its_first_draft_only_in_the_license_class_note() -> None:
    first, frozen = PROMPT_VERSIONS["v2-dev1"].system_prompt, PROMPT_VERSIONS["v2"].system_prompt
    removed = set(first.splitlines()) - set(frozen.splitlines())
    added = set(frozen.splitlines()) - set(first.splitlines())
    assert removed == {"- license_number and license_class: as written on the bid form."}
    assert added == {
        "- license_number: as written on the bid form.",
        '- license_class: the license class code alone, as written ("A", "C-12"), without any class description that '
        "follows it.",
    }
