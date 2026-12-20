"""The equal-treatment guard (contracts.md section 9): the award memo waits until like findings are treated alike."""

from bidesk.contracts.results import Decision, Finding, GuardResult, GuardViolation, Worksheet
from bidesk.core.decisions import current_decisions


def guard(worksheet: Worksheet, decisions: list[Decision]) -> GuardResult:
    current = current_decisions(worksheet, decisions)
    undecided = [finding.finding_id for finding in worksheet.findings if finding.finding_id not in current]
    failed = sorted(packet_id for packet_id, status in worksheet.packet_status.items() if status == "FAILED_MODEL")
    groups: dict[str, list[Finding]] = {}
    for finding in worksheet.findings:
        if finding.consistency_group is not None:
            groups.setdefault(finding.consistency_group, []).append(finding)
    violations = []
    for group_key in sorted(groups):
        decided = [current[finding.finding_id] for finding in groups[group_key] if finding.finding_id in current]
        mixed = len({decision.action for decision in decided}) > 1
        if mixed and not all((decision.distinguishing_reason or "").strip() for decision in decided):
            summary = "; ".join(f"{decision.finding_id}: {decision.action}" for decision in decided)
            violations.append(
                GuardViolation(
                    group_key=group_key,
                    finding_ids=[decision.finding_id for decision in decided],
                    actions=[decision.action for decision in decided],
                    message=(
                        f"Like findings in {group_key} received different decisions ({summary}). Make them consistent "
                        "or record a distinguishing reason on every decision in the group."
                    ),
                )
            )
    return GuardResult(
        clear=not (undecided or failed or violations),
        undecided_finding_ids=undecided,
        failed_packet_ids=failed,
        violations=violations,
    )
