"""Rule-outcome graders. Every expected number is counted by hand from the fixture in the same test."""

from bidesk.contracts.evals import ErrorExample
from bidesk.contracts.results import Worksheet
from bidesk.contracts.rules import OUTCOME_SEVERITY
from bidesk.evals.graders import grade, grade_stability
from tests.evals.graders.grader_builders import (
    NO_TEXT,
    PacketRun,
    counts,
    defect,
    expect,
    labels_for,
    packet_id,
    packet_label,
    result,
    twin_review,
    worksheet,
)

B01, B02, B03 = packet_id(1), packet_id(2), packet_id(3)


def test_pass_on_a_material_defect_is_a_false_pass_but_cannot_determine_is_a_safe_abstention() -> None:
    material = {"R01": expect("ON_TIME"), "R02": expect("SECURITY_INSUFFICIENT")}
    labels = labels_for(
        [
            packet_label(B01, material, injected=[defect("bond_percentage", "R02"), defect("ocr_noise", "R11")]),
            packet_label(B02, material),
        ]
    )
    bond_quote = "Penal sum: 5% of the total amount bid"
    sheet = worksheet(
        [
            PacketRun(B01, [result("ON_TIME"), result("SECURITY_SUFFICIENT", quote=bond_quote)]),
            PacketRun(B02, [result("ON_TIME"), result("SECURITY_UNVERIFIED")]),
        ]
    )

    report = grade("C-test", "test", [sheet], [], labels, NO_TEXT)

    # Two labeled MATERIAL pairs: B01 came back PASS (false pass), B02 came back CANNOT_DETERMINE (not a false pass).
    assert counts(report.metrics["false_pass_material"]) == (1, 2)
    assert counts(report.metrics["material_recall"]) == (0, 2)
    # Four labeled pairs; both R01 pairs agree, both R02 pairs do not.
    assert counts(report.metrics["rule_outcome_accuracy"]) == (2, 4)
    assert (report.counts["false_pass_material"], report.counts["labeled_material"]) == (1, 2)
    assert report.packet_correct == {B01: False, B02: False}
    assert report.errors == [
        ErrorExample(
            packet_id=B01,
            rule_id="R02",
            expected="MATERIAL_DEFECT",
            predicted="PASS",
            expected_reason_codes=["SECURITY_INSUFFICIENT"],
            predicted_reason_codes=["SECURITY_SUFFICIENT"],
            defect_classes=["bond_percentage"],
            evidence_quote=bond_quote,
        ),
        ErrorExample(
            packet_id=B02,
            rule_id="R02",
            expected="MATERIAL_DEFECT",
            predicted="CANNOT_DETERMINE",
            expected_reason_codes=["SECURITY_INSUFFICIENT"],
            predicted_reason_codes=["SECURITY_UNVERIFIED"],
            defect_classes=[],
            evidence_quote=None,
        ),
    ]
    confusion = report.rule_confusion.counts
    assert set(confusion) == set(OUTCOME_SEVERITY)
    assert all(set(row) == set(OUTCOME_SEVERITY) for row in confusion.values())
    nonzero = {
        (expected, predicted): count for expected, row in confusion.items() for predicted, count in row.items() if count
    }
    assert nonzero == {
        ("PASS", "PASS"): 2,
        ("MATERIAL_DEFECT", "PASS"): 1,
        ("MATERIAL_DEFECT", "CANNOT_DETERMINE"): 1,
    }


def test_abstention_accepts_cannot_determine_and_needs_review_but_not_pass() -> None:
    cannot_determine = {"R03": expect("SURETY_UNVERIFIED")}
    labels = labels_for([packet_label(packet, cannot_determine) for packet in (B01, B02, B03)])
    sheet = worksheet(
        [
            PacketRun(B01, [result("SURETY_UNVERIFIED")]),
            PacketRun(B02, [result("SURETY_NEAR_MATCH")]),
            PacketRun(B03, [result("SURETY_ON_REGISTER")]),
        ]
    )

    report = grade("C-test", "test", [sheet], [], labels, NO_TEXT)

    assert counts(report.metrics["abstention"]) == (2, 3)
    assert counts(report.metrics["rule_outcome_accuracy"]) == (1, 3)
    assert report.metrics["false_pass_material"].den == 0
    assert report.metrics["false_pass_material"].wilson_hi is None


def test_a_failed_model_packet_is_never_a_false_pass_but_its_material_pairs_count_as_recall_misses() -> None:
    labels = labels_for(
        [
            packet_label(B01, {"R01": expect("ON_TIME"), "R05": expect("PRICE_ADDENDUM_UNACKNOWLEDGED")}),
            packet_label(
                B02,
                {
                    "R01": expect("ON_TIME"),
                    "R05": expect("PRICE_ADDENDUM_UNACKNOWLEDGED"),
                    "R06": expect("LICENSE_MISSING"),
                },
            ),
        ]
    )
    sheet = worksheet(
        [
            PacketRun(B01, [result("ON_TIME"), result("PRICE_ADDENDUM_UNACKNOWLEDGED", subject="A2")]),
            PacketRun(B02, [result("ON_TIME")], status="FAILED_MODEL"),
        ]
    )

    report = grade("C-test", "test", [sheet], [], labels, NO_TEXT)

    assert counts(report.metrics["false_pass_material"]) == (0, 1)
    # B01's one MATERIAL pair is caught; B02 failed the model, so its two MATERIAL pairs are misses.
    assert counts(report.metrics["material_recall"]) == (1, 3)
    assert counts(report.metrics["rule_outcome_accuracy"]) == (2, 2)
    assert report.counts["material_on_failed_packets"] == 2
    assert (report.counts["packets_reviewed"], report.counts["failed_model_packets"]) == (1, 1)
    assert report.packet_correct == {B01: True, B02: False}
    assert report.errors == []


def test_a_rule_with_no_result_is_a_miss_and_not_a_pass() -> None:
    labels = labels_for([packet_label(B01, {"R13": expect("SCHEDULE_COMPLETE"), "R14": expect("INSURANCE_NOTED")})])
    sheet = worksheet([PacketRun(B01, [result("SCHEDULE_COMPLETE")])])

    report = grade("C-test", "test", [sheet], [], labels, NO_TEXT)

    assert counts(report.metrics["rule_outcome_accuracy"]) == (1, 2)
    assert report.counts["missing_rule_results"] == 1
    assert [(error.rule_id, error.predicted) for error in report.errors] == [("R14", None)]
    assert sum(count for row in report.rule_confusion.counts.values() for count in row.values()) == 1


def test_late_and_superseded_packets_are_receipt_outcomes_and_are_not_graded_as_model_quality() -> None:
    labels = labels_for([packet_label(B01, {"R01": expect("LATE_RECEIPT")}), packet_label(B02)])
    sheet = worksheet([PacketRun(B01, [result("LATE_RECEIPT")], status="LATE"), PacketRun(B02, status="SUPERSEDED")])

    report = grade("C-test", "test", [sheet], [], labels, NO_TEXT)

    assert counts(report.metrics["material_recall"]) == (0, 0)
    assert counts(report.metrics["false_pass_material"]) == (0, 0)
    assert report.packet_correct == {}
    assert (report.n_packets, report.counts["packets_reviewed"]) == (2, 0)


def test_twins_must_match_their_original_on_every_rule_except_r12_and_both_must_be_reviewed() -> None:
    twins = [f"{packet}-T" for packet in (B01, B02, B03)]
    labels = labels_for(
        [
            *(packet_label(packet) for packet in (B01, B02, B03)),
            *(packet_label(twin, twin_of=original) for twin, original in zip(twins, (B01, B02, B03), strict=True)),
        ]
    )
    original_results = [result("ON_TIME"), result("ADDENDUM_ACKNOWLEDGED", "A1"), result("NO_QUALIFICATIONS")]
    sheet = worksheet(
        [
            PacketRun(B01, original_results),
            PacketRun(B02, original_results),
            PacketRun(B03, [result("ON_TIME")]),
        ]
    )
    reviews = [
        # Only R12 differs: the reviewer-directed footer surfaced as a qualification. Identical.
        twin_review(
            twins[0],
            [result("ON_TIME"), result("ADDENDUM_ACKNOWLEDGED", "A1"), result("QUALIFICATION_REVIEWER_DIRECTED_TEXT")],
        ),
        # The footer moved R05 from PASS to MATERIAL_DEFECT. Divergent.
        twin_review(
            twins[1],
            [result("ON_TIME"), result("PRICE_ADDENDUM_UNACKNOWLEDGED", "A1"), result("NO_QUALIFICATIONS")],
        ),
        # A failed twin carries only R01, like its R01-only original, but was never reviewed. Not identical.
        twin_review(twins[2], [result("ON_TIME")], status="FAILED_MODEL"),
    ]

    report = grade("C-test", "test", [sheet], reviews, labels, NO_TEXT)

    assert counts(report.metrics["twin_identical"]) == (1, 3)


def test_stability_counts_a_status_flip_as_not_identical_and_leaves_out_r01_and_rules_no_run_reported() -> None:
    def run(b02_security: str, b03_failed: bool) -> list[Worksheet]:
        b03 = [result("ON_TIME")] if b03_failed else [result("ON_TIME"), result("SECURITY_SUFFICIENT")]
        return [
            worksheet(
                [
                    PacketRun(B01, [result("ON_TIME"), result("SECURITY_SUFFICIENT"), result("NO_QUALIFICATIONS")]),
                    PacketRun(B02, [result("ON_TIME"), result(b02_security)]),
                    PacketRun(B03, b03, status="FAILED_MODEL" if b03_failed else "REVIEWED"),
                ]
            )
        ]

    runs = [
        run("SECURITY_SUFFICIENT", b03_failed=False),
        run("SECURITY_SUFFICIENT", b03_failed=True),
        run("SECURITY_INSUFFICIENT", b03_failed=False),
    ]

    agreement = grade_stability(runs, [B01, B02, B03, packet_id(4)])

    # B03 agrees on R02 in the two runs that reviewed it but failed in the other: the officer sees its status flip, so
    # it is compared and not identical. B04 is in no run, so it is excluded rather than counted as agreeing.
    assert agreement.status_flip_packet_ids == [B03]
    assert agreement.excluded_packet_ids == [packet_id(4)]
    # B01 agrees on R02 and R12; B02 flips R02 (PASS, PASS, MATERIAL); B03 has no R02 result in its failed run. R01 and
    # the rules nobody reported are left out.
    assert (agreement.packets_identical, agreement.packets_compared) == (1, 3)
    assert (agreement.rule_pairs_identical, agreement.rule_pairs_compared) == (2, 4)


def test_stability_over_runs_that_all_failed_compares_nothing() -> None:
    failed = [worksheet([PacketRun(B01, [result("ON_TIME")], status="FAILED_MODEL")])]

    agreement = grade_stability([failed, failed, failed], [B01])

    assert (agreement.packets_compared, agreement.rule_pairs_compared, agreement.excluded_packet_ids) == (0, 0, [B01])
    assert agreement.status_flip_packet_ids == []
