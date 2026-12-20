import random
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import httpx
import pytest

from bidesk.contracts.rules import LicenseStatus
from bidesk.service.portal_client import (
    PacketIntegrityError,
    PortalError,
    PortalSources,
    PortalUnavailable,
    SubmissionMissing,
)
from bidesk.service.retry import Retrier, RetryPolicy
from bidesk_mocks.faults import PORTAL_PACKET, PORTAL_RECEIPT_LOG, PORTAL_SOLICITATION, Fault, FaultPlan
from bidesk_mocks.portal import create_portal_app
from bidesk_mocks.transport import in_process_client
from tests.integrations.factories import (
    SOLICITATION_ID,
    make_packets,
    make_receipts,
    make_solicitation,
    write_data_dir,
    write_deployment_dir,
)


class NoLicenses:
    def status(self, license_number: str, as_of: date) -> LicenseStatus | None:
        return None


@dataclass
class Harness:
    sources: PortalSources
    client: httpx.Client
    sleeps: list[float] = field(default_factory=list)
    requested: list[str] = field(default_factory=list)
    statuses: list[int] = field(default_factory=list)


def build(tmp_path: Path, faults: FaultPlan | None = None) -> Harness:
    packets = make_packets()
    data_dir = write_data_dir(tmp_path, packets, make_receipts(packets))
    client = in_process_client(create_portal_app(data_dir, faults, page_size=3), base_url="http://portal")
    sleeps: list[float] = []
    retrier = Retrier(RetryPolicy(), sleep=sleeps.append, random_source=random.Random(7))
    harness = Harness(PortalSources(client, write_deployment_dir(tmp_path), NoLicenses(), retrier), client, sleeps)
    client.event_hooks = {
        "request": [lambda request: harness.requested.append(request.url.path)],
        "response": [lambda response: harness.statuses.append(response.status_code)],
    }
    return harness


def test_solicitation_and_receipt_log_round_trip(tmp_path: Path) -> None:
    harness = build(tmp_path)
    assert harness.sources.solicitation(SOLICITATION_ID) == make_solicitation()
    receipts = harness.sources.receipt_log(SOLICITATION_ID)
    assert sorted(entry.packet_id for entry in receipts) == sorted(packet.packet_id for packet in make_packets())


def test_packet_resolves_through_listed_submission_and_verifies_digest(tmp_path: Path) -> None:
    harness = build(tmp_path)
    with pytest.raises(PortalError, match="list its solicitation first"):
        harness.sources.packet(make_packets()[0].packet_id)
    harness.sources.receipt_log(SOLICITATION_ID)
    assert harness.sources.packet(make_packets()[0].packet_id) == make_packets()[0]


def test_submissions_paginate_and_revalidate_with_etag(tmp_path: Path) -> None:
    harness = build(tmp_path)
    first = harness.sources.submissions(SOLICITATION_ID)
    second = harness.sources.submissions(SOLICITATION_ID)
    assert len(first) == 4
    assert first == second
    assert harness.statuses == [200, 200, 304, 304]
    harness.sources.packet(first[0].packet_id)


def test_retries_honour_retry_after_then_succeed(tmp_path: Path) -> None:
    faults = FaultPlan(
        {PORTAL_SOLICITATION: [Fault(kind="rate_limited", retry_after_seconds=2), Fault(kind="unavailable")]}
    )
    harness = build(tmp_path, faults)
    assert harness.sources.solicitation(SOLICITATION_ID).solicitation_id == SOLICITATION_ID
    assert harness.statuses == [429, 503, 200]
    assert len(harness.sleeps) == 2
    assert harness.sleeps[0] >= 2


def test_at_most_four_retries_then_unavailable(tmp_path: Path) -> None:
    faults = FaultPlan({PORTAL_RECEIPT_LOG: [Fault(kind="unavailable")] * 6})
    harness = build(tmp_path, faults)
    with pytest.raises(PortalUnavailable, match="HTTP 503 after 5 requests"):
        harness.sources.receipt_log(SOLICITATION_ID)
    assert len(harness.requested) == 5
    assert len(harness.sleeps) == 4
    assert faults.remaining(PORTAL_RECEIPT_LOG) == 1


def test_listed_submission_returning_404_is_a_hard_error_without_retry(tmp_path: Path) -> None:
    harness = build(tmp_path)
    harness.sources.receipt_log(SOLICITATION_ID)
    missing = make_packets()[2]
    (tmp_path / "data" / "packets" / f"{missing.packet_id}.json").unlink()
    harness.requested.clear()
    with pytest.raises(SubmissionMissing, match=missing.packet_id):
        harness.sources.packet(missing.packet_id)
    assert harness.requested == ["/submissions/SUB-003/packet"]
    assert harness.sleeps == []


def test_tampered_packet_fails_digest_check(tmp_path: Path) -> None:
    harness = build(tmp_path)
    harness.sources.receipt_log(SOLICITATION_ID)
    packet = make_packets()[0]
    tampered = packet.model_copy(update={"sha256": "0" * 64})
    (tmp_path / "data" / "packets" / f"{packet.packet_id}.json").write_text(tampered.model_dump_json())
    with pytest.raises(PacketIntegrityError):
        harness.sources.packet(packet.packet_id)


def test_timeouts_are_retried(tmp_path: Path) -> None:
    harness = build(tmp_path, FaultPlan({PORTAL_PACKET: [Fault(kind="timeout", delay_seconds=1.0)]}))
    harness.client.timeout = httpx.Timeout(0.05)
    harness.sources.receipt_log(SOLICITATION_ID)
    assert harness.sources.packet(make_packets()[1].packet_id).bidder_id == "BDR-02"
    assert len(harness.sleeps) == 1


def test_surety_snapshots_come_from_the_deployment_directory(tmp_path: Path) -> None:
    harness = build(tmp_path)
    snapshots = harness.sources.surety_snapshots()
    assert [snapshot.effective_from for snapshot in snapshots] == [date(2025, 11, 1), date(2026, 3, 1)]
    assert snapshots[1].names == ["Northgate Surety Company", "Bluefin Bonding Co"]
    assert harness.sources.deployment_dir() == tmp_path / "deployments" / "quillfield"
