"""A static HTML view of one worksheet: tabulations, findings with their evidence, decisions and the guard."""

from jinja2 import Environment, PackageLoader, StrictUndefined

from bidesk.contracts.results import Decision, GuardResult, Worksheet
from bidesk.core.decisions import current_decisions
from bidesk.core.parsers import format_cents

_environment = Environment(
    loader=PackageLoader("bidesk", "templates"),
    undefined=StrictUndefined,
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)
_environment.filters["cents"] = format_cents


def render_worksheet_html(worksheet: Worksheet, decisions: list[Decision], guard_result: GuardResult) -> str:
    as_read = {row.packet_id: row for row in worksheet.as_read.rows}
    return _environment.get_template("worksheet.html.j2").render(
        worksheet=worksheet,
        as_read=as_read,
        current=current_decisions(worksheet, decisions),
        guard=guard_result,
    )
