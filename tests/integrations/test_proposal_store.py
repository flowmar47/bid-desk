from pathlib import Path

import pytest

from bidesk.contracts.results import StaleWorksheet
from bidesk.service.proposals import (
    InvalidIdentity,
    ProposalNotPending,
    ProposalStore,
    SelfAcceptance,
    UnknownFinding,
    UnknownProposal,
)
from tests.integrations.factories import ASSISTANT, OFFICER, RecordingDecisionLog, make_review_worksheet


def test_propose_records_a_pending_proposal_bound_to_the_worksheet(tmp_path: Path) -> None:
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    worksheet = make_review_worksheet()
    finding = worksheet.findings[0]
    proposal = store.propose(worksheet, finding.finding_id, "waive", "QPC-3.12", "blank notary", None, ASSISTANT)
    assert proposal.status == "PENDING"
    assert proposal.worksheet_hash == worksheet.worksheet_hash
    assert store.pending() == [proposal]
    assert store.pending("Q-other") == []
    assert store.get(proposal.proposal_id) == proposal


def test_propose_requires_an_assistant_identity_and_a_real_finding(tmp_path: Path) -> None:
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    worksheet = make_review_worksheet()
    with pytest.raises(InvalidIdentity):
        store.propose(worksheet, worksheet.findings[0].finding_id, "confirm", None, None, None, OFFICER)
    with pytest.raises(UnknownFinding):
        store.propose(worksheet, "Q-2026-901-B09/R02/SECURITY_MISSING", "confirm", None, None, None, ASSISTANT)
    with pytest.raises(UnknownProposal):
        store.get("P-missing")


def test_accept_appends_under_the_officer_and_marks_accepted(tmp_path: Path) -> None:
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    worksheet = make_review_worksheet()
    log = RecordingDecisionLog()
    proposal = store.propose(worksheet, worksheet.findings[2].finding_id, "confirm", None, None, None, ASSISTANT)
    decision = store.accept(proposal.proposal_id, OFFICER, worksheet, log)
    assert (decision.officer_id, decision.proposer_id, decision.finding_id) == (OFFICER, ASSISTANT, proposal.finding_id)
    assert log.entries() == [decision]
    assert store.get(proposal.proposal_id).status == "ACCEPTED"
    assert store.pending() == []
    with pytest.raises(ProposalNotPending):
        store.accept(proposal.proposal_id, OFFICER, worksheet, log)
    assert len(log.entries()) == 1


def test_accept_refuses_non_officers_and_stale_worksheets(tmp_path: Path) -> None:
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    worksheet = make_review_worksheet()
    log = RecordingDecisionLog()
    proposal = store.propose(worksheet, worksheet.findings[2].finding_id, "confirm", None, None, None, ASSISTANT)
    with pytest.raises(InvalidIdentity):
        store.accept(proposal.proposal_id, "assistant:other", worksheet, log)
    with pytest.raises(StaleWorksheet):
        store.accept(proposal.proposal_id, OFFICER, make_review_worksheet(("rec-2",)), log)
    assert log.entries() == []
    assert store.get(proposal.proposal_id).status == "PENDING"


def test_self_acceptance_is_refused(tmp_path: Path) -> None:
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    worksheet = make_review_worksheet()
    log = RecordingDecisionLog()
    proposal = store.propose(worksheet, worksheet.findings[2].finding_id, "confirm", None, None, None, ASSISTANT)
    with pytest.raises(SelfAcceptance):
        store.accept(proposal.proposal_id, ASSISTANT, worksheet, log)
    assert log.entries() == []


def test_a_failed_append_releases_the_claim(tmp_path: Path) -> None:
    store = ProposalStore(tmp_path / "proposals.sqlite3")
    worksheet = make_review_worksheet()
    proposal = store.propose(worksheet, worksheet.findings[2].finding_id, "waive", None, None, None, ASSISTANT)
    with pytest.raises(ValueError, match="waive needs a waiver clause"):
        store.accept(
            proposal.proposal_id, OFFICER, worksheet, RecordingDecisionLog(ValueError("waive needs a waiver clause"))
        )
    assert store.get(proposal.proposal_id).status == "PENDING"
