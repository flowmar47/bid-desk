"""Solicitation assembly (contracts.md section 8): statuses, findings, consistency groups and both tabulations."""

from collections import Counter
from typing import Literal

from bidesk.contracts.extraction import Extraction
from bidesk.contracts.packet import Packet, Solicitation
from bidesk.contracts.results import (
    Finding,
    PacketOperating,
    PacketStatus,
    ResponsiveStatus,
    RuleResult,
    Tabulation,
    TabulationRow,
    Worksheet,
    consistency_key,
    finding_id,
    worksheet_digest,
)
from bidesk.contracts.rules import Rulebook
from bidesk.core.rules import PacketEvaluation, ReceiptStatus, receipt_result


def assemble_worksheet(
    *,
    solicitation: Solicitation,
    config_id: str,
    rulebook: Rulebook,
    packets: list[Packet],
    receipt_status: dict[str, ReceiptStatus],
    extractions: dict[str, Extraction],
    evaluations: dict[str, PacketEvaluation],
    failed_packet_ids: set[str],
    operating: dict[str, PacketOperating],
) -> Worksheet:
    ordered = sorted(packets, key=lambda packet: packet.packet_id)
    packet_status: dict[str, PacketStatus] = {}
    rule_results: dict[str, list[RuleResult]] = {}
    for packet in ordered:
        packet_id = packet.packet_id
        if packet.solicitation_id != solicitation.solicitation_id:
            raise ValueError(f"{packet_id} belongs to {packet.solicitation_id}, not {solicitation.solicitation_id}")
        receipt = receipt_status.get(packet_id)
        if receipt is None:
            raise ValueError(f"{packet_id} has no entry in the portal receipt log")
        if receipt == "LATE":
            packet_status[packet_id] = "LATE"
            rule_results[packet_id] = [receipt_result("LATE", rulebook)]
        elif receipt == "SUPERSEDED":
            packet_status[packet_id] = "SUPERSEDED"
            rule_results[packet_id] = []
        elif packet_id in failed_packet_ids:
            packet_status[packet_id] = "FAILED_MODEL"
            rule_results[packet_id] = [receipt_result("OPERATIVE", rulebook)]
        else:
            evaluation = evaluations.get(packet_id)
            if evaluation is None or packet_id not in extractions:
                raise ValueError(f"{packet_id} is operative and not failed, but has no extraction and evaluation")
            packet_status[packet_id] = "REVIEWED"
            rule_results[packet_id] = [receipt_result("OPERATIVE", rulebook), *evaluation.results]

    findings = _findings(ordered, rule_results)
    responsive = {
        packet_id: _responsive_status(packet_status[packet_id], rule_results[packet_id]) for packet_id in rule_results
    }
    reviewed = [packet for packet in ordered if packet_status[packet.packet_id] == "REVIEWED"]
    as_read_totals = {packet.packet_id: evaluations[packet.packet_id].as_read_total_cents for packet in reviewed}
    corrected_totals = {packet.packet_id: evaluations[packet.packet_id].corrected_total_cents for packet in reviewed}
    corrected = _tabulate("CORRECTED", ordered, corrected_totals, responsive)
    lowest_responsive = next(
        (row.bidder_id for row in corrected.rows if row.rank is not None and row.responsive_status == "RESPONSIVE"),
        None,
    )
    unhashed = Worksheet(
        solicitation_id=solicitation.solicitation_id,
        config_id=config_id,
        rulebook_revision=rulebook.revision,
        worksheet_hash="",
        packet_status=packet_status,
        packet_sha256={packet.packet_id: packet.sha256 for packet in ordered},
        extractions={packet.packet_id: extractions[packet.packet_id] for packet in reviewed},
        rule_results=rule_results,
        findings=findings,
        as_read=_tabulate("AS_READ", ordered, as_read_totals, responsive),
        corrected=corrected,
        proposed_lowest_responsive_bidder_id=lowest_responsive,
        operating=dict(operating),
    )
    return with_content_hash(unhashed)


def with_content_hash(worksheet: Worksheet) -> Worksheet:
    """contracts.md section 8: the hash covers every other field, so a config replaying another config's recordings
    gets its own hash whenever its config id or any result differs."""
    content = worksheet.model_dump(mode="json", exclude={"worksheet_hash"})
    return worksheet.model_copy(update={"worksheet_hash": worksheet_digest(content)})


def _findings(ordered: list[Packet], rule_results: dict[str, list[RuleResult]]) -> list[Finding]:
    flagged = [
        (packet, result) for packet in ordered for result in rule_results[packet.packet_id] if result.outcome != "PASS"
    ]
    keyed_packets = {
        (packet.packet_id, consistency_key(result.rule_id, result.reason_code)) for packet, result in flagged
    }
    packets_per_key = Counter(key for _packet_id, key in keyed_packets)
    findings = []
    for packet, result in flagged:
        key = consistency_key(result.rule_id, result.reason_code)
        findings.append(
            Finding(
                finding_id=finding_id(packet.packet_id, result.rule_id, result.reason_code, result.subject),
                packet_id=packet.packet_id,
                bidder_id=packet.bidder_id,
                result=result,
                consistency_group=key if packets_per_key[key] >= 2 else None,
            )
        )
    return findings


def _responsive_status(status: PacketStatus, results: list[RuleResult]) -> ResponsiveStatus:
    if status in ("LATE", "SUPERSEDED"):
        return "EXCLUDED"
    if status == "FAILED_MODEL":
        return "NOT_REVIEWED"
    outcomes = {result.outcome for result in results}
    if "MATERIAL_DEFECT" in outcomes:
        return "NONRESPONSIVE_PROPOSED"
    if "CANNOT_DETERMINE" in outcomes:
        return "UNDETERMINED"
    return "RESPONSIVE"


def _tabulate(
    basis: Literal["AS_READ", "CORRECTED"],
    ordered: list[Packet],
    totals: dict[str, int | None],
    responsive: dict[str, ResponsiveStatus],
) -> Tabulation:
    """Ranks run over reviewed packets with a known total, ascending, ties broken by bidder id."""
    known: list[tuple[int, str, Packet]] = []
    unranked: list[Packet] = []
    for packet in ordered:
        total = totals.get(packet.packet_id)
        if total is None:
            unranked.append(packet)
        else:
            known.append((total, packet.bidder_id, packet))
    known.sort(key=lambda entry: (entry[0], entry[1]))
    rows = [_row(packet, total, rank, responsive) for rank, (total, _bidder_id, packet) in enumerate(known, 1)]
    unranked.sort(key=lambda packet: (packet.bidder_id, packet.packet_id))
    rows.extend(_row(packet, None, None, responsive) for packet in unranked)
    return Tabulation(basis=basis, rows=rows)


def _row(packet: Packet, total: int | None, rank: int | None, responsive: dict[str, ResponsiveStatus]) -> TabulationRow:
    return TabulationRow(
        bidder_id=packet.bidder_id,
        bidder_name=packet.bidder_name,
        packet_id=packet.packet_id,
        total_cents=total,
        rank=rank,
        responsive_status=responsive[packet.packet_id],
    )
