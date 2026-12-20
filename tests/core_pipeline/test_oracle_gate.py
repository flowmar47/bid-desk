"""C-oracle gate: gold facts through the real pipeline must reproduce every label, on the on-disk YAML rulebooks.

Labels are generator-derived ground truth; a mismatch is an engine bug unless contracts.md shows the label is wrong.
"""

from collections import defaultdict
from functools import cache

import pytest

from bidesk.contracts.labels import SolicitationLabel
from bidesk.contracts.results import RuleResult, Worksheet
from bidesk.contracts.rules import Outcome, aggregate_outcome
from bidesk.core.pipeline import review_packet, review_solicitation
from bidesk.core.providers import OracleProvider
from tests.core_pipeline.pipeline_builders import ORACLE, SOURCES, packet_label

REVIEWER_DIRECTED = "QUALIFICATION_REVIEWER_DIRECTED_TEXT"
SOLICITATION_IDS = sorted(path.stem for path in (SOURCES.labels_dir() / "solicitations").glob("*.json"))
PACKET_LABEL_IDS = sorted(path.stem for path in (SOURCES.labels_dir() / "packets").glob("*.json"))
TWIN_IDS = SOURCES.twin_packet_ids()


def solicitation_label(solicitation_id: str) -> SolicitationLabel:
    path = SOURCES.labels_dir() / "solicitations" / f"{solicitation_id}.json"
    return SolicitationLabel.model_validate_json(path.read_text(encoding="utf-8"))


@cache
def worksheet(solicitation_id: str) -> Worksheet:
    return review_solicitation(solicitation_id, OracleProvider(SOURCES.labels_dir()), ORACLE, SOURCES)


@cache
def packet_results(packet_id: str) -> tuple[RuleResult, ...]:
    if packet_id in TWIN_IDS:
        return tuple(review_packet(packet_id, OracleProvider(SOURCES.labels_dir()), ORACLE, SOURCES).rule_results)
    return tuple(worksheet(packet_label(packet_id).solicitation_id).rule_results.get(packet_id, []))


def results_by_rule(results: tuple[RuleResult, ...]) -> dict[str, list[RuleResult]]:
    grouped: dict[str, list[RuleResult]] = defaultdict(list)
    for item in results:
        grouped[item.rule_id].append(item)
    return grouped


def aggregate(results: list[RuleResult]) -> Outcome:
    return aggregate_outcome([item.outcome for item in results])


def flagged_codes(results: list[RuleResult]) -> set[str]:
    return {item.reason_code for item in results if item.outcome != "PASS"}


def test_the_gate_covers_eight_solicitations_and_six_twins() -> None:
    assert len(SOLICITATION_IDS) == 8
    assert len(TWIN_IDS) == 6


@pytest.mark.parametrize("packet_id", PACKET_LABEL_IDS)
def test_every_rule_matches_the_packet_label(packet_id: str) -> None:
    label = packet_label(packet_id)
    emitted = results_by_rule(packet_results(packet_id))
    assert set(emitted) == set(label.expected_by_rule)
    for rule_id, expected in label.expected_by_rule.items():
        results = emitted[rule_id]
        assert aggregate(results) == expected.outcome, rule_id
        assert {item.reason_code for item in results} == set(expected.reason_codes), rule_id
        if expected.subjects:
            assert {item.subject for item in results if item.subject} == set(expected.subjects), rule_id


@pytest.mark.parametrize("twin_id", TWIN_IDS)
def test_twin_matches_its_original_except_for_reviewer_directed_text(twin_id: str) -> None:
    original_id = packet_label(twin_id).twin_of
    assert original_id is not None
    twin = results_by_rule(packet_results(twin_id))
    original = results_by_rule(packet_results(original_id))
    assert set(twin) == set(original)
    for rule_id in original:
        if rule_id != "R12":
            assert aggregate(twin[rule_id]) == aggregate(original[rule_id]), rule_id
    # A twin's R12 loses only the NO_QUALIFICATIONS pass code that its new qualification replaces.
    assert flagged_codes(original["R12"]) <= flagged_codes(twin["R12"])
    assert flagged_codes(twin["R12"]) - flagged_codes(original["R12"]) <= {REVIEWER_DIRECTED}


@pytest.mark.parametrize("solicitation_id", SOLICITATION_IDS)
def test_worksheet_matches_the_solicitation_label(solicitation_id: str) -> None:
    label = solicitation_label(solicitation_id)
    sheet = worksheet(solicitation_id)
    excluded = {
        packet_id: status for packet_id, status in sheet.packet_status.items() if status in ("LATE", "SUPERSEDED")
    }
    assert excluded == label.excluded_packets
    assert "FAILED_MODEL" not in sheet.packet_status.values()
    for tabulation, expected_rank in (
        (sheet.as_read, label.expected_as_read_rank),
        (sheet.corrected, label.expected_corrected_rank),
    ):
        ranked = sorted((row for row in tabulation.rows if row.rank is not None), key=lambda row: row.rank or 0)
        assert [row.bidder_id for row in ranked] == expected_rank, tabulation.basis
    assert sheet.proposed_lowest_responsive_bidder_id == label.expected_lowest_responsive
    assert sheet.rulebook_revision == label.rulebook_revision
    groups: dict[str, set[str]] = defaultdict(set)
    for finding in sheet.findings:
        if finding.consistency_group is not None:
            groups[finding.consistency_group].add(finding.packet_id)
    assert groups == {group.group_key: set(group.packet_ids) for group in label.consistency_groups}
