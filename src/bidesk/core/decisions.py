"""Officer decisions (contracts.md section 9): validation and the hash-chained, append-only JSONL log."""

import os
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from bidesk.contracts.base import GENESIS_HASH
from bidesk.contracts.results import Decision, DecisionInput, Worksheet, decision_digest
from bidesk.contracts.results import StaleWorksheet as StaleWorksheet

OFFICER_PREFIX = "officer:"
WORKSHEET_PROPOSER = "system:worksheet"
ASSISTANT_PREFIX = "assistant:"


class InvalidDecision(ValueError):
    pass


class DecisionLogCorrupt(Exception):
    pass


def _has_name_after(identity: str, prefix: str) -> bool:
    return identity.startswith(prefix) and bool(identity.removeprefix(prefix).strip())


def _validate(worksheet: Worksheet, decision: DecisionInput) -> None:
    finding = next((finding for finding in worksheet.findings if finding.finding_id == decision.finding_id), None)
    if finding is None:
        raise InvalidDecision(f"no finding {decision.finding_id!r} on the current worksheet")
    result = finding.result
    if decision.action == "waive":
        if result.outcome != "MINOR_IRREGULARITY":
            raise InvalidDecision(f"only a MINOR_IRREGULARITY can be waived; {decision.finding_id} is {result.outcome}")
        if result.waiver_clause_id is None or decision.clause_id != result.waiver_clause_id:
            raise InvalidDecision(f"a waiver of {decision.finding_id} must cite clause {result.waiver_clause_id}")
    if decision.action in ("waive", "override") and not (decision.reason or "").strip():
        raise InvalidDecision(f"{decision.action} requires a reason")
    if not _has_name_after(decision.officer_id, OFFICER_PREFIX):
        raise InvalidDecision(f"officer_id must start with {OFFICER_PREFIX!r} and name the officer")
    if decision.officer_id == decision.proposer_id:
        raise InvalidDecision("the deciding officer cannot also be the proposer")
    if decision.proposer_id != WORKSHEET_PROPOSER and not _has_name_after(decision.proposer_id, ASSISTANT_PREFIX):
        raise InvalidDecision(f"proposer_id must be {WORKSHEET_PROPOSER!r} or start with {ASSISTANT_PREFIX!r}")


def _digest(decision: Decision) -> str:
    return decision_digest(decision.model_dump(mode="json", exclude={"hash"}))


class DecisionLog:
    """One append-only JSONL file per solicitation."""

    # shortcut: truncating the newest entries leaves a chain that still verifies; anchor the head hash outside the
    # file (the ERP outbox already records it per award) when the log must prove completeness on its own.

    def __init__(self, path: Path) -> None:
        self.path = path

    def _lines(self) -> list[str]:
        if not self.path.exists():
            return []
        return [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def entries(self) -> list[Decision]:
        try:
            return [Decision.model_validate_json(line) for line in self._lines()]
        except ValidationError as error:
            raise DecisionLogCorrupt(f"{self.path} holds a line that is not a decision") from error

    def verify_chain(self) -> bool:
        previous_hash = GENESIS_HASH
        for line in self._lines():
            try:
                entry = Decision.model_validate_json(line)
            except ValidationError:
                return False
            if entry.prev_hash != previous_hash or entry.hash != _digest(entry):
                return False
            previous_hash = entry.hash
        return True

    def for_worksheet(self, worksheet_hash: str) -> list[Decision]:
        return [entry for entry in self.entries() if entry.worksheet_hash == worksheet_hash]

    def append(self, worksheet: Worksheet, decision: DecisionInput, ts: datetime | None = None) -> Decision:
        """A decision must name the worksheet it was made from, and the log must not have moved past that worksheet."""
        if decision.worksheet_hash != worksheet.worksheet_hash:
            raise StaleWorksheet(
                f"decision was made from worksheet {decision.worksheet_hash[:12]}, "
                f"current is {worksheet.worksheet_hash[:12]}"
            )
        _validate(worksheet, decision)
        timestamp = ts or datetime.now(UTC)
        if timestamp.utcoffset() is None:
            raise InvalidDecision("decision timestamps must carry a UTC offset")
        if not self.verify_chain():
            raise DecisionLogCorrupt(f"{self.path} does not verify; refusing to append")
        existing = self.entries()
        bound_hashes = [entry.worksheet_hash for entry in existing]
        if bound_hashes and worksheet.worksheet_hash != bound_hashes[-1] and worksheet.worksheet_hash in bound_hashes:
            raise StaleWorksheet(
                f"worksheet {worksheet.worksheet_hash[:12]} has been superseded by {bound_hashes[-1][:12]}"
            )
        unsigned = Decision(
            finding_id=decision.finding_id,
            action=decision.action,
            clause_id=decision.clause_id,
            reason=decision.reason,
            distinguishing_reason=decision.distinguishing_reason,
            officer_id=decision.officer_id,
            proposer_id=decision.proposer_id,
            worksheet_hash=worksheet.worksheet_hash,
            ts=timestamp,
            prev_hash=existing[-1].hash if existing else GENESIS_HASH,
            hash="",
        )
        signed = unsigned.model_copy(update={"hash": _digest(unsigned)})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as log:
            log.write(signed.model_dump_json() + "\n")
            log.flush()
            os.fsync(log.fileno())
        return signed


def current_decisions(worksheet: Worksheet, decisions: list[Decision]) -> dict[str, Decision]:
    """The latest decision per finding, counting only decisions bound to this worksheet's hash."""
    finding_ids = {finding.finding_id for finding in worksheet.findings}
    return {
        decision.finding_id: decision
        for decision in decisions
        if decision.worksheet_hash == worksheet.worksheet_hash and decision.finding_id in finding_ids
    }
