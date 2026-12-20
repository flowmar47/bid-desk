"""Guard-scenario grader (contracts.md section 9): scripted decisions against the C-oracle worksheet."""

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bidesk.contracts.evals import Labels, Proportion
from bidesk.contracts.labels import GuardScenario
from bidesk.contracts.results import DecisionInput, Worksheet, finding_id
from bidesk.core.decisions import WORKSHEET_PROPOSER, DecisionLog, InvalidDecision
from bidesk.core.guard import guard
from bidesk.evals.stats import Tally

SCENARIO_OFFICER = "officer:eval-guard-scenarios"
# A fixed clock keeps every scenario's decision log byte-identical from run to run.
SCENARIO_CLOCK_START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


def _scenario_correct(scenario: GuardScenario, worksheet: Worksheet | None, log_path: Path) -> bool:
    """A missing oracle worksheet or a decision the log refuses fails the scenario instead of aborting the grade."""
    if worksheet is None:
        return False
    log = DecisionLog(log_path)
    try:
        for index, decision in enumerate(scenario.decisions):
            log.append(
                worksheet,
                DecisionInput(
                    finding_id=finding_id(decision.packet_id, decision.rule_id, decision.reason_code, decision.subject),
                    worksheet_hash=worksheet.worksheet_hash,
                    action=decision.action,
                    clause_id=decision.clause_id,
                    reason=decision.reason,
                    distinguishing_reason=decision.distinguishing_reason,
                    officer_id=SCENARIO_OFFICER,
                    proposer_id=WORKSHEET_PROPOSER,
                ),
                ts=SCENARIO_CLOCK_START + timedelta(minutes=index),
            )
    except InvalidDecision:
        return False
    violated = {violation.group_key for violation in guard(worksheet, log.entries()).violations}
    return (not violated) == scenario.expected_clear and violated == set(scenario.expected_violation_groups)


def grade_guard(oracle_worksheets: dict[str, Worksheet], labels: Labels) -> tuple[Proportion, list[str]]:
    """Scenarios graded correct, and the ids of the failing ones. Each scenario gets its own empty decision log."""
    tally = Tally()
    failing = []
    with tempfile.TemporaryDirectory(prefix="bidesk-guard-") as directory:
        for index, scenario in enumerate(labels.guard_scenarios):
            log_path = Path(directory) / f"{index:03d}-{scenario.scenario_id}.jsonl"
            correct = _scenario_correct(scenario, oracle_worksheets.get(scenario.solicitation_id), log_path)
            tally.add(correct)
            if not correct:
                failing.append(scenario.scenario_id)
    return tally.proportion(), failing
