"""Rule-outcome graders over (packet, rule) pairs: false PASS, recall, accuracy, abstention, twins and stability.

Graded pairs are the labeled rules of REVIEWED packets and of LATE packets, whose R01 LATE_RECEIPT result comes
from the receipt log. A FAILED_MODEL packet was not reviewed: its labeled MATERIAL_DEFECT pairs are counted on
their own and are never false passes. A SUPERSEDED packet has no results and no labeled rules. A rule with no
result is absent, never PASS.
"""

from dataclasses import dataclass, field

from bidesk.contracts.evals import ConfusionMatrix, ErrorExample, Labels, PacketReview, Proportion
from bidesk.contracts.labels import ExpectedRuleOutcome
from bidesk.contracts.results import PacketStatus, RuleResult, Worksheet
from bidesk.contracts.rules import OUTCOME_SEVERITY, RULE_IDS, Outcome, aggregate_outcome
from bidesk.evals.graders.population import GradedPacket
from bidesk.evals.stats import Tally

# LATE results come from the receipt log, identical for every config; grading them would pad the material
# denominator with a pair no extraction can miss. The C-oracle gate covers receipt handling.
GRADED_STATUSES: frozenset[PacketStatus] = frozenset({"REVIEWED"})
ABSTAINING_OUTCOMES: frozenset[Outcome] = frozenset({"CANNOT_DETERMINE", "NEEDS_REVIEW"})
TWIN_FREE_RULE = "R12"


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


def grade_stability(runs: list[list[Worksheet]], packet_ids: list[str]) -> Proportion:
    """Share of (packet, rule) pairs, over all 14 rules, whose aggregate outcome is the same in every run.

    A rule with no result in a run counts as absent, so a packet that failed the model in only some runs is unstable.
    """
    results_by_run = [
        {packet_id: results for worksheet in run for packet_id, results in worksheet.rule_results.items()}
        for run in runs
    ]
    tally = Tally()
    for packet_id in packet_ids:
        outcomes_by_run = [rule_outcomes(results.get(packet_id, [])) for results in results_by_run]
        for rule_id in RULE_IDS:
            tally.add(len({outcomes.get(rule_id) for outcomes in outcomes_by_run}) == 1)
    return tally.proportion()
