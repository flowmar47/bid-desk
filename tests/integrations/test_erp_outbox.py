import random
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import JsonValue
from starlette.types import ASGIApp

from bidesk.contracts.base import GENESIS_HASH, canonical_json, sha256_hex
from bidesk.service.outbox import Outbox, OutboxConflict, idempotency_key
from bidesk_mocks.erp import ErpStore, create_erp_app
from bidesk_mocks.faults import ERP_AWARD, Fault, FaultPlan
from bidesk_mocks.transport import InProcessTransport, in_process_client
from tests.integrations.factories import refuse_to_sleep

HEAD = "a" * 64
WORKSHEET_HASH = "b" * 64
PAYLOAD: dict[str, JsonValue] = {
    "solicitation_id": "Q-2026-901",
    "worksheet_hash": WORKSHEET_HASH,
    "memo_markdown": "FICTIONAL memo",
    "head": HEAD,
}


class SimulatedCrash(BaseException):
    """Raised after the ERP has answered, before the outbox can record the answer."""


class CrashAfterResponse(InProcessTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        super().handle_request(request)
        raise SimulatedCrash


def erp(faults: FaultPlan | None = None) -> tuple[ErpStore, ASGIApp]:
    store = ErpStore()
    return store, create_erp_app(store, faults)


def outbox_at(path: Path, sleeps: list[float] | None = None) -> Outbox:
    return Outbox(path, sleep=(sleeps if sleeps is not None else []).append, random_source=random.Random(11))


def test_erp_replays_same_key_same_body_and_rejects_a_different_body() -> None:
    store, app = erp()
    client = in_process_client(app, base_url="http://erp")
    first = client.post("/award-recommendations", json=PAYLOAD, headers={"Idempotency-Key": "k1"})
    reordered = dict(reversed(list(PAYLOAD.items())))
    replay = client.post("/award-recommendations", json=reordered, headers={"Idempotency-Key": "k1"})
    conflict = client.post(
        "/award-recommendations", json={**PAYLOAD, "memo_markdown": "edited"}, headers={"Idempotency-Key": "k1"}
    )
    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert conflict.status_code == 409
    assert len(store.records) == 1


def test_erp_requires_an_idempotency_key() -> None:
    store, app = erp()
    response = in_process_client(app).post("/award-recommendations", json=PAYLOAD)
    assert response.status_code == 400
    assert store.records == []


def test_idempotency_key_is_sha256_of_solicitation_worksheet_and_head() -> None:
    assert idempotency_key("Q-2026-901", WORKSHEET_HASH, HEAD) == sha256_hex(
        canonical_json(["Q-2026-901", WORKSHEET_HASH, HEAD])
    )
    assert idempotency_key("Q-2026-901", WORKSHEET_HASH, GENESIS_HASH) != idempotency_key(
        "Q-2026-902", WORKSHEET_HASH, GENESIS_HASH
    )
    assert idempotency_key("Q-2026-901", WORKSHEET_HASH, GENESIS_HASH) != idempotency_key(
        "Q-2026-901", "c" * 64, GENESIS_HASH
    )


def test_enqueue_is_idempotent_and_refuses_a_different_payload(tmp_path: Path) -> None:
    outbox = outbox_at(tmp_path / "service.sqlite3")
    first = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    again = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, dict(reversed(list(PAYLOAD.items()))))
    assert first == again
    assert first.state == "PENDING"
    with pytest.raises(OutboxConflict):
        outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, {**PAYLOAD, "memo_markdown": "edited"})


def test_drain_sends_once_and_marks_sent(tmp_path: Path) -> None:
    store, app = erp()
    outbox = outbox_at(tmp_path / "service.sqlite3")
    entry = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [sent] = outbox.drain(in_process_client(app))
    assert sent.state == "SENT"
    assert sent.response is not None and sent.response["record_id"] == "AWD-0001"
    assert outbox.drain(in_process_client(app)) == []
    assert len(store.records) == 1
    assert store.records[0].idempotency_key == entry.idempotency_key


def test_rate_limit_then_commit_then_timeout_produces_one_record(tmp_path: Path) -> None:
    faults = FaultPlan(
        {ERP_AWARD: [Fault(kind="rate_limited", retry_after_seconds=1), Fault(kind="commit_then_timeout")]}
    )
    store, app = erp(faults)
    sleeps: list[float] = []
    outbox = outbox_at(tmp_path / "service.sqlite3", sleeps)
    entry = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [result] = outbox.drain(in_process_client(app, timeout=0.05))
    assert result.state == "SENT"
    assert result.attempts == 3
    assert [attempt.outcome for attempt in outbox.attempts(entry.idempotency_key)] == ["429", "timeout", "201"]
    assert outbox.attempts(entry.idempotency_key)[-1].detail == "replayed by ERP"
    assert sleeps[0] >= 1
    assert len(store.records) == 1


def test_crash_between_send_and_state_update_does_not_duplicate(tmp_path: Path) -> None:
    store, app = erp()
    database = tmp_path / "service.sqlite3"
    entry = outbox_at(database).enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    crashing = httpx.Client(transport=CrashAfterResponse(app), base_url="http://erp")
    with pytest.raises(SimulatedCrash):
        outbox_at(database).drain(crashing)
    assert len(store.records) == 1
    restarted = outbox_at(database)
    assert restarted.require(entry.idempotency_key).state == "PENDING"
    assert [attempt.outcome for attempt in restarted.attempts(entry.idempotency_key)] == ["started"]
    [result] = restarted.drain(in_process_client(app))
    assert result.state == "SENT"
    assert result.attempts == 2
    assert len(store.records) == 1


def test_conflict_from_erp_goes_to_a_human(tmp_path: Path) -> None:
    store, app = erp()
    key = idempotency_key("Q-2026-901", WORKSHEET_HASH, HEAD)
    in_process_client(app).post(
        "/award-recommendations", json={"solicitation_id": "Q-2026-901"}, headers={"Idempotency-Key": key}
    )
    outbox = outbox_at(tmp_path / "service.sqlite3")
    outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [result] = outbox.drain(in_process_client(app))
    assert result.state == "FAILED_NEEDS_HUMAN"
    assert [attempt.outcome for attempt in outbox.attempts(key)] == ["409"]
    assert len(store.records) == 1


def test_at_most_five_attempts_then_a_human(tmp_path: Path) -> None:
    faults = FaultPlan({ERP_AWARD: [Fault(kind="unavailable")] * 7})
    store, app = erp(faults)
    sleeps: list[float] = []
    outbox = outbox_at(tmp_path / "service.sqlite3", sleeps)
    entry = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [result] = outbox.drain(in_process_client(app))
    assert result.state == "FAILED_NEEDS_HUMAN"
    assert result.attempts == 5
    assert len(sleeps) == 4
    assert faults.remaining(ERP_AWARD) == 2
    assert outbox.drain(in_process_client(app)) == []
    assert [attempt.outcome for attempt in outbox.attempts(entry.idempotency_key)] == ["503"] * 5
    assert store.records == []


def test_unexpected_status_is_not_retried(tmp_path: Path) -> None:
    store, app = erp()
    outbox = outbox_at(tmp_path / "service.sqlite3")
    outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, {"worksheet_hash": WORKSHEET_HASH, "no_solicitation": True})
    [result] = outbox.drain(in_process_client(app))
    assert (result.state, result.attempts) == ("FAILED_NEEDS_HUMAN", 1)
    assert store.records == []


def test_a_late_failure_from_a_second_drainer_never_overwrites_sent(tmp_path: Path) -> None:
    """Another process records SENT while this drainer's request is in flight and then gets a 429 back."""
    database = tmp_path / "service.sqlite3"
    outbox = outbox_at(database)
    entry = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)

    def other_process_wins_then_rate_limited(request: httpx.Request) -> httpx.Response:
        with sqlite3.connect(database) as connection:
            connection.execute(
                "UPDATE outbox SET state = 'SENT', response = ? WHERE idempotency_key = ?",
                ('{"record_id":"AWD-0001"}', entry.idempotency_key),
            )
        return httpx.Response(429, headers={"Retry-After": "0"}, json={"detail": "rate limited"})

    [result] = outbox.drain(
        httpx.Client(transport=httpx.MockTransport(other_process_wins_then_rate_limited), base_url="http://erp")
    )
    assert result.state == "SENT"
    assert result.response == {"record_id": "AWD-0001"}
    assert result.attempts == 1


def test_a_long_retry_after_is_honoured_across_drains(tmp_path: Path) -> None:
    faults = FaultPlan({ERP_AWARD: [Fault(kind="rate_limited", retry_after_seconds=30)]})
    store, app = erp(faults)
    clock = [datetime(2026, 3, 12, 9, 0, tzinfo=UTC)]
    outbox = Outbox(
        tmp_path / "service.sqlite3", sleep=lambda seconds: None, random_source=random.Random(11), now=lambda: clock[0]
    )
    entry = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [waiting] = outbox.drain(in_process_client(app))
    assert (waiting.state, waiting.attempts) == ("PENDING_RETRY", 1)
    clock[0] += timedelta(seconds=10)
    assert outbox.drain(in_process_client(app)) == []
    clock[0] += timedelta(seconds=21)
    [sent] = outbox.drain(in_process_client(app))
    assert (sent.state, sent.attempts) == ("SENT", 2)
    assert [attempt.outcome for attempt in outbox.attempts(entry.idempotency_key)] == ["429", "201"]
    assert len(store.records) == 1


def test_a_single_pass_makes_one_attempt_per_due_entry_and_never_sleeps(tmp_path: Path) -> None:
    """An award for one solicitation is never held up by another solicitation's retry wait."""
    faults = FaultPlan({ERP_AWARD: [Fault(kind="rate_limited", retry_after_seconds=3)]})
    store, app = erp(faults)
    client = in_process_client(app)
    clock = [datetime(2026, 3, 12, 9, 0, tzinfo=UTC)]
    outbox = Outbox(
        tmp_path / "service.sqlite3", sleep=refuse_to_sleep, random_source=random.Random(11), now=lambda: clock[0]
    )
    waiting = outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [rate_limited] = outbox.deliver_due(client)
    assert (rate_limited.state, rate_limited.attempts) == ("PENDING_RETRY", 1)
    other = outbox.enqueue("Q-2026-902", WORKSHEET_HASH, HEAD, {**PAYLOAD, "solicitation_id": "Q-2026-902"})
    [sent] = outbox.deliver_due(client, other.idempotency_key)
    assert (sent.idempotency_key, sent.state, sent.attempts) == (other.idempotency_key, "SENT", 1)
    assert outbox.deliver_due(client) == []
    clock[0] += timedelta(seconds=4)
    [retried] = outbox.deliver_due(client)
    assert (retried.idempotency_key, retried.state, retried.attempts) == (waiting.idempotency_key, "SENT", 2)
    assert [record.idempotency_key for record in store.records] == [other.idempotency_key, waiting.idempotency_key]


def test_the_blocking_drain_releases_the_lock_while_it_waits_to_retry(tmp_path: Path) -> None:
    faults = FaultPlan({ERP_AWARD: [Fault(kind="rate_limited", retry_after_seconds=1)]})
    store, app = erp(faults)
    client = in_process_client(app)
    database = tmp_path / "service.sqlite3"
    other_key = idempotency_key("Q-2026-902", WORKSHEET_HASH, HEAD)
    delivered_meanwhile: list[str] = []

    def deliver_another_award_from_a_second_thread(seconds: float) -> None:
        other = outbox_at(database)
        other.enqueue("Q-2026-902", WORKSHEET_HASH, HEAD, {**PAYLOAD, "solicitation_id": "Q-2026-902"})
        worker = threading.Thread(
            target=lambda: delivered_meanwhile.extend(entry.state for entry in other.deliver_due(client, other_key))
        )
        worker.start()
        worker.join(timeout=5)

    outbox = Outbox(database, sleep=deliver_another_award_from_a_second_thread, random_source=random.Random(11))
    outbox.enqueue("Q-2026-901", WORKSHEET_HASH, HEAD, PAYLOAD)
    [result] = outbox.drain(client)
    assert (result.state, result.attempts) == ("SENT", 2)
    assert delivered_meanwhile == ["SENT"]
    assert len(store.records) == 2
