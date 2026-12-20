"""The award recommendation memo: drafted only once the guard is clear, from officer decisions and the worksheet."""

from dataclasses import dataclass

from jinja2 import Environment, PackageLoader, StrictUndefined

from bidesk.contracts.results import Decision, Finding, GuardBlocked, TabulationRow, Worksheet
from bidesk.contracts.rules import Rulebook
from bidesk.core.decisions import current_decisions
from bidesk.core.guard import guard
from bidesk.core.parsers import format_cents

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


def _one_line(text: str | None) -> str:
    """Officer text goes into a Markdown table cell, so line breaks and pipes would break the table."""
    return " ".join((text or "").split()).replace("|", "/")


def recommended_row(worksheet: Worksheet, current: dict[str, Decision]) -> TabulationRow | None:
    """The lowest corrected total among reviewed packets with no confirmed finding, ties broken by bidder id."""
    confirmed_packets = {
        finding.packet_id
        for finding in worksheet.findings
        if finding.finding_id in current and current[finding.finding_id].action == "confirm"
    }
    eligible = [
        row
        for row in worksheet.corrected.rows
        if worksheet.packet_status[row.packet_id] == "REVIEWED"
        and row.packet_id not in confirmed_packets
        and row.total_cents is not None
    ]
    return min(eligible, key=lambda row: (row.total_cents or 0, row.bidder_id), default=None)


def draft_memo(worksheet: Worksheet, decisions: list[Decision], *, signoff: str, rulebook: Rulebook) -> str:
    result = guard(worksheet, decisions)
    if not result.clear:
        raise GuardBlocked(result)
    if not signoff.strip():
        raise ValueError("the memo needs a named sign-off")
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
    return _environment.get_template("memo.md.j2").render(
        worksheet=worksheet,
        rulebook=rulebook,
        recommended=recommended_row(worksheet, current),
        decisions=memo_decisions,
        signoff=_one_line(signoff),
        one_line=_one_line,
    )
