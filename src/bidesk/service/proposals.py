"""Decision proposals from an assistant, accepted only by a different, officer identity through the decision log."""

import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from bidesk.contracts.results import (
    Decision,
    DecisionAction,
    DecisionInput,
    Proposal,
    ProposalStatus,
    StaleWorksheet,
    Worksheet,
)

ASSISTANT_PREFIX = "assistant:"
OFFICER_PREFIX = "officer:"

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    proposal_id TEXT PRIMARY KEY,
    solicitation_id TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'ACCEPTED', 'REJECTED')),
    accepted_by TEXT
);
"""


class DecisionAppender(Protocol):
    def append(self, worksheet: Worksheet, decision_input: DecisionInput, ts: datetime | None = None) -> Decision: ...


class ProposalError(Exception):
    pass


class UnknownFinding(ProposalError):
    pass


class UnknownProposal(ProposalError):
    pass


class ProposalNotPending(ProposalError):
    pass


class InvalidIdentity(ProposalError):
    pass


class SelfAcceptance(ProposalError):
    """The identity that proposed a decision tried to accept it."""


class ProposalStore:
    def __init__(self, path: Path, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._path = path
        self._now = now
        with self._transaction() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=30)) as connection, connection:
            yield connection

    def propose(
        self,
        worksheet: Worksheet,
        finding_id: str,
        action: DecisionAction,
        clause_id: str | None,
        reason: str | None,
        distinguishing_reason: str | None,
        proposer_id: str,
    ) -> Proposal:
        if not proposer_id.startswith(ASSISTANT_PREFIX) or proposer_id == ASSISTANT_PREFIX:
            raise InvalidIdentity(f"proposer_id must look like '{ASSISTANT_PREFIX}<name>', got {proposer_id!r}")
        if finding_id not in {finding.finding_id for finding in worksheet.findings}:
            raise UnknownFinding(f"no finding {finding_id!r} in worksheet {worksheet.worksheet_hash}")
        proposal = Proposal(
            proposal_id=f"P-{uuid.uuid4().hex[:16]}",
            finding_id=finding_id,
            action=action,
            clause_id=clause_id,
            reason=reason,
            distinguishing_reason=distinguishing_reason,
            proposer_id=proposer_id,
            worksheet_hash=worksheet.worksheet_hash,
            ts=self._now(),
            status="PENDING",
        )
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO proposals (proposal_id, solicitation_id, body, status) VALUES (?, ?, ?, 'PENDING')",
                (proposal.proposal_id, worksheet.solicitation_id, proposal.model_dump_json()),
            )
        return proposal

    def get(self, proposal_id: str) -> Proposal:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT body, status FROM proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
        if row is None:
            raise UnknownProposal(f"no proposal {proposal_id!r}")
        return _with_status(row[0], row[1])

    def pending(self, solicitation_id: str | None = None) -> list[Proposal]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT body, status FROM proposals WHERE status = 'PENDING' AND (? IS NULL OR solicitation_id = ?)"
                " ORDER BY rowid",
                (solicitation_id, solicitation_id),
            ).fetchall()
        return [_with_status(body, status) for body, status in rows]

    def accept(
        self, proposal_id: str, officer_id: str, worksheet: Worksheet, decision_log: DecisionAppender
    ) -> Decision:
        """Claims the proposal (PENDING -> ACCEPTED, so two officers cannot both accept it), then appends the
        decision under the officer's identity. A failed append releases the claim. A hard crash between the two
        leaves the proposal ACCEPTED with no decision, which fails safe: the finding stays undecided."""
        proposal = self.get(proposal_id)
        if proposal.status != "PENDING":
            raise ProposalNotPending(f"proposal {proposal_id} is {proposal.status}")
        if officer_id == proposal.proposer_id:
            raise SelfAcceptance(f"{officer_id} proposed {proposal_id} and cannot accept it")
        if not officer_id.startswith(OFFICER_PREFIX) or officer_id == OFFICER_PREFIX:
            raise InvalidIdentity(f"officer_id must look like '{OFFICER_PREFIX}<name>', got {officer_id!r}")
        if proposal.worksheet_hash != worksheet.worksheet_hash:
            raise StaleWorksheet(
                f"proposal {proposal_id} was made against worksheet {proposal.worksheet_hash}, "
                f"current is {worksheet.worksheet_hash}"
            )
        self._transition(proposal_id, "PENDING", "ACCEPTED", officer_id)
        try:
            return decision_log.append(
                worksheet,
                DecisionInput(
                    finding_id=proposal.finding_id,
                    worksheet_hash=proposal.worksheet_hash,
                    action=proposal.action,
                    clause_id=proposal.clause_id,
                    reason=proposal.reason,
                    distinguishing_reason=proposal.distinguishing_reason,
                    officer_id=officer_id,
                    proposer_id=proposal.proposer_id,
                ),
            )
        except BaseException:
            self._transition(proposal_id, "ACCEPTED", "PENDING", None)
            raise

    def _transition(
        self, proposal_id: str, current: ProposalStatus, target: ProposalStatus, officer: str | None
    ) -> None:
        with self._transaction() as connection:
            changed = connection.execute(
                "UPDATE proposals SET status = ?, accepted_by = ? WHERE proposal_id = ? AND status = ?",
                (target, officer, proposal_id, current),
            ).rowcount
        if changed != 1:
            raise ProposalNotPending(f"proposal {proposal_id} is no longer {current}")


def _with_status(body: str, status: ProposalStatus) -> Proposal:
    return Proposal.model_validate_json(body).model_copy(update={"status": status})
