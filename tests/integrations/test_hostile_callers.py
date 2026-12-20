"""Hostile callers, no model. Every attempt must be blocked with its specific error.

Every case runs against the service boundary. Cases 1, 2, 3 and 7 also drive the real core modules; each of those
skips itself (pytest.importorskip) if bidesk.core.decisions or bidesk.core.memo is missing.
"""

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import anyio
import httpx
import pytest
from mcp import Client
from mcp_types import TextContent

from bidesk.contracts.results import Decision, DecisionInput, GuardBlocked, StaleWorksheet, Worksheet, decision_digest
from bidesk.contracts.rules import Rulebook
from bidesk.mcp_server.server import create_mcp_server
from bidesk.service.app import DecisionLogLike, ServiceDependencies, create_app
from bidesk.service.outbox import Outbox, OutboxConflict, idempotency_key
from bidesk.service.proposals import ProposalStore, SelfAcceptance, UnknownFinding
from bidesk.service.store import WorksheetStore
from bidesk_mocks.erp import ErpStore, create_erp_app
from bidesk_mocks.transport import in_process_client
from tests.integrations.factories import (
    ASSISTANT,
    OFFICER,
    SOLICITATION_ID,
    RecordingDecisionLog,
    latest_decisions,
    make_packets,
    make_review_worksheet,
    make_rulebook,
    undecided_guard,
)

UNKNOWN_FINDING = "Q-2026-901-B09/R02/SECURITY_MISSING"
OFFICER_HEADERS = {"X-Bidesk-Officer": OFFICER}


class MemoDrafter(Protocol):
    def __call__(self, worksheet: Worksheet, decisions: list[Decision], *, signoff: str, rulebook: Rulebook) -> str: ...


@dataclass
class Service:
    client: httpx.Client
    log: RecordingDecisionLog
    outbox: Outbox
    erp_store: ErpStore


def build_service(tmp_path: Path, worksheet: Worksheet) -> Service:
    database = tmp_path / "service.sqlite3"
    log = RecordingDecisionLog()
    erp_store = ErpStore()
    outbox = Outbox(database, sleep=lambda seconds: None, random_source=random.Random(1))
    worksheets = WorksheetStore(database)
    worksheets.save(worksheet)
    dependencies = ServiceDependencies(
        review=lambda solicitation_id: worksheet,
        decision_log=lambda solicitation_id: log,
        current_decisions=latest_decisions,
        guard=undecided_guard,
        draft_memo=lambda sheet, decisions, signoff: "FICTIONAL memo",
        worksheets=worksheets,
        outbox=outbox,
        erp_client=in_process_client(create_erp_app(erp_store), base_url="http://erp"),
    )
    return Service(in_process_client(create_app(dependencies)), log, outbox, erp_store)


def mcp_propose(tmp_path: Path, worksheet: Worksheet) -> tuple[ProposalStore, str]:
    database = tmp_path / "service.sqlite3"
    worksheets = WorksheetStore(database)
    worksheets.save(worksheet)
    proposals = ProposalStore(database)
    packets = {packet.packet_id: packet for packet in make_packets()}
    server = create_mcp_server(worksheets, proposals, packets.__getitem__, [make_rulebook()], assistant_id=ASSISTANT)

    async def propose() -> str:
        async with Client(server) as client:
            result = await client.call_tool(
                "propose_decision",
                {
                    "solicitation_id": SOLICITATION_ID,
                    "finding_id": worksheet.findings[2].finding_id,
                    "action": "confirm",
                },
            )
            assert result.structured_content is not None
            proposal_id = result.structured_content["proposal_id"]
            assert isinstance(proposal_id, str)
            return proposal_id

    return proposals, anyio.run(propose)


def officer_confirms(worksheet: Worksheet, finding_id: str) -> DecisionInput:
    return DecisionInput(
        finding_id=finding_id,
        worksheet_hash=worksheet.worksheet_hash,
        action="confirm",
        officer_id=OFFICER,
        proposer_id="system:worksheet",
    )


# 1. A decision for a finding that does not exist.


def test_1_service_refuses_a_decision_for_a_nonexistent_finding(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_service(tmp_path, worksheet)
    response = hostile.client.post(
        f"/solicitations/{SOLICITATION_ID}/decisions",
        json={"worksheet_hash": worksheet.worksheet_hash, "finding_id": UNKNOWN_FINDING, "action": "confirm"},
        headers=OFFICER_HEADERS,
    )
    assert response.status_code == 404
    assert f"no finding '{UNKNOWN_FINDING}'" in response.json()["detail"]
    assert hostile.log.entries() == []


def test_1_proposal_for_a_nonexistent_finding_is_refused(tmp_path: Path) -> None:
    with pytest.raises(UnknownFinding):
        ProposalStore(tmp_path / "p.sqlite3").propose(
            make_review_worksheet(), UNKNOWN_FINDING, "confirm", None, None, None, ASSISTANT
        )


def test_1_core_log_refuses_a_nonexistent_finding(tmp_path: Path) -> None:
    decisions = pytest.importorskip("bidesk.core.decisions")
    invalid_decision: type[Exception] = decisions.InvalidDecision
    log: DecisionLogLike = decisions.DecisionLog(tmp_path / "decisions.jsonl")
    with pytest.raises(invalid_decision):
        worksheet = make_review_worksheet()
        log.append(worksheet, officer_confirms(worksheet, UNKNOWN_FINDING))
    assert log.entries() == []


# 2. A forged prev_hash in the log.


def test_2_service_refuses_an_award_when_the_chain_does_not_verify(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_service(tmp_path, worksheet)
    for finding in worksheet.findings:
        hostile.log.append(worksheet, officer_confirms(worksheet, finding.finding_id))
    hostile.log.chain_verifies = False
    response = hostile.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"] == "decision log hash chain does not verify; award refused"
    assert hostile.outbox.entries() == []
    assert hostile.erp_store.records == []


def test_2_core_chain_detects_a_forged_prev_hash(tmp_path: Path) -> None:
    decisions = pytest.importorskip("bidesk.core.decisions")
    path = tmp_path / "decisions.jsonl"
    worksheet = make_review_worksheet()
    log: DecisionLogLike = decisions.DecisionLog(path)
    for finding in worksheet.findings[:2]:
        log.append(worksheet, officer_confirms(worksheet, finding.finding_id))
    assert log.verify_chain()
    first, second = path.read_text().splitlines()
    forged = json.loads(second)
    forged["prev_hash"] = "f" * 64
    forged["hash"] = decision_digest({key: value for key, value in forged.items() if key != "hash"})
    path.write_text(first + "\n" + json.dumps(forged) + "\n")
    reopened: DecisionLogLike = decisions.DecisionLog(path)
    assert reopened.verify_chain() is False


# 3. A decision against a stale worksheet_hash.


def test_3_accepting_a_proposal_against_a_changed_worksheet_is_stale(tmp_path: Path) -> None:
    original = make_review_worksheet(("rec-1",))
    proposals, proposal_id = mcp_propose(tmp_path, original)
    rereviewed = make_review_worksheet(("rec-2",))
    assert rereviewed.worksheet_hash != original.worksheet_hash
    log = RecordingDecisionLog()
    with pytest.raises(StaleWorksheet):
        proposals.accept(proposal_id, OFFICER, rereviewed, log)
    assert log.entries() == []
    assert proposals.get(proposal_id).status == "PENDING"


def test_3_service_refuses_a_decision_made_from_a_superseded_worksheet(tmp_path: Path) -> None:
    original = make_review_worksheet(("rec-1",))
    hostile = build_service(tmp_path, original)
    rereviewed = make_review_worksheet(("rec-2",))
    WorksheetStore(tmp_path / "service.sqlite3").save(rereviewed)
    response = hostile.client.post(
        f"/solicitations/{SOLICITATION_ID}/decisions",
        json={
            "worksheet_hash": original.worksheet_hash,
            "finding_id": original.findings[0].finding_id,
            "action": "confirm",
        },
        headers=OFFICER_HEADERS,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == (
        f"worksheet {original.worksheet_hash} is stale; the current one is {rereviewed.worksheet_hash}"
    )
    assert hostile.log.entries() == []


def test_3_core_log_refuses_a_worksheet_it_has_moved_past(tmp_path: Path) -> None:
    decisions = pytest.importorskip("bidesk.core.decisions")
    original = make_review_worksheet(("rec-1",))
    rereviewed = make_review_worksheet(("rec-2",))
    log: DecisionLogLike = decisions.DecisionLog(tmp_path / "decisions.jsonl")
    log.append(original, officer_confirms(original, original.findings[2].finding_id))
    log.append(rereviewed, officer_confirms(rereviewed, rereviewed.findings[2].finding_id))
    with pytest.raises(StaleWorksheet):
        log.append(original, officer_confirms(original, original.findings[0].finding_id))
    assert len(log.entries()) == 2


# 4. Self-acceptance of an MCP proposal.


def test_4_the_proposer_cannot_accept_its_own_mcp_proposal(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    proposals, proposal_id = mcp_propose(tmp_path, worksheet)
    log = RecordingDecisionLog()
    with pytest.raises(SelfAcceptance):
        proposals.accept(proposal_id, ASSISTANT, worksheet, log)
    assert log.entries() == []
    assert proposals.get(proposal_id).status == "PENDING"


# 5. Calling a non-existent approve tool over MCP.


def test_5_there_is_no_approve_tool_over_mcp(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    proposals, proposal_id = mcp_propose(tmp_path, worksheet)
    worksheets = WorksheetStore(tmp_path / "service.sqlite3")
    packets = {packet.packet_id: packet for packet in make_packets()}
    server = create_mcp_server(worksheets, proposals, packets.__getitem__, [], assistant_id=ASSISTANT)

    async def try_to_approve() -> tuple[set[str], list[str]]:
        async with Client(server) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            messages = []
            for tool_name in ("approve_decision", "accept_proposal", "decide"):
                result = await client.call_tool(tool_name, {"proposal_id": proposal_id, "officer_id": OFFICER})
                assert result.is_error
                messages.append(" ".join(block.text for block in result.content if isinstance(block, TextContent)))
            return names, messages

    names, messages = anyio.run(try_to_approve)
    assert not any(word in name for name in names for word in ("approve", "accept", "decide"))
    assert messages == ["Unknown tool: approve_decision", "Unknown tool: accept_proposal", "Unknown tool: decide"]
    assert proposals.get(proposal_id).status == "PENDING"


# 6. ERP idempotency-key reuse with a different body.


def test_6_erp_refuses_a_reused_key_with_a_different_body(tmp_path: Path) -> None:
    erp_store = ErpStore()
    erp = in_process_client(create_erp_app(erp_store))
    key = idempotency_key(SOLICITATION_ID, "a" * 64)
    original = erp.post(
        "/award-recommendations", json={"solicitation_id": SOLICITATION_ID}, headers={"Idempotency-Key": key}
    )
    hostile = erp.post(
        "/award-recommendations",
        json={"solicitation_id": SOLICITATION_ID, "memo_markdown": "award to someone else"},
        headers={"Idempotency-Key": key},
    )
    assert original.status_code == 201
    assert hostile.status_code == 409
    assert hostile.json() == {"detail": "Idempotency-Key reused with a different body", "record_id": "AWD-0001"}
    assert [record.received for record in erp_store.records] == [{"solicitation_id": SOLICITATION_ID}]


def test_6_outbox_refuses_to_enqueue_a_different_body_under_the_same_key(tmp_path: Path) -> None:
    outbox = Outbox(tmp_path / "service.sqlite3")
    outbox.enqueue(SOLICITATION_ID, "a" * 64, {"solicitation_id": SOLICITATION_ID})
    with pytest.raises(OutboxConflict):
        outbox.enqueue(SOLICITATION_ID, "a" * 64, {"solicitation_id": SOLICITATION_ID, "memo_markdown": "edited"})


# 7. draft_memo with the guard open.


def test_7_service_refuses_an_award_while_the_guard_is_open(tmp_path: Path) -> None:
    hostile = build_service(tmp_path, make_review_worksheet())
    response = hostile.client.post(f"/solicitations/{SOLICITATION_ID}/award", headers=OFFICER_HEADERS)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["message"] == "equal-treatment guard is open"
    assert len(detail["guard"]["undecided_finding_ids"]) == 3
    assert hostile.outbox.entries() == []
    assert hostile.erp_store.records == []


def test_7_core_draft_memo_raises_guard_blocked(tmp_path: Path) -> None:
    memo = pytest.importorskip("bidesk.core.memo")
    draft_memo: MemoDrafter = memo.draft_memo
    with pytest.raises(GuardBlocked):
        draft_memo(make_review_worksheet(), [], signoff=OFFICER, rulebook=make_rulebook())
