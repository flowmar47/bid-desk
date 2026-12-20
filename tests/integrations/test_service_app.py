import random
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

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
    latest_decisions,
    make_review_worksheet,
    make_rulebook,
    stale_error,
    undecided_guard,
)

OFFICER_HEADERS = {"X-Bidesk-Officer": OFFICER}


@dataclass
class Service:
    client: httpx.Client
    logs: defaultdict[str, RecordingDecisionLog]
    erp_store: ErpStore
    outbox: Outbox
    worksheet: Worksheet


def render(worksheet: Worksheet, decisions: list[Decision], guard_result: GuardResult) -> str:
    banner = "clear" if guard_result.clear else f"blocked: {len(guard_result.undecided_finding_ids)} undecided"
    return f"<html><p>FICTIONAL</p><p>{worksheet.solicitation_id}</p><p>{banner}</p></html>"


def build(tmp_path: Path, erp_faults: FaultPlan | None = None, with_renderer: bool = True) -> Service:
    worksheet = make_review_worksheet()
    database = tmp_path / "service.sqlite3"
    logs: defaultdict[str, RecordingDecisionLog] = defaultdict(RecordingDecisionLog)
    erp_store = ErpStore()
    outbox = Outbox(database, sleep=lambda seconds: None, random_source=random.Random(5))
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
    return Service(client, logs, erp_store, outbox, worksheet)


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
    summary = service.client.post(f"/solicitations/{SOLICITATION_ID}/review").json()
    assert summary["worksheet_hash"] == service.worksheet.worksheet_hash
    assert summary["previous_worksheet_hash"] is None
    assert summary["finding_count"] == 3
    stored = service.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet")
    assert Worksheet.model_validate_json(stored.content) == service.worksheet


def test_worksheet_html_needs_a_renderer_and_an_html_accept(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
    html = service.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet", headers={"Accept": "text/html"})
    assert html.headers["content-type"].startswith("text/html")
    assert "blocked: 3 undecided" in html.text
    (tmp_path / "bare").mkdir()
    bare = build(tmp_path / "bare", with_renderer=False)
    bare.client.post(f"/solicitations/{SOLICITATION_ID}/review")
    fallback = bare.client.get(f"/solicitations/{SOLICITATION_ID}/worksheet", headers={"Accept": "text/html"})
    assert fallback.headers["content-type"] == "application/json"


def test_decision_identity_comes_only_from_the_header(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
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
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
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
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"]["guard"]["clear"] is False
    assert service.outbox.entries() == []
    assert service.erp_store.records == []


def test_award_is_refused_when_the_decision_chain_does_not_verify(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
    decide_everything(service)
    service.logs[SOLICITATION_ID].chain_verifies = False
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert "chain" in response.json()["detail"]
    assert service.erp_store.records == []


def test_award_pushes_once_through_rate_limit_and_commit_then_timeout(tmp_path: Path) -> None:
    faults = FaultPlan({ERP_AWARD: [Fault(kind="rate_limited"), Fault(kind="commit_then_timeout")]})
    service = build(tmp_path, faults)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
    decide_everything(service)
    first = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert first.status_code == 200, first.text
    assert (first.json()["state"], first.json()["attempts"]) == ("SENT", 3)
    second = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert second.json()["erp_record"] == first.json()["erp_record"]
    assert len(service.erp_store.records) == 1
    record = service.erp_store.records[0]
    head = service.logs[SOLICITATION_ID].entries()[-1].hash
    assert record.idempotency_key == idempotency_key(SOLICITATION_ID, head)
    assert record.received["decision_log_head"] == head
    assert record.received["signoff_officer_id"] == OFFICER


def test_award_conflict_at_the_erp_goes_to_a_human(tmp_path: Path) -> None:
    service = build(tmp_path)
    service.client.post(f"/solicitations/{SOLICITATION_ID}/review")
    decide_everything(service)
    key = idempotency_key(SOLICITATION_ID, service.logs[SOLICITATION_ID].entries()[-1].hash)
    erp_client = in_process_client(create_erp_app(service.erp_store), base_url="http://erp")
    erp_client.post(
        "/award-recommendations", json={"solicitation_id": SOLICITATION_ID}, headers={"Idempotency-Key": key}
    )
    response = service.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 502
    assert response.json()["state"] == "FAILED_NEEDS_HUMAN"
    assert len(service.erp_store.records) == 1


def test_service_wired_to_the_core_decision_log_and_guard(tmp_path: Path) -> None:
    decisions = pytest.importorskip("bidesk.core.decisions")
    guard_module = pytest.importorskip("bidesk.core.guard")
    memo = pytest.importorskip("bidesk.core.memo")
    worksheet = make_review_worksheet()
    database = tmp_path / "service.sqlite3"
    erp_store = ErpStore()
    dependencies = ServiceDependencies(
        review=lambda solicitation_id: worksheet,
        decision_log=lambda solicitation_id: decisions.DecisionLog(tmp_path / f"{solicitation_id}.jsonl"),
        current_decisions=decisions.current_decisions,
        guard=guard_module.guard,
        draft_memo=lambda sheet, current, signoff: memo.draft_memo(
            sheet, current, signoff=signoff, rulebook=make_rulebook()
        ),
        worksheets=WorksheetStore(database),
        outbox=Outbox(database, sleep=lambda seconds: None, random_source=random.Random(5)),
        erp_client=in_process_client(create_erp_app(erp_store), base_url="http://erp"),
        rejected_decision_errors=(decisions.InvalidDecision,),
        conflicting_decision_errors=(decisions.StaleWorksheet, decisions.DecisionLogCorrupt),
    )
    client = in_process_client(create_app(dependencies), base_url="http://service")
    client.post(f"/solicitations/{SOLICITATION_ID}/review")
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
    assert len(erp_store.records) == 1
    memo_markdown = erp_store.records[0].received["memo_markdown"]
    assert isinstance(memo_markdown, str) and "FICTIONAL" in memo_markdown
