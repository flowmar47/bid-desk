"""Hostile callers, no model. Every attempt must be blocked with its specific error.

The service cases run through create_app over the real core DecisionLog, guard and draft_memo (build_wired_service).
"""

import json
import threading
from pathlib import Path

import anyio
import httpx
import pytest
from mcp import Client
from mcp_types import TextContent
from pydantic import JsonValue

from bidesk.contracts.base import GENESIS_HASH
from bidesk.contracts.results import (
    Decision,
    DecisionInput,
    GuardBlocked,
    StaleWorksheet,
    Worksheet,
    decision_digest,
)
from bidesk.core.decisions import DecisionLog, InvalidDecision
from bidesk.core.memo import draft_memo
from bidesk.mcp_server.server import create_mcp_server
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
    WiredService,
    build_wired_service,
    make_packets,
    make_review_worksheet,
    make_rulebook,
    make_worksheet,
)

UNKNOWN_FINDING = "Q-2026-901-B09/R02/SECURITY_MISSING"
OFFICER_HEADERS = {"X-Bidesk-Officer": OFFICER}
DECISIONS_URL = f"/solicitations/{SOLICITATION_ID}/decisions"
AWARD_URL = f"/solicitations/{SOLICITATION_ID}/award"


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


def post_decision(service: WiredService, worksheet: Worksheet, finding_id: str) -> httpx.Response:
    body = {"worksheet_hash": worksheet.worksheet_hash, "finding_id": finding_id, "action": "confirm"}
    return service.client.post(DECISIONS_URL, json=body, headers=OFFICER_HEADERS)


def confirm_everything(service: WiredService, worksheet: Worksheet) -> None:
    for finding in worksheet.findings:
        response = post_decision(service, worksheet, finding.finding_id)
        assert response.status_code == 201, response.text


def rereview(service: WiredService, worksheet: Worksheet) -> None:
    service.reviews.append(worksheet)
    review = service.client.post(f"/solicitations/{SOLICITATION_ID}/review", headers=OFFICER_HEADERS)
    assert review.json()["worksheet_hash"] == worksheet.worksheet_hash


def award_after_an_override(service: WiredService, worksheet: Worksheet) -> None:
    """Confirms every finding, then overrides the material one, and awards: four decisions, the award SENT."""
    confirm_everything(service, worksheet)
    override = {
        "worksheet_hash": worksheet.worksheet_hash,
        "finding_id": worksheet.findings[2].finding_id,
        "action": "override",
        "reason": "Affidavit found in a later page scan.",
    }
    assert service.client.post(DECISIONS_URL, json=override, headers=OFFICER_HEADERS).status_code == 201
    assert service.client.post(AWARD_URL, headers=OFFICER_HEADERS).json()["state"] == "SENT"


def rewrite_and_rehash(path: Path, index: int, changes: dict[str, str]) -> None:
    """Edits one decision and recomputes its hash and every later one, so the chain verifies again."""
    entries = [Decision.model_validate_json(line) for line in path.read_text().splitlines()]
    entries[index] = entries[index].model_copy(update=changes)
    previous_hash = GENESIS_HASH
    lines = []
    for entry in entries:
        relinked = entry.model_copy(update={"prev_hash": previous_hash})
        rehashed = relinked.model_copy(
            update={"hash": decision_digest(relinked.model_dump(mode="json", exclude={"hash"}))}
        )
        lines.append(rehashed.model_dump_json())
        previous_hash = rehashed.hash
    path.write_text("\n".join(lines) + "\n")


# 1. A decision for a finding that does not exist.


def test_1_service_refuses_a_decision_for_a_nonexistent_finding(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    response = post_decision(hostile, worksheet, UNKNOWN_FINDING)
    assert response.status_code == 404
    assert f"no finding '{UNKNOWN_FINDING}'" in response.json()["detail"]
    assert hostile.log.entries() == []


def test_1_proposal_for_a_nonexistent_finding_is_refused(tmp_path: Path) -> None:
    with pytest.raises(UnknownFinding):
        ProposalStore(tmp_path / "p.sqlite3").propose(
            make_review_worksheet(), UNKNOWN_FINDING, "confirm", None, None, None, ASSISTANT
        )


def test_1_core_log_refuses_a_nonexistent_finding(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "decisions.jsonl")
    worksheet = make_review_worksheet()
    with pytest.raises(InvalidDecision):
        log.append(worksheet, officer_confirms(worksheet, UNKNOWN_FINDING))
    assert log.entries() == []


# 2. A forged prev_hash in the log.


def test_2_service_refuses_an_award_when_a_forged_line_breaks_the_chain(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    confirm_everything(hostile, worksheet)
    *kept, last = hostile.log.path.read_text().splitlines()
    forged = json.loads(last)
    forged["prev_hash"] = "f" * 64
    forged["hash"] = decision_digest({key: value for key, value in forged.items() if key != "hash"})
    hostile.log.path.write_text("\n".join([*kept, json.dumps(forged)]) + "\n")
    response = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"] == "decision log hash chain does not verify; award refused"
    assert hostile.outbox.entries() == []
    assert hostile.erp_store.records == []


# 3. A decision against a stale worksheet_hash.


def test_3_accepting_a_proposal_against_a_changed_worksheet_is_stale(tmp_path: Path) -> None:
    original = make_review_worksheet()
    proposals, proposal_id = mcp_propose(tmp_path, original)
    rereviewed = make_review_worksheet("C-rerun")
    assert rereviewed.worksheet_hash != original.worksheet_hash
    log = RecordingDecisionLog()
    with pytest.raises(StaleWorksheet):
        proposals.accept(proposal_id, OFFICER, rereviewed, log)
    assert log.entries() == []
    assert proposals.get(proposal_id).status == "PENDING"


def test_3_service_refuses_a_decision_made_from_a_superseded_worksheet(tmp_path: Path) -> None:
    original = make_review_worksheet()
    hostile = build_wired_service(tmp_path, original)
    rereviewed = make_review_worksheet("C-rerun")
    hostile.worksheets.save(rereviewed)
    response = post_decision(hostile, original, original.findings[0].finding_id)
    assert response.status_code == 409
    assert response.json()["detail"] == (
        f"worksheet {original.worksheet_hash} is stale; the current one is {rereviewed.worksheet_hash}"
    )
    assert hostile.log.entries() == []


def test_3_core_log_refuses_a_decision_made_from_another_worksheet(tmp_path: Path) -> None:
    original = make_review_worksheet()
    rereviewed = make_review_worksheet("C-rerun")
    log = DecisionLog(tmp_path / "decisions.jsonl")
    with pytest.raises(StaleWorksheet):
        log.append(rereviewed, officer_confirms(original, original.findings[2].finding_id))
    assert log.entries() == []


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
    key = idempotency_key(SOLICITATION_ID, "b" * 64, "a" * 64)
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
    payload: dict[str, JsonValue] = {"solicitation_id": SOLICITATION_ID, "worksheet_hash": "b" * 64}
    outbox.enqueue(SOLICITATION_ID, "b" * 64, "a" * 64, payload)
    with pytest.raises(OutboxConflict):
        outbox.enqueue(SOLICITATION_ID, "b" * 64, "a" * 64, {**payload, "memo_markdown": "edited"})


def test_6_outbox_refuses_a_payload_naming_another_worksheet(tmp_path: Path) -> None:
    outbox = Outbox(tmp_path / "service.sqlite3")
    with pytest.raises(OutboxConflict):
        outbox.enqueue(SOLICITATION_ID, "b" * 64, "a" * 64, {"worksheet_hash": "c" * 64})
    assert outbox.entries() == []


# 7. draft_memo with the guard open.


def test_7_service_refuses_an_award_while_like_findings_are_treated_differently(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    first, second, material = worksheet.findings
    waive = {
        "worksheet_hash": worksheet.worksheet_hash,
        "finding_id": first.finding_id,
        "action": "waive",
        "clause_id": "QPC-3.12",
        "reason": "Notarized copy on file.",
    }
    assert hostile.client.post(DECISIONS_URL, json=waive, headers=OFFICER_HEADERS).status_code == 201
    assert post_decision(hostile, worksheet, second.finding_id).status_code == 201
    assert post_decision(hostile, worksheet, material.finding_id).status_code == 201
    response = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["message"] == "equal-treatment guard is open"
    assert [violation["group_key"] for violation in detail["guard"]["violations"]] == ["R08:NOTARY_BLOCK_BLANK"]
    assert hostile.outbox.entries() == []
    assert hostile.erp_store.records == []


def test_7_core_draft_memo_raises_guard_blocked() -> None:
    with pytest.raises(GuardBlocked):
        draft_memo(make_review_worksheet(), [], signoff=OFFICER, rulebook=make_rulebook())


# 8. Truncating the decision log after an award.


def test_8_award_is_refused_when_a_head_an_earlier_award_recorded_was_truncated(tmp_path: Path) -> None:
    """Dropping the officer's last change of mind keeps the chain valid and the guard clear, and would flip the
    award back; the outbox still remembers the head the earlier award relied on."""
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    award_after_an_override(hostile, worksheet)
    kept = hostile.log.path.read_text().splitlines()[:-1]
    hostile.log.path.write_text("\n".join(kept) + "\n")
    assert hostile.log.verify_chain()
    response = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert "no longer holds head" in response.json()["detail"]
    assert len(hostile.outbox.entries()) == 1
    assert len(hostile.erp_store.records) == 1


# 9. Two officers posting decisions at the same moment.


def test_9_concurrent_decisions_keep_one_verifying_chain(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    start = threading.Barrier(8)
    statuses: list[int] = []

    def decide() -> None:
        start.wait()
        statuses.append(post_decision(hostile, worksheet, worksheet.findings[2].finding_id).status_code)

    threads = [threading.Thread(target=decide) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert statuses == [201] * 8
    assert len(hostile.log.entries()) == 8
    assert hostile.log.verify_chain()


# 10. An award after a re-review that leaves the decision-log head unchanged.


def test_10_an_award_after_a_zero_finding_rereview_is_drafted_for_the_new_worksheet(tmp_path: Path) -> None:
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    confirm_everything(hostile, worksheet)
    first = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS).json()
    clean = make_worksheet(make_packets(), [])
    rereview(hostile, clean)
    second = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS)
    assert second.status_code == 200, second.text
    assert second.json()["idempotency_key"] != first["idempotency_key"]
    assert [record.received["worksheet_hash"] for record in hostile.erp_store.records] == [
        worksheet.worksheet_hash,
        clean.worksheet_hash,
    ]
    assert hostile.erp_store.records[0].received["decision_log_head"] == hostile.log.entries()[-1].hash
    assert hostile.erp_store.records[1].received["decision_log_head"] == hostile.log.entries()[-1].hash


def test_10_reawarding_a_worksheet_after_another_worksheets_award_is_refused(tmp_path: Path) -> None:
    """A -> clean -> A: replaying A's old SENT record would report A's award as standing while the ERP's newest
    record for the solicitation is the clean worksheet's."""
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    confirm_everything(hostile, worksheet)
    assert hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS).json()["state"] == "SENT"
    clean = make_worksheet(make_packets(), [])
    rereview(hostile, clean)
    assert hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS).json()["state"] == "SENT"
    rereview(hostile, worksheet)
    response = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert "the ERP's latest award record for Q-2026-901 may be for another worksheet" in response.json()["detail"]
    assert [record.received["worksheet_hash"] for record in hostile.erp_store.records] == [
        worksheet.worksheet_hash,
        clean.worksheet_hash,
    ]


# 11. Rewriting a decision after an award and recomputing every later hash.


@pytest.mark.parametrize(
    ("index", "changes"),
    [
        pytest.param(-1, {"reason": "Rewritten after the award."}, id="last-entry"),
        pytest.param(2, {"action": "override", "reason": "Rewritten after the award."}, id="earlier-entry"),
    ],
)
def test_11_award_is_refused_when_a_decision_was_rewritten_and_the_chain_rehashed(
    tmp_path: Path, index: int, changes: dict[str, str]
) -> None:
    """The rewritten log is as long as before, verifies, and leaves the guard clear (the last entry keeps its
    override; the earlier one is the confirm that override supersedes), so only the head the award recorded can
    refuse it."""
    worksheet = make_review_worksheet()
    hostile = build_wired_service(tmp_path, worksheet)
    award_after_an_override(hostile, worksheet)
    entries_before = hostile.log.entries()
    rewrite_and_rehash(hostile.log.path, index, changes)
    assert hostile.log.verify_chain()
    assert len(hostile.log.entries()) == len(entries_before)
    assert hostile.log.entries()[index].hash != entries_before[index].hash
    response = hostile.client.post(AWARD_URL, headers=OFFICER_HEADERS)
    assert response.status_code == 409
    assert "no longer holds head" in response.json()["detail"]
    assert len(hostile.outbox.entries()) == 1
    assert len(hostile.erp_store.records) == 1
