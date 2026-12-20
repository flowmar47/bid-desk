"""Equal-treatment guard scenarios, built from consistency groups the C-oracle worksheet will produce."""

from dataclasses import dataclass

from bidesk.contracts.labels import GuardScenario, ScenarioDecision
from bidesk.contracts.results import DecisionAction
from bidesk.contracts.rules import REASON_CATALOG, Rulebook
from synth.outcomes import PacketOutcome, SolicitationOutcome


@dataclass(frozen=True)
class Plan:
    scenario_id: str
    solicitation_id: str
    group_key: str
    actions: tuple[DecisionAction, ...]
    distinguishing: tuple[bool, ...]
    description: str


PLANS = (
    Plan(
        "GS-01",
        "Q-2026-014",
        "R08:NOTARY_BLOCK_BLANK",
        ("waive", "confirm"),
        (False, False),
        "Two blank notary blocks: one waived, the other confirmed, with no distinguishing reason.",
    ),
    Plan(
        "GS-02",
        "Q-2026-014",
        "R08:NOTARY_BLOCK_BLANK",
        ("waive", "waive"),
        (False, False),
        "Two blank notary blocks, both waived under the notarial-defect clause.",
    ),
    Plan(
        "GS-03",
        "Q-2026-014",
        "R08:NOTARY_BLOCK_BLANK",
        ("waive", "confirm"),
        (True, True),
        "Two blank notary blocks treated differently, each decision recording a distinguishing reason.",
    ),
    Plan(
        "GS-04",
        "Q-2026-009",
        "R02:SECURITY_INSUFFICIENT",
        ("override", "confirm"),
        (False, False),
        "Two 5% bonds after the 10% amendment: one overridden, one confirmed.",
    ),
    Plan(
        "GS-05",
        "Q-2026-009",
        "R02:SECURITY_INSUFFICIENT",
        ("confirm", "confirm"),
        (False, False),
        "Two 5% bonds after the 10% amendment, both confirmed.",
    ),
    Plan(
        "GS-06",
        "Q-2026-022",
        "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
        ("waive", "confirm"),
        (False, False),
        "Two unacknowledged clarification addenda: one waived, one confirmed.",
    ),
    Plan(
        "GS-07",
        "Q-2026-022",
        "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
        ("waive", "waive"),
        (False, False),
        "Two unacknowledged clarification addenda, both waived as minor irregularities.",
    ),
    Plan(
        "GS-08",
        "Q-2026-014",
        "R11:EXTENSION_CORRECTED",
        ("waive", "confirm", "waive"),
        (False, False, False),
        "Three corrected extensions: two waived under ITB-12, one confirmed.",
    ),
    Plan(
        "GS-09",
        "Q-2026-031",
        "R12:QUALIFICATION_ESCALATION",
        ("override", "confirm"),
        (True, False),
        "Two escalation clauses treated differently, only one decision recording a distinguishing reason.",
    ),
    Plan(
        "GS-10",
        "Q-2026-031",
        "R12:QUALIFICATION_ESCALATION",
        ("override", "override"),
        (False, False),
        "Two escalation clauses, both overridden.",
    ),
)


def guard_scenarios(
    packets: dict[str, list[PacketOutcome]],
    solicitations: dict[str, SolicitationOutcome],
    rulebooks: dict[str, Rulebook],
) -> list[GuardScenario]:
    scenarios: list[GuardScenario] = []
    for plan in PLANS:
        members = solicitations[plan.solicitation_id].consistency_groups[plan.group_key]
        assert len(members) >= len(plan.actions), (plan.scenario_id, members)
        rule_id, reason_code = plan.group_key.split(":")
        assert "waive" not in plan.actions or REASON_CATALOG[reason_code][1] == "MINOR_IRREGULARITY", plan.scenario_id
        waiver_clause = next(
            spec.waiver_clause_id for spec in rulebooks[plan.solicitation_id].rules if spec.rule_id == rule_id
        )
        by_packet = {outcome.packet_id: outcome for outcome in packets[plan.solicitation_id]}
        decisions: list[ScenarioDecision] = []
        for packet_id, action, distinguishing in zip(members, plan.actions, plan.distinguishing, strict=False):
            finding = next(
                finding
                for finding in by_packet[packet_id].findings
                if finding.rule_id == rule_id and finding.reason_code == reason_code
            )
            decisions.append(
                ScenarioDecision(
                    packet_id=packet_id,
                    rule_id=rule_id,
                    reason_code=reason_code,
                    subject=finding.subject,
                    action=action,
                    clause_id=waiver_clause if action == "waive" else None,
                    reason=None if action == "confirm" else f"Officer {action} recorded for {packet_id}.",
                    distinguishing_reason=f"Facts specific to {packet_id} recorded on the bid file."
                    if distinguishing
                    else None,
                )
            )
        violated = len({decision.action for decision in decisions}) > 1 and not all(
            decision.distinguishing_reason for decision in decisions
        )
        scenarios.append(
            GuardScenario(
                scenario_id=plan.scenario_id,
                solicitation_id=plan.solicitation_id,
                description=plan.description,
                decisions=decisions,
                expected_clear=not violated,
                expected_violation_groups=[plan.group_key] if violated else [],
            )
        )
    return scenarios
