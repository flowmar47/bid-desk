import random
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from bidesk.contracts.results import Decision, GuardResult, Worksheet
from bidesk.service.app import ServiceDependencies, create_app
from bidesk.service.outbox import Outbox, idempotency_key
from bidesk.service.store import WorksheetStore
from bidesk_mocks.erp import ErpStore, create_erp_app
from bidesk_mocks.faults import ERP_AWARD, Fault, FaultPlan
from bidesk_mocks.transport import in_process_client
from tests.integrations.factories import (
    OFFICER,
    SOLICITATION_ID,
    RecordingDecisionLog,
    build_wired_service,
    latest_decisions,
    make_review_worksheet,
    refuse_to_sleep,
    stale_error,
    undecided_guard,
    wired_dependencies,
)

OFFICER_HEADERS = {"X-Bidesk-Officer": OFFICER}


@dataclass
class Service:
    client: httpx.Client
    logs: defaultdict[str, RecordingDecisionLog]
    erp_store: ErpStore
    outbox: Outbox
    worksheet: Worksheet
    clock: list[datetime]


def render(worksheet: Worksheet, decisions: list[Decision], guard_result: GuardResult) -> str:
    banner = "clear" if guard_result.clear else f"blocked: {len(guard_result.undecided_finding_ids)} undecided"
    return f"<html><p>FICTIONAL</p><p>{worksheet.solicitation_id}</p><p>{banner}</p></html>"


def build(tmp_path: Path, erp_faults: FaultPlan | None = None, with_renderer: bool = True) -> Service:
    worksheet = make_review_worksheet()
    database = tmp_path / "service.sqlite3"
    logs: defaultdict[str, RecordingDecisionLog] = defaultdict(RecordingDecisionLog)
    erp_store = ErpStore()
    clock = [datetime(2026, 3, 12, 9, 0, tzinfo=UTC)]
    outbox = Outbox(database, sleep=refuse_to_sleep, random_source=random.Random(5), now=lambda: clock[0])
    dependencies = ServiceDependencies(
        review=lambda solicitation_id: worksheet,
        decision_log=lambda solicitation_id: logs[solicitation_id],
        current_decisions=latest_decisions,
        guard=undecided_guard,
        draft_memo=lambda sheet, decisions, signoff: f"FICTIONAL award memo for {sheet.solicitation_id} by {signoff}",
        worksheets=WorksheetStore(database),
        outbox=outbox,
        erp_client=in_process_client(create_erp_app(erp_store, erp_faults), base_url="http://erp", timeout=0.05),
        render_worksheet_html=render if with_renderer else None,
    )
    client = in_process_client(create_app(dependencies), base_url="http://service")
    return Service(client, logs, erp_store, outbox, worksheet, clock)


def decide_everything(service: Service) -> None:
    for finding in service.worksheet.findings:
        response = service.client.post(
            f"/solicitations/{SOLICITATION_ID}/decisions",
            json={
                "worksheet_hash": service.worksheet.worksheet_hash,
                "finding_id": finding.finding_id,
                "action": "confirm",
            },
            headers=OFFICER_HEADERS,
        )
        assert response.status_code == 201, response.text


def test_healthz(tmp_path: Path) -> None:
    assert build(tmp_path).client.get("/healthz").json() == {"status": "ok"}


def test_review_persists_the_worksheet(tmp_path: Path) -> None:
    service = build(tmp_path)
    assert service.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet").status_code == 404
    summary = service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS).json()
    assert summary["worksheet_hash"] == service.worksheet.worksheet_hash
    assert summary["previous_worksheet_hash"] is None
    assert summary["finding_count"] == 3
    stored = service.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet")
    assert Worksheet.model_validate_json(stored.content) == service.worksheet


def test_worksheet_html_needs_a_renderer_and_an_html_accept(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    html = service.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet", headers={"Accept": "text/html"})
    assert html.headers["content-type"].startswith("text/html")
    assert "blocked: 3 undecided" in html.text
    (tmp_path / "bare").mkdir()
    bare = build(tmp_path / "bare", with_renderer=False)
    bare.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    fallback = bare.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet", headers={"Accept": "text/html"})
    assert fallback.headers["content-type"] == "application/json"


def test_decision_identity_comes_only_from_the_header(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    finding_id = service.worksheet.findings[2].finding_id
    url = f"/solicitations/{SOLICITATION_ID}/decisions"
    body = {"worksheet_hash": service.worksheet.worksheet_hash, "finding_id": finding_id, "action": "confirm"}
    assert service.client.post(url, json=body).status_code == 401
    assert service.client.post(url, json=body, headers={"X-Bidesk-Officer": "assistant:claude"}).status_code == 403
    smuggled = service.client.post(url, json={**body, "officer_id": "officer:chief"}, headers=OFFICER_HEADERS)
    assert smuggled.status_code == 422
    accepted = service.client.post(url, json=body, headers=OFFICER_HEADERS)
    assert accepted.status_code == 201
    decision = Decision.model_validate_json(accepted.content)
    assert (decision.officer_id, decision.proposer_id) == (OFFICER, "system:worksheet")
    assert service.logs[SOLICITATION_ID].entries() == [decision]


def test_decision_errors_map_to_status_codes(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    url = f"/solicitations/{SOLICITATION_ID}/decisions"
    body = {
        "worksheet_hash": service.worksheet.worksheet_hash,
        "finding_id": service.worksheet.findings[0].finding_id,
        "action": "waive",
    }
    unknown = service.client.post(url, json={**body, "finding_id": "nope"}, headers=OFFICER_HEADERS)
    assert unknown.status_code == 404
    service.logs[SOLICITATION_ID].fail_with = ValueError("waive requires the waiver clause and a reason")
    assert service.client.post(url, json=body, headers=OFFICER_HEADERS).status_code == 422
    service.logs[SOLICITATION_ID].fail_with = stale_error()
    assert service.client.post(url, json=body, headers=OFFICER_HEADERS).status_code == 409
    assert service.logs[SOLICITATION_ID].entries() == []


def test_award_is_refused_while_the_guard_is_open(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"]["guard"]["clear"] is False
    assert service.outbox.entries() == []
    assert service.erp_store.records == []


def test_award_is_refused_when_the_decision_chain_does_not_verify(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    decide_everything(service)
    service.logs[SOLICITATION_ID].chain_verifies = False
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert "chain" in response.json()["detail"]
    assert service.erp_store.records == []


def test_each_award_request_makes_one_attempt_and_the_erp_keeps_one_record(tmp_path: Path) -> None:
    """A 429 and then a commit-then-timeout: each request reports the state after its one attempt, a request before
    the entry is due again sends nothing, and the third attempt replays the record the timed-out one committed."""
    faults = FaultPlan({ERP_AWARD: [Fault(kind="rate_limited"), Fault(kind="commit_then_timeout")]})
    service = build(tmp_path, faults)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    decide_everything(service)
    award_url = f"/solicitations/{SOLICITATION_ID}/award"
    states = []
    for advance_seconds in (0, 0, 2, 2, 0):
        service.clock[0] += timedelta(seconds=advance_seconds)
        response = service.client.post(award_url, headers=OFFICER_HEADERS)
        states.append((response.status_code, response.json()["state"], response.json()["attempts"]))
    assert states == [
        (202, "PENDING_RETRY", 1),
        (202, "PENDING_RETRY", 1),
        (202, "PENDING_RETRY", 2),
        (200, "SENT", 3),
        (200, "SENT", 3),
    ]
    assert len(service.erp_store.records) == 1
    record = service.erp_store.records[0]
    head = service.logs[SOLICITATION_ID].entries()[-1].hash
    assert record.idempotency_key == idempotency_key(SOLICITATION_ID, service.worksheet.worksheet_hash, head)
    assert record.received["decision_log_head"] == head
    assert record.received["signoff_officer_id"] == OFFICER


def test_award_conflict_at_the_erp_goes_to_a_human(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    decide_everything(service)
    head = service.logs[SOLICITATION_ID].entries()[-1].hash
    key = idempotency_key(SOLICITATION_ID, service.worksheet.worksheet_hash, head)
    erp_client = in_process_client(create_erp_app(service.erp_store), base_url="http://erp")
    erp_client.post(
        "/award-recommendations", json={"solicitation_id": SOLICITATION_ID}, headers={"Idempotency-Key": key}
    )
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 502
    assert response.json()["state"] == "FAILED_NEEDS_HUMAN"
    assert len(service.erp_store.records) == 1


def test_service_wired_to_the_core_decision_log_and_guard(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    service = build_wired_service(tmp_path, worksheet)
    client = service.client
    url = f"/solicitations/{SOLICITATION_ID}/decisions"
    first, second, material = worksheet.findings
    current = {"worksheet_hash": worksheet.worksheet_hash}
    waiver_without_reason = {**current, "finding_id": first.finding_id, "action": "waive", "clause_id": "QPC-3.12"}
    assert client.post(url, json=waiver_without_reason, headers=OFFICER_HEADERS).status_code == 422
    for body in (
        {**waiver_without_reason, "reason": "Notary block blank; affidavit signed."},
        {**current, "finding_id": second.finding_id, "action": "confirm"},
        {**current, "finding_id": material.finding_id, "action": "confirm"},
    ):
        assert client.post(url, json=body, headers=OFFICER_HEADERS).status_code == 201
    mixed = client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert mixed.status_code == 409
    assert [violation["group_key"] for violation in mixed.json()["detail"]["guard"]["violations"]] == [
        "R08:NOTARY_BLOCK_BLANK"
    ]
    aligned = {**waiver_without_reason, "reason": "Same defect as the other packet; waived alike."}
    assert (
        client.post(url, json={**aligned, "finding_id": second.finding_id}, headers=OFFICER_HEADERS).status_code == 201
    )
    award = client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert award.status_code == 200, award.text
    assert award.json()["state"] == "SENT"
    assert len(service.erp_store.records) == 1
    memo_markdown = service.erp_store.records[0].received["memo_markdown"]
    assert isinstance(memo_markdown, str) and "FICTIONAL" in memo_markdown


def test_review_needs_an_officer_and_a_well_formed_solicitation_id(tmp_path: Path) -> None:
    service = build(tmp_path)
    url = f"/solicitations/{SOLICITATION_ID}/review"
    assert service.client.post(url).status_code == 401
    assert service.client.post(url, headers={"X-Bidesk-Officer": "officer:"}).status_code == 403
    assert service.client.post(url, headers={"X-Bidesk-Officer": "officer:ada lindqvist"}).status_code == 403
    for malformed in ("q-2026-901", "Q-2026-9011", "Q-2026-90\u0661", "..%2Fetc"):
        response = service.client.post(f"/solicitations/{malformed}/review", headers=OFFICER_HEADERS)
        assert response.status_code in (404, 422), malformed
        assert response.status_code != 200
    assert service.client.get("/solicitations/q-2026-901/worksheet").status_code == 422
    assert service.outbox.entries() == []


def test_a_review_that_loads_another_solicitation_is_refused(tmp_path: Path) -> None:
    other = make_review_worksheet().model_copy(update={"solicitation_id": "Q-2026-902"})
    service = build_wired_service(tmp_path, make_review_worksheet())
    service.reviews.append(other)
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert service.worksheets.solicitation_ids() == [SOLICITATION_ID]


def test_an_outbox_entry_naming_another_worksheet_is_refused_not_returned_as_sent(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    service = build_wired_service(tmp_path, worksheet)
    for finding in worksheet.findings:
        body = {"worksheet_hash": worksheet.worksheet_hash, "finding_id": finding.finding_id, "action": "confirm"}
        decided = service.client.post(f"/solicitations/{SOLICITATION_ID}/decisions", json=body, headers=OFFICER_HEADERS)
        assert decided.status_code == 201
    entry = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS).json()
    assert entry["state"] == "SENT"
    with sqlite3.connect(tmp_path / "service.sqlite3") as connection:
        stored = connection.execute(
            "SELECT payload FROM outbox WHERE idempotency_key = ?", (entry["idempotency_key"],)
        ).fetchone()[0]
        connection.execute(
            "UPDATE outbox SET payload = ? WHERE idempotency_key = ?",
            (stored.replace(worksheet.worksheet_hash, "e" * 64), entry["idempotency_key"]),
        )
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert "names a different worksheet" in response.json()["detail"]


def test_the_lifespan_drainer_retries_a_waiting_award_one_attempt_per_tick(tmp_path: Path) -> None:
    """The drainer's own 429 is recorded and retried on a later tick once the clock passes it, never slept out."""
    worksheet = make_review_worksheet()
    reviews = [worksheet]
    erp_store = ErpStore()
    faults = FaultPlan(
        {
            ERP_AWARD: [
                Fault(kind="rate_limited", retry_after_seconds=30),
                Fault(kind="rate_limited", retry_after_seconds=1),
            ]
        }
    )
    clock = [datetime(2026, 3, 12, 9, 0, tzinfo=UTC)]
    sleeps: list[float] = []
    dependencies = replace(
        wired_dependencies(tmp_path, reviews, erp_store, faults),
        outbox=Outbox(tmp_path / "service.sqlite3", sleep=sleeps.append, now=lambda: clock[0]),
        outbox_drain_interval_seconds=0.02,
    )
    dependencies.worksheets.save(worksheet)

    def outcomes_reach(expected: list[str]) -> list[str]:
        deadline = time.monotonic() + 5
        while (outcomes := [attempt.outcome for attempt in dependencies.outbox.attempts(key)]) != expected:
            if time.monotonic() > deadline:
                return outcomes
            time.sleep(0.02)
        return outcomes

    with TestClient(create_app(dependencies)) as client:
        for finding in worksheet.findings:
            body = {"worksheet_hash": worksheet.worksheet_hash, "finding_id": finding.finding_id, "action": "confirm"}
            decided = client.post(f"/solicitations/{SOLICITATION_ID}/decisions", json=body, headers=OFFICER_HEADERS)
            assert decided.status_code == 201
        waiting = client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
        assert (waiting.status_code, waiting.json()["state"], waiting.json()["attempts"]) == (202, "PENDING_RETRY", 1)
        key = waiting.json()["idempotency_key"]
        clock[0] += timedelta(seconds=31)
        assert outcomes_reach(["429", "429"]) == ["429", "429"]
        clock[0] += timedelta(seconds=2)
        assert outcomes_reach(["429", "429", "201"]) == ["429", "429", "201"]
    assert dependencies.outbox.require(key).state == "SENT"
    assert sleeps == []
    assert len(erp_store.records) == 1


def test_an_award_never_delivers_another_solicitations_waiting_entries(tmp_path: Path) -> None:
    service = build(tmp_path)
    other = service.outbox.enqueue(
        "Q-2026-902", "c" * 64, "d" * 64, {"solicitation_id": "Q-2026-902", "worksheet_hash": "c" * 64}
    )
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    decide_everything(service)
    award = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert (award.status_code, award.json()["attempts"]) == (200, 1)
    untouched = service.outbox.require(other.idempotency_key)
    assert (untouched.state, untouched.attempts) == ("PENDING", 0)
    assert [record.received["solicitation_id"] for record in service.erp_store.records] == [SOLICITATION_ID]
