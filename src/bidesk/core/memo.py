"""The award recommendation memo: drafted only once the guard is clear, from officer decisions and the worksheet."""

from dataclasses import dataclass
from typing import Literal

from jinja2 import Environment, PackageLoader, StrictUndefined

from bidesk.contracts.results import Decision, Finding, GuardBlocked, TabulationRow, Worksheet
from bidesk.contracts.rules import Rulebook
from bidesk.core.decisions import current_decisions, is_officer_id
from bidesk.core.guard import guard
from bidesk.core.parsers import format_cents

# The status after the officer's decisions, which replaces the worksheet's proposed status in the memo.
DecidedStatus = Literal["RESPONSIVE", "NONRESPONSIVE", "EXCLUDED", "NOT_REVIEWED"]

_environment = Environment(
    loader=PackageLoader("bidesk", "templates"),
    undefined=StrictUndefined,
    autoescape=False,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)
_environment.filters["cents"] = format_cents


@dataclass(frozen=True)
class MemoDecision:
    finding: Finding
    decision: Decision
    clause_id: str
    clause_title: str


@dataclass(frozen=True)
class MemoRow:
    row: TabulationRow
    status: DecidedStatus


def _one_line(text: str | None) -> str:
    """Officer text goes into a Markdown table cell, so line breaks and pipes would break the table."""
    return " ".join((text or "").split()).replace("|", "/")


def decided_statuses(worksheet: Worksheet, current: dict[str, Decision]) -> dict[str, DecidedStatus]:
    """contracts.md section 9: any confirm makes the packet nonresponsive; LATE and SUPERSEDED stay excluded."""
    confirmed_packets = {
        finding.packet_id
        for finding in worksheet.findings
        if finding.finding_id in current and current[finding.finding_id].action == "confirm"
    }
    statuses: dict[str, DecidedStatus] = {}
    for packet_id, packet_status in worksheet.packet_status.items():
        if packet_status in ("LATE", "SUPERSEDED"):
            statuses[packet_id] = "EXCLUDED"
        elif packet_status == "FAILED_MODEL":
            statuses[packet_id] = "NOT_REVIEWED"
        elif packet_id in confirmed_packets:
            statuses[packet_id] = "NONRESPONSIVE"
        else:
            statuses[packet_id] = "RESPONSIVE"
    return statuses


def recommended_row(worksheet: Worksheet, current: dict[str, Decision]) -> TabulationRow | None:
    """The lowest corrected total among reviewed packets with no confirmed finding, ties broken by bidder id."""
    statuses = decided_statuses(worksheet, current)
    eligible = [
        row
        for row in worksheet.corrected.rows
        if statuses[row.packet_id] == "RESPONSIVE" and row.total_cents is not None
    ]
    return min(eligible, key=lambda row: (row.total_cents or 0, row.bidder_id), default=None)


def unknown_total_rows(worksheet: Worksheet, current: dict[str, Decision]) -> list[TabulationRow]:
    """Reviewed packets with no confirmed finding whose corrected total is unknown: the memo names them, because
    they could not be compared with the recommended bid."""
    statuses = decided_statuses(worksheet, current)
    return [
        row for row in worksheet.corrected.rows if statuses[row.packet_id] == "RESPONSIVE" and row.total_cents is None
    ]


def draft_memo(worksheet: Worksheet, decisions: list[Decision], *, signoff: str, rulebook: Rulebook) -> str:
    result = guard(worksheet, decisions)
    if not result.clear:
        raise GuardBlocked(result)
    if not is_officer_id(signoff):
        raise ValueError("the memo needs a named officer sign-off: officer:<name>")
    if rulebook.revision != worksheet.rulebook_revision:
        raise ValueError(f"worksheet was built under {worksheet.rulebook_revision}, not {rulebook.revision}")
    current = current_decisions(worksheet, decisions)
    clause_titles = {clause.clause_id: clause.title for clause in rulebook.clauses}
    memo_decisions = []
    for finding in worksheet.findings:
        decision = current[finding.finding_id]
        clause_id = (
            decision.clause_id if decision.action == "waive" and decision.clause_id else finding.result.clause_id
        )
        memo_decisions.append(MemoDecision(finding, decision, clause_id, clause_titles.get(clause_id, "")))
    statuses = decided_statuses(worksheet, current)
    return _environment.get_template("memo.md.j2").render(
        worksheet=worksheet,
        rulebook=rulebook,
        recommended=recommended_row(worksheet, current),
        unknown_totals=unknown_total_rows(worksheet, current),
        rows=[MemoRow(row, statuses[row.packet_id]) for row in worksheet.corrected.rows],
        decisions=memo_decisions,
        signoff=signoff,
        one_line=_one_line,
    )
