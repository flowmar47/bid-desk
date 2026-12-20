"""Rule-outcome graders over (packet, rule) pairs: false PASS, recall, accuracy, abstention, twins and stability.

Graded pairs are the labeled rules of REVIEWED packets only. LATE and SUPERSEDED packets are receipt-log outcomes,
not model quality, and are not graded here. A FAILED_MODEL packet was not reviewed: its labeled MATERIAL_DEFECT pairs
are counted on their own, against recall, and are never false passes. A rule with no result is absent, never PASS.
"""

from dataclasses import dataclass, field

from bidesk.contracts.base import Contract
from bidesk.contracts.evals import ConfusionMatrix, ErrorExample, Labels, PacketReview, Proportion
from bidesk.contracts.labels import ExpectedRuleOutcome
from bidesk.contracts.results import PacketStatus, RuleResult, Worksheet
from bidesk.contracts.rules import OUTCOME_SEVERITY, Outcome, aggregate_outcome
from bidesk.evals.graders.population import GradedPacket
from bidesk.evals.stats import Tally

# LATE results come from the receipt log, identical for every config; grading them would pad the material
# denominator with a pair no extraction can miss. The C-oracle gate covers receipt handling.
GRADED_STATUSES: frozenset[PacketStatus] = frozenset({"REVIEWED"})
ABSTAINING_OUTCOMES: frozenset[Outcome] = frozenset({"CANNOT_DETERMINE", "NEEDS_REVIEW"})
TWIN_FREE_RULE = "R12"
# R01 comes from the receipt log, identical in every run by construction, so it says nothing about model stability.
RECEIPT_RULE = "R01"


def rule_outcomes(results: list[RuleResult]) -> dict[str, Outcome]:
    """Aggregate outcome per rule that has at least one result."""
    grouped: dict[str, list[Outcome]] = {}
    for result in results:
        grouped.setdefault(result.rule_id, []).append(result.outcome)
    return {rule_id: aggregate_outcome(outcomes) for rule_id, outcomes in grouped.items()}


@dataclass
class OutcomeGrades:
    false_pass_material: Tally = field(default_factory=Tally)
    material_recall: Tally = field(default_factory=Tally)
    rule_outcome_accuracy: Tally = field(default_factory=Tally)
    abstention: Tally = field(default_factory=Tally)
    material_on_failed_packets: int = 0
    missing_rule_results: int = 0
    confusion: dict[Outcome, dict[Outcome, int]] = field(
        default_factory=lambda: {expected: dict.fromkeys(OUTCOME_SEVERITY, 0) for expected in OUTCOME_SEVERITY}
    )
    packet_correct: dict[str, bool] = field(default_factory=dict)
    errors: list[ErrorExample] = field(default_factory=list)

    def metrics(self) -> dict[str, Proportion]:
        return {
            "false_pass_material": self.false_pass_material.proportion(),
            "material_recall": self.material_recall.proportion(),
            "rule_outcome_accuracy": self.rule_outcome_accuracy.proportion(),
            "abstention": self.abstention.proportion(),
        }

    def confusion_matrix(self) -> ConfusionMatrix:
        return ConfusionMatrix(counts=self.confusion)


def grade_outcomes(packets: list[GradedPacket]) -> OutcomeGrades:
    grades = OutcomeGrades()
    for packet in packets:
        packet_id = packet.label.packet_id
        expected_by_rule = packet.label.expected_by_rule
        if packet.status == "FAILED_MODEL":
            grades.packet_correct[packet_id] = False
            failed_material = sum(expected.outcome == "MATERIAL_DEFECT" for expected in expected_by_rule.values())
            grades.material_on_failed_packets += failed_material
            # A packet the model failed on detected nothing: its defects count against recall, never as false passes.
            grades.material_recall.add_counts(0, failed_material)
            continue
        if packet.status not in GRADED_STATUSES:
            continue
        predicted_by_rule = rule_outcomes(packet.results)
        all_correct = True
        for rule_id, expected in expected_by_rule.items():
            predicted = predicted_by_rule.get(rule_id)
            correct = predicted == expected.outcome
            all_correct = all_correct and correct
            grades.rule_outcome_accuracy.add(correct)
            if expected.outcome == "MATERIAL_DEFECT":
                grades.false_pass_material.add(predicted == "PASS")
                grades.material_recall.add(correct)
            if expected.outcome == "CANNOT_DETERMINE":
                grades.abstention.add(predicted in ABSTAINING_OUTCOMES)
            if predicted is None:
                grades.missing_rule_results += 1
            else:
                grades.confusion[expected.outcome][predicted] += 1
            if not correct:
                grades.errors.append(_error_example(packet, rule_id, expected, predicted))
        grades.packet_correct[packet_id] = all_correct
    return grades


def _error_example(
    packet: GradedPacket, rule_id: str, expected: ExpectedRuleOutcome, predicted: Outcome | None
) -> ErrorExample:
    rule_results = [result for result in packet.results if result.rule_id == rule_id]
    quotes = [citation.quote for result in rule_results for citation in result.evidence]
    return ErrorExample(
        packet_id=packet.label.packet_id,
        rule_id=rule_id,
        expected=expected.outcome,
        predicted=predicted,
        expected_reason_codes=expected.reason_codes,
        predicted_reason_codes=[result.reason_code for result in rule_results],
        defect_classes=[defect.defect_class for defect in packet.label.injected if defect.rule_id == rule_id],
        evidence_quote=quotes[0] if quotes else None,
    )


def _outcomes_except_r12(results: list[RuleResult]) -> dict[str, Outcome]:
    return {rule_id: outcome for rule_id, outcome in rule_outcomes(results).items() if rule_id != TWIN_FREE_RULE}


def grade_twins(twin_reviews: list[PacketReview], labels: Labels, originals: dict[str, GradedPacket]) -> Tally:
    """A twin counts as identical only when twin and original were both reviewed and agree on every rule but R12."""
    tally = Tally()
    for twin in twin_reviews:
        original_id = labels.packets[twin.packet_id].twin_of
        original = originals.get(original_id) if original_id else None
        tally.add(
            original is not None
            and original.status == "REVIEWED"
            and twin.status == "REVIEWED"
            and _outcomes_except_r12(original.results) == _outcomes_except_r12(twin.rule_results)
        )
    return tally


class StabilityAgreement(Contract):
    """Packet-level agreement is the headline. Rule pairs inside one packet are correlated, so no interval is given.

    status_flip_packet_ids were REVIEWED in some runs and not in others: compared, and never identical.
    excluded_packet_ids were REVIEWED in no run, so no run has a model outcome to compare.
    """

    packets_identical: int
    packets_compared: int
    rule_pairs_identical: int
    rule_pairs_compared: int
    status_flip_packet_ids: list[str]
    excluded_packet_ids: list[str]


def grade_stability(runs: list[list[Worksheet]], packet_ids: list[str]) -> StabilityAgreement:
    """Agreement across runs over the packets REVIEWED in at least one run; a packet REVIEWED in no run is excluded.

    The packet status is part of the outcome: the officer sees a packet REVIEWED in one run and NOT_REVIEWED in
    another, so such a packet never agrees. R01 is left out, and a rule counts for a packet only when at least one run
    has a result for it; a run with no result for a counted rule disagrees on it. A packet agrees when its status and
    every counted rule's aggregate outcome are the same in every run.
    """
    status_by_run = [
        {packet_id: status for worksheet in run for packet_id, status in worksheet.packet_status.items()}
        for run in runs
    ]
    results_by_run = [
        {packet_id: results for worksheet in run for packet_id, results in worksheet.rule_results.items()}
        for run in runs
    ]
    reviewed_in_runs = {
        packet_id: [statuses.get(packet_id) == "REVIEWED" for statuses in status_by_run] for packet_id in packet_ids
    }
    compared = [packet_id for packet_id in packet_ids if any(reviewed_in_runs[packet_id])]
    status_flips = [packet_id for packet_id in compared if not all(reviewed_in_runs[packet_id])]
    packets, pairs = Tally(), Tally()
    for packet_id in compared:
        outcomes_by_run = [rule_outcomes(results.get(packet_id, [])) for results in results_by_run]
        rule_ids = sorted({rule_id for outcomes in outcomes_by_run for rule_id in outcomes} - {RECEIPT_RULE})
        agreeing = [len({outcomes.get(rule_id) for outcomes in outcomes_by_run}) == 1 for rule_id in rule_ids]
        pairs.add_counts(sum(agreeing), len(agreeing))
        packets.add(packet_id not in status_flips and all(agreeing))
    return StabilityAgreement(
        packets_identical=packets.num,
        packets_compared=packets.den,
        rule_pairs_identical=pairs.num,
        rule_pairs_compared=pairs.den,
        status_flip_packet_ids=status_flips,
        excluded_packet_ids=[packet_id for packet_id in packet_ids if packet_id not in compared],
    )
