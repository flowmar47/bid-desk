"""Simulated configs replay another config's recordings under their own report label."""

from pathlib import Path

from bidesk.contracts.extraction import ExtractionBody
from bidesk.contracts.provider import ProviderResult
from bidesk.core.pipeline import review_packet, review_solicitation
from bidesk.core.providers import RecordingProvider, RecordingStore, ReplayProvider
from tests.core_pipeline.pipeline_builders import (
    A1,
    C2,
    C3,
    C4,
    DEMO_SOLICITATION,
    SOURCES,
    oracle_fake,
    oracle_result,
    result,
)

FORGED_PACKET = "Q-2026-014-B02"


def forged_quote_result() -> ProviderResult:
    """A C2 answer whose total-figures quote is not on the cited line, so the verifier rejects it."""
    structured = oracle_result(FORGED_PACKET).structured
    assert structured is not None
    body = ExtractionBody.model_validate(structured)
    citation = body.total_figures.citation
    assert citation is not None
    forged = body.model_copy(
        update={
            "total_figures": body.total_figures.model_copy(
                update={"citation": citation.model_copy(update={"quote": f"{citation.quote} (forged)"})}
            )
        }
    )
    return result(forged.model_dump(mode="json"))


def record_c2_and_c3(store: RecordingStore) -> None:
    c2_fake = oracle_fake(DEMO_SOLICITATION, {FORGED_PACKET: forged_quote_result()})
    review_solicitation(DEMO_SOLICITATION, RecordingProvider(c2_fake, store), C2, SOURCES)
    review_solicitation(DEMO_SOLICITATION, RecordingProvider(oracle_fake(DEMO_SOLICITATION), store), C3, SOURCES)


def test_routed_c4_replays_only_c2_and_c3_recordings_under_its_own_label(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    record_c2_and_c3(store)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["C2", "C3"]
    sheet = review_solicitation(DEMO_SOLICITATION, ReplayProvider(store), C4, SOURCES)
    assert sheet.config_id == "C4"
    assert sheet.operating[FORGED_PACKET].escalated
    assert sum(operating.escalated for operating in sheet.operating.values()) == 1
    calls = [call for operating in sheet.operating.values() for call in operating.calls]
    assert {call.config_id for call in calls} == {"C4"}
    replayed = {call.recording_key for call in calls}
    recorded = {path.stem for path in tmp_path.glob("*/*.json")}
    assert replayed <= recorded
    assert any((tmp_path / "C3" / f"{key}.json").is_file() for key in replayed)
    assert sheet.extractions[FORGED_PACKET].total_figures.status == "FOUND"


def test_a1_replays_c2_recordings_with_the_verifier_off(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    record_c2_and_c3(store)
    sheet = review_solicitation(DEMO_SOLICITATION, ReplayProvider(store), A1, SOURCES)
    assert sheet.config_id == "A1"
    assert not any(operating.escalated for operating in sheet.operating.values())
    assert {call.config_id for operating in sheet.operating.values() for call in operating.calls} == {"A1"}
    assert sheet.extractions[FORGED_PACKET].total_figures.status == "FOUND"


def test_a_stability_repeat_is_a_separate_recording_key_under_the_recordings_config() -> None:
    first = oracle_fake(DEMO_SOLICITATION)
    review_packet(FORGED_PACKET, first, C2, SOURCES)
    repeated = oracle_fake(DEMO_SOLICITATION)
    review_packet(
        FORGED_PACKET,
        repeated,
        C2.model_copy(update={"config_id": "C2-r1", "recording_config_id": "C2", "repeat": 1}),
        SOURCES,
    )
    [original_request] = first.requests
    [repeat_request] = repeated.requests
    assert repeat_request.config_id == original_request.config_id == "C2"
    assert (original_request.repeat, repeat_request.repeat) == (0, 1)
    assert repeat_request.key() != original_request.key()
