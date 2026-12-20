import random
from pathlib import Path

import httpx
import pytest
from pydantic import JsonValue
from starlette.types import ASGIApp

from bidesk.contracts.base import GENESIS_HASH, sha256_hex
from bidesk.service.outbox import Outbox, OutboxConflict, idempotency_key
from bidesk_mocks.erp import ErpStore, create_erp_app
from bidesk_mocks.faults import ERP_AWARD, Fault, FaultPlan
from bidesk_mocks.transport import InProcessTransport, in_process_client

HEAD = "a" * 64
PAYLOAD: dict[str, JsonValue] = {"solicitation_id": "Q-2026-901", "memo_markdown": "FICTIONAL memo", "head": HEAD}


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


def test_idempotency_key_is_sha256_of_solicitation_and_head() -> None:
    assert idempotency_key("Q-2026-901", HEAD) == sha256_hex("Q-2026-901" + HEAD)
    assert idempotency_key("Q-2026-901", GENESIS_HASH) != idempotency_key("Q-2026-902", GENESIS_HASH)


def test_enqueue_is_idempotent_and_refuses_a_different_payload(tmp_path: Path) -> None:
    outbox = outbox_at(tmp_path / "service.sqlite3")
    first = outbox.enqueue("Q-2026-901", HEAD, PAYLOAD)
    again = outbox.enqueue("Q-2026-901", HEAD, dict(reversed(list(PAYLOAD.items()))))
    assert first == again
    assert first.state == "PENDING"
    with pytest.raises(OutboxConflict):
        outbox.enqueue("Q-2026-901", HEAD, {**PAYLOAD, "memo_markdown": "edited"})


def test_drain_sends_once_and_marks_sent(tmp_path: Path) -> None:
    store, app = erp()
    outbox = outbox_at(tmp_path / "service.sqlite3")
    entry = outbox.enqueue("Q-2026-901", HEAD, PAYLOAD)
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
    entry = outbox.enqueue("Q-2026-901", HEAD, PAYLOAD)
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
    entry = outbox_at(database).enqueue("Q-2026-901", HEAD, PAYLOAD)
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
    key = idempotency_key("Q-2026-901", HEAD)
    in_process_client(app).post(
        "/award-recommendations", json={"solicitation_id": "Q-2026-901"}, headers={"Idempotency-Key": key}
    )
    outbox = outbox_at(tmp_path / "service.sqlite3")
    outbox.enqueue("Q-2026-901", HEAD, PAYLOAD)
    [result] = outbox.drain(in_process_client(app))
    assert result.state == "FAILED_NEEDS_HUMAN"
    assert [attempt.outcome for attempt in outbox.attempts(key)] == ["409"]
    assert len(store.records) == 1


def test_at_most_five_attempts_then_a_human(tmp_path: Path) -> None:
    faults = FaultPlan({ERP_AWARD: [Fault(kind="unavailable")] * 7})
    store, app = erp(faults)
    sleeps: list[float] = []
    outbox = outbox_at(tmp_path / "service.sqlite3", sleeps)
    entry = outbox.enqueue("Q-2026-901", HEAD, PAYLOAD)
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
    outbox.enqueue("Q-2026-901", HEAD, {"no_solicitation": True})
    [result] = outbox.drain(in_process_client(app))
    assert (result.state, result.attempts) == ("FAILED_NEEDS_HUMAN", 1)
    assert store.records == []
