"""Rule results, the solicitation worksheet, officer decisions and the equal-treatment guard."""

from typing import Literal

from pydantic import AwareDatetime

from bidesk.contracts.base import Contract, canonical_json, sha256_hex
from bidesk.contracts.extraction import Citation, Extraction
from bidesk.contracts.rules import Outcome

PacketStatus = Literal["REVIEWED", "FAILED_MODEL", "LATE", "SUPERSEDED"]
ResponsiveStatus = Literal["RESPONSIVE", "NONRESPONSIVE_PROPOSED", "UNDETERMINED", "EXCLUDED", "NOT_REVIEWED"]
DecisionAction = Literal["confirm", "waive", "override"]


class RuleResult(Contract):
    rule_id: str
    clause_id: str
    outcome: Outcome
    reason_code: str
    subject: str | None = None
    evidence: list[Citation]
    explanation: str
    waiver_clause_id: str | None = None


def finding_id(packet_id: str, rule_id: str, reason_code: str, subject: str | None) -> str:
    return "/".join(part for part in (packet_id, rule_id, reason_code, subject) if part)


def consistency_key(rule_id: str, reason_code: str) -> str:
    return f"{rule_id}:{reason_code}"


class Finding(Contract):
    finding_id: str
    packet_id: str
    bidder_id: str
    result: RuleResult
    consistency_group: str | None


class TabulationRow(Contract):
    bidder_id: str
    bidder_name: str
    packet_id: str
    total_cents: int | None
    rank: int | None
    responsive_status: ResponsiveStatus


class Tabulation(Contract):
    basis: Literal["AS_READ", "CORRECTED"]
    rows: list[TabulationRow]


class Usage(Contract):
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int


class CallRecord(Contract):
    config_id: str
    recording_key: str
    resolved_model_ids: list[str]
    duration_api_ms: int | None
    wall_ms: int
    cost_usd: float | None
    usage: Usage | None
    error: str | None
    cli_turns: int | None = None


class PacketOperating(Contract):
    calls: list[CallRecord]
    escalated: bool
    schema_repair_used: bool


class Worksheet(Contract):
    solicitation_id: str
    config_id: str
    rulebook_revision: str
    worksheet_hash: str
    packet_status: dict[str, PacketStatus]
    packet_sha256: dict[str, str]
    extractions: dict[str, Extraction]
    rule_results: dict[str, list[RuleResult]]
    findings: list[Finding]
    as_read: Tabulation
    corrected: Tabulation
    proposed_lowest_responsive_bidder_id: str | None
    operating: dict[str, PacketOperating]


def worksheet_digest(packet_sha256: list[str], rulebook_revision: str, recording_keys: list[str]) -> str:
    return sha256_hex(
        canonical_json(
            {"packets": sorted(packet_sha256), "rulebook": rulebook_revision, "recordings": sorted(recording_keys)}
        )
    )


class DecisionInput(Contract):
    finding_id: str
    worksheet_hash: str
    action: DecisionAction
    clause_id: str | None = None
    reason: str | None = None
    distinguishing_reason: str | None = None
    officer_id: str
    proposer_id: str


class Decision(Contract):
    finding_id: str
    action: DecisionAction
    clause_id: str | None
    reason: str | None
    distinguishing_reason: str | None
    officer_id: str
    proposer_id: str
    worksheet_hash: str
    ts: AwareDatetime
    prev_hash: str
    hash: str


def decision_digest(decision_without_hash: dict[str, object]) -> str:
    return sha256_hex(canonical_json(decision_without_hash))


ProposalStatus = Literal["PENDING", "ACCEPTED", "REJECTED"]


class Proposal(Contract):
    proposal_id: str
    finding_id: str
    action: DecisionAction
    clause_id: str | None
    reason: str | None
    distinguishing_reason: str | None
    proposer_id: str
    worksheet_hash: str
    ts: AwareDatetime
    status: ProposalStatus


class GuardViolation(Contract):
    group_key: str
    finding_ids: list[str]
    actions: list[DecisionAction]
    message: str


class GuardResult(Contract):
    clear: bool
    undecided_finding_ids: list[str]
    failed_packet_ids: list[str]
    violations: list[GuardViolation]


class GuardBlocked(Exception):
    def __init__(self, result: GuardResult) -> None:
        super().__init__(
            f"award memo blocked: {len(result.violations)} violation(s), "
            f"{len(result.undecided_finding_ids)} undecided finding(s)"
        )
        self.result = result


class StaleWorksheet(Exception):
    pass
