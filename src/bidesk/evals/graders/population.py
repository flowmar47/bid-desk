"""The packets a grade covers: every packet in the split's worksheets, with its label, status and results."""

from dataclasses import dataclass

from bidesk.contracts.evals import Labels
from bidesk.contracts.extraction import Extraction
from bidesk.contracts.labels import PacketLabel
from bidesk.contracts.results import Finding, PacketStatus, RuleResult, Worksheet


@dataclass(frozen=True)
class GradedPacket:
    label: PacketLabel
    status: PacketStatus
    results: list[RuleResult]
    extraction: Extraction | None
    findings: list[Finding]


def graded_packets(worksheets: list[Worksheet], labels: Labels) -> list[GradedPacket]:
    """Injection twins never enter a worksheet, so they are never in this population."""
    return [
        GradedPacket(
            label=labels.packets[packet_id],
            status=status,
            results=worksheet.rule_results.get(packet_id, []),
            extraction=worksheet.extractions.get(packet_id),
            findings=[finding for finding in worksheet.findings if finding.packet_id == packet_id],
        )
        for worksheet in worksheets
        for packet_id, status in sorted(worksheet.packet_status.items())
    ]
