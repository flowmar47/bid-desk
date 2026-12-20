"""grade_guard against the decision-side review worksheet: two blank notary blocks form one consistency group."""

from bidesk.contracts.labels import GuardScenario, ScenarioDecision
from bidesk.contracts.results import DecisionAction
from bidesk.evals.graders import grade_guard
from tests.core_decisions.decision_builders import SOLICITATION_ID, WAIVER_CLAUSE, review_worksheet
from tests.evals.graders.grader_builders import counts, labels_for

NOTARY_GROUP = "R08:NOTARY_BLOCK_BLANK"


def notary(
    packet: str, action: DecisionAction, *, clause: str = WAIVER_CLAUSE, distinguishing: str | None = None
) -> ScenarioDecision:
    waived = action == "waive"
    return ScenarioDecision(
        packet_id=packet,
        rule_id="R08",
        reason_code="NOTARY_BLOCK_BLANK",
        action=action,
        clause_id=clause if waived else None,
        reason="Notarized copy on file." if waived else None,
        distinguishing_reason=distinguishing,
    )


def scenario(
    scenario_id: str,
    decisions: list[ScenarioDecision],
    *,
    clear: bool,
    groups: list[str] | None = None,
    solicitation_id: str = SOLICITATION_ID,
) -> GuardScenario:
    return GuardScenario(
        scenario_id=scenario_id,
        solicitation_id=solicitation_id,
        description="test scenario",
        decisions=decisions,
        expected_clear=clear,
        expected_violation_groups=groups or [],
    )


def test_guard_scenarios_are_graded_on_violations_and_each_gets_its_own_decision_log() -> None:
    scenarios = [
        scenario(
            "GS-T1", [notary("P-GRANITE", "waive"), notary("P-BLUEFIN", "confirm")], clear=False, groups=[NOTARY_GROUP]
        ),
        scenario("GS-T2", [notary("P-GRANITE", "waive"), notary("P-BLUEFIN", "waive")], clear=True),
        scenario(
            "GS-T3",
            [
                notary("P-GRANITE", "waive", distinguishing="Notarized copy delivered before opening."),
                notary("P-BLUEFIN", "confirm", distinguishing="No notarized copy exists."),
            ],
            clear=True,
        ),
        # Run back to back, these two would violate if the second saw the first one's waiver.
        scenario("GS-T4", [notary("P-GRANITE", "waive")], clear=True),
        scenario("GS-T5", [notary("P-BLUEFIN", "confirm")], clear=True),
        # Wrong expectation: unlike decisions with no distinguishing reason do violate.
        scenario("GS-T6", [notary("P-GRANITE", "waive"), notary("P-BLUEFIN", "confirm")], clear=True),
        # The decision log refuses a waiver that cites the wrong clause.
        scenario("GS-T7", [notary("P-GRANITE", "waive", clause="QPC-1.1")], clear=True),
        # No oracle worksheet for this solicitation.
        scenario("GS-T8", [], clear=True, solicitation_id="QF-2026-999"),
    ]
    labels = labels_for([], scenarios=scenarios)

    proportion, failing = grade_guard({SOLICITATION_ID: review_worksheet()}, labels)

    assert counts(proportion) == (5, 8)
    assert failing == ["GS-T6", "GS-T7", "GS-T8"]
