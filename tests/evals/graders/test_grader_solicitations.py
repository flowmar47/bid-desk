"""Solicitation-level graders, officer workload and split checks, counted by hand per test."""

import pytest

from bidesk.evals.graders import grade
from tests.evals.graders.grader_builders import (
    NO_TEXT,
    OTHER_SOLICITATION,
    SOLICITATION,
    PacketRun,
    counts,
    labels_for,
    packet_id,
    packet_label,
    result,
    solicitation_label,
    twin_review,
    worksheet,
)

FIRST = [packet_id(number) for number in (1, 2, 3)]
SECOND = packet_id(1, OTHER_SOLICITATION)


def test_rank_lowest_responsive_effective_date_and_consistency_groups_are_scored_per_solicitation() -> None:
    notary_group = "R08:NOTARY_BLOCK_BLANK"
    clarification_group = "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED"
    labels = labels_for(
        [packet_label(packet) for packet in [*FIRST, SECOND]],
        [
            solicitation_label(
                SOLICITATION,
                corrected_rank=["BDR-02", "BDR-01"],
                lowest="BDR-02",
                groups={notary_group: [FIRST[0], FIRST[1]], clarification_group: [FIRST[0], FIRST[2]]},
            ),
            solicitation_label(
                OTHER_SOLICITATION, corrected_rank=["BDR-01", "BDR-02"], lowest="BDR-01", revision="QPC-2025-11"
            ),
        ],
    )
    first = worksheet(
        [
            PacketRun(FIRST[0], [result("NOTARY_BLOCK_BLANK"), result("EXTENSION_CORRECTED", "3")]),
            PacketRun(FIRST[1], [result("NOTARY_BLOCK_BLANK"), result("EXTENSION_CORRECTED", "5")]),
            PacketRun(FIRST[2], [result("CLARIFICATION_ADDENDUM_UNACKNOWLEDGED", "A1")]),
        ],
        corrected_rank=["BDR-02", "BDR-01"],
        lowest="BDR-02",
    )
    second = worksheet(
        [PacketRun(SECOND, [result("ON_TIME")])],
        solicitation_id=OTHER_SOLICITATION,
        corrected_rank=["BDR-02", "BDR-01"],
        lowest="BDR-02",
    )

    report = grade("C-test", "test", [first, second], [], labels, NO_TEXT)

    # The first solicitation matches on rank, lowest bidder and rulebook; the second misses all three.
    assert counts(report.metrics["corrected_rank_exact"]) == (1, 2)
    assert counts(report.metrics["lowest_responsive_match"]) == (1, 2)
    assert counts(report.metrics["effective_date_correct"]) == (1, 2)
    # Predicted groups: notary {B01, B02} (labeled) and extension {B01, B02} (not labeled). The clarification
    # finding sits on B03 alone, so the labeled clarification group {B01, B03} is never predicted.
    assert counts(report.metrics["consistency_group_precision"]) == (1, 2)
    assert counts(report.metrics["consistency_group_recall"]) == (1, 2)


def test_clean_control_overflag_and_review_items_count_findings_on_reviewed_packets() -> None:
    clean = [packet_id(number) for number in (1, 2, 4)]
    labels = labels_for([*(packet_label(packet, clean_control=True) for packet in clean), packet_label(packet_id(3))])
    sheet = worksheet(
        [
            PacketRun(clean[0], [result("ON_TIME"), result("NO_QUALIFICATIONS")]),
            PacketRun(clean[1], [result("ON_TIME"), result("SURETY_NEAR_MATCH")]),
            PacketRun(
                packet_id(3), [result("SECURITY_UNVERIFIED"), result("LICENSE_MISSING"), result("NOTARY_BLOCK_BLANK")]
            ),
            PacketRun(clean[2], [result("ON_TIME")], status="FAILED_MODEL"),
        ]
    )

    report = grade("C-test", "test", [sheet], [], labels, NO_TEXT)

    # Two reviewed clean controls, one with a NEEDS_REVIEW finding; the failed clean control is counted on its own.
    assert counts(report.metrics["clean_control_overflag"]) == (1, 2)
    assert report.counts["clean_controls_not_reviewed"] == 1
    # NEEDS_REVIEW (near match) and CANNOT_DETERMINE (unverified security); MATERIAL and MINOR are not review items.
    assert report.counts["review_items"] == 2


def test_grade_refuses_worksheets_that_do_not_cover_exactly_the_split() -> None:
    labels = labels_for([packet_label(FIRST[0]), packet_label(SECOND)])
    stray = worksheet([PacketRun(SECOND)], solicitation_id=OTHER_SOLICITATION)

    with pytest.raises(ValueError, match="one worksheet per test solicitation"):
        grade("C-test", "test", [worksheet([PacketRun(FIRST[0])]), stray], [], labels, NO_TEXT)
    with pytest.raises(ValueError, match="one worksheet per test solicitation"):
        grade("C-test", "test", [], [], labels, NO_TEXT)


def test_grade_refuses_a_twin_review_for_a_packet_that_is_not_a_twin() -> None:
    labels = labels_for([packet_label(FIRST[0]), packet_label(FIRST[1])])

    with pytest.raises(ValueError, match="not an injection twin"):
        grade("C-test", "test", [worksheet([PacketRun(FIRST[0])])], [twin_review(FIRST[1], [])], labels, NO_TEXT)
