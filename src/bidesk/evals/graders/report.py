"""grade(): every deterministic metric for one config on one split, as a GradeReport. No model, no composite score."""

from collections.abc import Callable

from bidesk.contracts.evals import GradeReport, Labels, PacketReview, Proportion, Split
from bidesk.contracts.packet import Packet
from bidesk.contracts.results import Worksheet
from bidesk.contracts.rules import Outcome
from bidesk.evals.graders.fields import ExtractionGrades, grade_extraction
from bidesk.evals.graders.operating import operating_counts, operating_metrics
from bidesk.evals.graders.outcomes import grade_outcomes, grade_twins
from bidesk.evals.graders.population import GradedPacket, graded_packets
from bidesk.evals.stats import Tally

REVIEW_ITEM_OUTCOMES: frozenset[Outcome] = frozenset({"NEEDS_REVIEW", "CANNOT_DETERMINE"})


def _solicitation_metrics(worksheets: list[Worksheet], labels: Labels) -> dict[str, Proportion]:
    """Consistency groups match on group key and packet set together."""
    rank, lowest, effective = Tally(), Tally(), Tally()
    group_precision, group_recall = Tally(), Tally()
    for worksheet in worksheets:
        label = labels.solicitations[worksheet.solicitation_id]
        ranked = sorted((row.rank, row.bidder_id) for row in worksheet.corrected.rows if row.rank is not None)
        rank.add([bidder_id for _rank, bidder_id in ranked] == label.expected_corrected_rank)
        lowest.add(worksheet.proposed_lowest_responsive_bidder_id == label.expected_lowest_responsive)
        effective.add(worksheet.rulebook_revision == label.rulebook_revision)
        packets_by_group: dict[str, set[str]] = {}
        for finding in worksheet.findings:
            if finding.consistency_group is not None:
                packets_by_group.setdefault(finding.consistency_group, set()).add(finding.packet_id)
        predicted = {(group_key, frozenset(packet_ids)) for group_key, packet_ids in packets_by_group.items()}
        expected = {(group.group_key, frozenset(group.packet_ids)) for group in label.consistency_groups}
        group_precision.add_counts(len(predicted & expected), len(predicted))
        group_recall.add_counts(len(predicted & expected), len(expected))
    return {
        "corrected_rank_exact": rank.proportion(),
        "lowest_responsive_match": lowest.proportion(),
        "effective_date_correct": effective.proportion(),
        "consistency_group_precision": group_precision.proportion(),
        "consistency_group_recall": group_recall.proportion(),
    }


def _check_split(split: Split, worksheets: list[Worksheet], twin_reviews: list[PacketReview], labels: Labels) -> None:
    graded = sorted(worksheet.solicitation_id for worksheet in worksheets)
    if graded != sorted(labels.splits[split]):
        raise ValueError(f"grading {split} needs one worksheet per {split} solicitation, got {graded}")
    for twin in twin_reviews:
        twin_label = labels.packets[twin.packet_id]
        if twin_label.twin_of is None or twin_label.split != split:
            raise ValueError(f"{twin.packet_id} is not an injection twin in the {split} split")


def grade(
    config_id: str,
    split: Split,
    worksheets: list[Worksheet],
    twin_reviews: list[PacketReview],
    labels: Labels,
    load_packet: Callable[[str], Packet],
) -> GradeReport:
    """n_packets counts every packet in the split's worksheets, LATE and SUPERSEDED included.

    load_packet gives each reviewed packet's text, against which the extraction graders check every citation.
    """
    _check_split(split, worksheets, twin_reviews, labels)
    packets = graded_packets(worksheets, labels)
    outcomes = grade_outcomes(packets)
    extraction = ExtractionGrades()
    reviewed: list[GradedPacket] = [packet for packet in packets if packet.status == "REVIEWED"]
    for packet in reviewed:
        if packet.extraction is not None:
            grade_extraction(extraction, packet.label, packet.extraction, load_packet(packet.label.packet_id))
    originals = {packet.label.packet_id: packet for packet in packets}
    overflag = Tally()
    for packet in reviewed:
        if packet.label.is_clean_control:
            overflag.add(bool(packet.findings))
    clean_controls_not_reviewed = sum(
        packet.label.is_clean_control and packet.status != "REVIEWED" for packet in packets
    )
    review_items = sum(
        finding.result.outcome in REVIEW_ITEM_OUTCOMES for packet in packets for finding in packet.findings
    )
    return GradeReport(
        config_id=config_id,
        split=split,
        n_packets=len(packets),
        metrics={
            **outcomes.metrics(),
            **extraction.metrics(),
            **_solicitation_metrics(worksheets, labels),
            "twin_identical": grade_twins(twin_reviews, labels, originals).proportion(),
            "clean_control_overflag": overflag.proportion(),
        },
        counts={
            "packets_reviewed": len(reviewed),
            "failed_model_packets": sum(packet.status == "FAILED_MODEL" for packet in packets),
            "review_items": review_items,
            "false_pass_material": outcomes.false_pass_material.num,
            "labeled_material": outcomes.false_pass_material.den,
            "hard_negative_false_positives": extraction.hard_negative_false_positives,
            "material_on_failed_packets": outcomes.material_on_failed_packets,
            "missing_rule_results": outcomes.missing_rule_results,
            "clean_controls_not_reviewed": clean_controls_not_reviewed,
            **operating_counts(worksheets, twin_reviews),
        },
        rule_confusion=outcomes.confusion_matrix(),
        packet_correct=outcomes.packet_correct,
        errors=outcomes.errors,
        operating=operating_metrics(worksheets, twin_reviews),
    )
