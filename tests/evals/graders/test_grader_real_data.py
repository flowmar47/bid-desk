"""The graders on gold facts sent through the real pipeline. Depends on the pipeline tests' shared builders."""

from functools import cache

import pytest

from bidesk.contracts.evals import Labels, PacketReview, Split
from bidesk.contracts.results import Worksheet
from bidesk.core.pipeline import review_packet, review_solicitation
from bidesk.core.providers import OracleProvider
from bidesk.core.providers.oracle import gold_to_body
from bidesk.evals.graders import grade, grade_guard
from bidesk.evals.labels import load_labels
from tests.core_pipeline.pipeline_builders import DEMO_SOLICITATION, ORACLE, REPO_ROOT, SOURCES, oracle_fake, result

# Metrics a perfect run scores 0 on; every other metric scores num == den.
ZERO_WHEN_PERFECT = {"false_pass_material", "clean_control_overflag"}


@cache
def labels() -> Labels:
    return load_labels(REPO_ROOT)


@cache
def oracle_worksheets() -> dict[str, Worksheet]:
    provider = OracleProvider(SOURCES.labels_dir())
    return {
        solicitation: review_solicitation(solicitation, provider, ORACLE, SOURCES)
        for solicitation in labels().solicitations
    }


@cache
def oracle_twins() -> tuple[PacketReview, ...]:
    provider = OracleProvider(SOURCES.labels_dir())
    twin_ids = sorted(packet for packet, label in labels().packets.items() if label.twin_of)
    return tuple(review_packet(packet, provider, ORACLE, SOURCES) for packet in twin_ids)


@pytest.mark.parametrize("split", ["dev", "test"])
def test_gold_facts_through_the_pipeline_grade_perfect_on_every_metric(split: Split) -> None:
    loaded = labels()
    solicitations = loaded.splits[split]
    twins = list(oracle_twins()) if split == "test" else []

    report = grade(
        "C-oracle", split, [oracle_worksheets()[solicitation] for solicitation in solicitations], twins, loaded
    )

    imperfect = {
        name: (proportion.num, proportion.den)
        for name, proportion in report.metrics.items()
        if proportion.num != (0 if name in ZERO_WHEN_PERFECT else proportion.den)
    }
    assert imperfect == {}
    assert report.errors == []
    assert all(report.packet_correct.values())
    assert report.counts["hard_negative_false_positives"] == 0
    split_packets = [
        label for label in loaded.packets.values() if label.solicitation_id in solicitations and label.twin_of is None
    ]
    assert report.n_packets == len(split_packets)
    # Counted straight from the labels: every labeled MATERIAL pair on an operative packet is graded once. LATE and
    # SUPERSEDED packets are receipt-log outcomes, not graded as model quality.
    excluded = {
        packet_id
        for solicitation_id in solicitations
        for packet_id in loaded.solicitations[solicitation_id].excluded_packets
    }
    assert report.counts["labeled_material"] == sum(
        expected.outcome == "MATERIAL_DEFECT"
        for label in split_packets
        if label.packet_id not in excluded
        for expected in label.expected_by_rule.values()
    )


def test_every_guard_scenario_passes_against_the_oracle_worksheets() -> None:
    proportion, failing = grade_guard(oracle_worksheets(), labels())

    assert (proportion.num, proportion.den, failing) == (10, 10, [])


def test_a_qualification_the_real_verifier_rejects_counts_against_citation_verified_once_per_copy() -> None:
    loaded = labels()
    reviewed = oracle_worksheets()[DEMO_SOLICITATION]
    packet_id = next(packet for packet, extraction in sorted(reviewed.extractions.items()) if extraction.qualifications)
    body = gold_to_body(loaded.packets[packet_id].facts)
    first = body.qualifications[0]
    invented = first.model_copy(update={"citation": first.citation.model_copy(update={"quote": "Not on any page."})})
    corrupted = body.model_copy(update={"qualifications": [invented, invented, *body.qualifications[1:]]})
    provider = oracle_fake(DEMO_SOLICITATION, {packet_id: result(corrupted.model_dump(mode="json"))})
    sheet = review_solicitation(DEMO_SOLICITATION, provider, ORACLE, SOURCES)
    sheets = [
        sheet if solicitation == DEMO_SOLICITATION else oracle_worksheets()[solicitation]
        for solicitation in loaded.splits["test"]
    ]

    report = grade("C-oracle", "test", sheets, list(oracle_twins()), loaded)

    # The engine reports the two identical rejected copies as one R12 result.
    rejections = [item for item in sheet.rule_results[packet_id] if item.reason_code == "QUALIFICATION_UNVERIFIED"]
    assert len(rejections) == 1
    # Both copies are kept in the extraction and both count as rejected claims.
    citation_verified = report.metrics["citation_verified"]
    assert citation_verified.num == citation_verified.den - 2
