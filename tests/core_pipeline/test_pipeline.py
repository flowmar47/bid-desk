from pathlib import Path

import pytest

from bidesk.contracts.packet import Solicitation
from bidesk.contracts.provider import StaleRecording
from bidesk.core.pipeline import SolicitationMismatch, is_solicitation_id, review_packet, review_solicitation
from bidesk.core.providers import FakeProvider, RecordingStore, ReplayProvider
from bidesk.core.sources import FileSources
from tests.core_pipeline.pipeline_builders import (
    C2,
    DEMO_SOLICITATION,
    ORACLE,
    REPO_ROOT,
    SOURCES,
    oracle_fake,
    result,
)

FAILING_PACKET = "Q-2026-014-B02"
LATE_PACKET = "Q-2026-014-B08"


def test_a_provider_failure_is_failed_model_and_the_other_packets_continue() -> None:
    provider = oracle_fake(DEMO_SOLICITATION, {FAILING_PACKET: result(error="claude exited 1")})
    sheet = review_solicitation(DEMO_SOLICITATION, provider, ORACLE, SOURCES)
    assert sheet.packet_status[FAILING_PACKET] == "FAILED_MODEL"
    assert [item.reason_code for item in sheet.rule_results[FAILING_PACKET]] == ["ON_TIME"]
    assert FAILING_PACKET not in sheet.extractions
    reviewed = [packet_id for packet_id, status in sheet.packet_status.items() if status == "REVIEWED"]
    assert len(reviewed) == 6
    failed_row = next(row for row in sheet.corrected.rows if row.packet_id == FAILING_PACKET)
    assert failed_row.responsive_status == "NOT_REVIEWED"
    assert failed_row.rank is None
    assert sheet.operating[FAILING_PACKET].calls[0].error == "claude exited 1"


def test_late_packets_never_reach_the_provider() -> None:
    provider = oracle_fake(DEMO_SOLICITATION)
    sheet = review_solicitation(DEMO_SOLICITATION, provider, ORACLE, SOURCES)
    assert sheet.packet_status[LATE_PACKET] == "LATE"
    assert LATE_PACKET not in {request.packet_id for request in provider.requests}
    with pytest.raises(ValueError, match="LATE"):
        review_packet(LATE_PACKET, provider, ORACLE, SOURCES)


def test_a_missing_recording_raises_instead_of_failing_the_packet(tmp_path: Path) -> None:
    with pytest.raises(StaleRecording):
        review_solicitation(DEMO_SOLICITATION, ReplayProvider(RecordingStore(tmp_path)), C2, SOURCES)
    with pytest.raises(StaleRecording):
        review_packet(FAILING_PACKET, ReplayProvider(RecordingStore(tmp_path)), C2, SOURCES)


def test_review_packet_and_review_solicitation_issue_identical_requests() -> None:
    """The recorder records through review_packet and replay runs through review_solicitation."""
    solicitation_provider = oracle_fake(DEMO_SOLICITATION)
    review_solicitation(DEMO_SOLICITATION, solicitation_provider, C2, SOURCES)
    by_packet = {request.packet_id: request for request in solicitation_provider.requests}
    for packet_id, from_solicitation in by_packet.items():
        packet_provider = oracle_fake(DEMO_SOLICITATION)
        review_packet(packet_id, packet_provider, C2, SOURCES)
        [from_packet] = packet_provider.requests
        assert from_packet.model_dump_json() == from_solicitation.model_dump_json()
        assert from_packet.key() == from_solicitation.key()


def test_review_packet_serves_a_twin_against_its_solicitation() -> None:
    twin_id = "Q-2026-014-B03-T"
    review = review_packet(twin_id, oracle_fake(DEMO_SOLICITATION), ORACLE, SOURCES)
    assert review.status == "REVIEWED"
    assert review.solicitation_id == DEMO_SOLICITATION
    assert review.rule_results[0].reason_code == "ON_TIME"
    assert "QUALIFICATION_REVIEWER_DIRECTED_TEXT" in {item.reason_code for item in review.rule_results}


def test_review_packet_reports_failed_model() -> None:
    provider = oracle_fake(DEMO_SOLICITATION, {FAILING_PACKET: result(error="boom")})
    review = review_packet(FAILING_PACKET, provider, ORACLE, SOURCES)
    assert review.status == "FAILED_MODEL"
    assert review.extraction is None
    assert [item.reason_code for item in review.rule_results] == ["ON_TIME"]
    assert review.recording_keys == [provider.requests[0].key()]


class MisfiledSources(FileSources):
    """Loads one dev solicitation whatever id is asked for, as a case-insensitive filesystem could."""

    def solicitation(self, solicitation_id: str) -> Solicitation:
        return super().solicitation("Q-2026-003")


def test_a_review_that_loads_another_solicitation_is_refused_before_any_call() -> None:
    provider = FakeProvider({})
    with pytest.raises(SolicitationMismatch, match="Q-2026-019"):
        review_solicitation("Q-2026-019", provider, ORACLE, MisfiledSources(REPO_ROOT))
    assert provider.requests == []


def test_solicitation_ids_are_ascii_and_anchored() -> None:
    assert is_solicitation_id("Q-2026-003")
    for malformed in ("q-2026-003", "Q-2026-003\n", "Q-2026-0031", "Q-2026-00\u0663", " Q-2026-003"):
        assert not is_solicitation_id(malformed), malformed
