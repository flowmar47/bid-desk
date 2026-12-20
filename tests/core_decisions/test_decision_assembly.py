from datetime import timedelta

import pytest

from bidesk.contracts.packet import ReceiptEntry
from bidesk.contracts.results import worksheet_digest
from bidesk.core.assembly import assemble_worksheet
from bidesk.core.rules import classify_receipts
from tests.core_decisions.decision_builders import (
    NOT_FOUND,
    OPENING,
    SOLICITATION_ID,
    Scenario,
    assemble,
    bidder_scenario,
    found,
    make_solicitation,
)

TWENTY = "One Hundred Twenty Thousand Dollars and No Cents"
TWENTY_FIVE = "One Hundred Twenty-Five Thousand Dollars and No Cents"
THIRTY = "One Hundred Thirty Thousand Dollars and No Cents"


def granite() -> Scenario:
    return bidder_scenario("P-GRANITE", "B-GRANITE", "Granite Ledger Co", total="$125,000.00", words=TWENTY_FIVE)


def bluefin() -> Scenario:
    return bidder_scenario("P-BLUEFIN", "B-BLUEFIN", "Bluefin Mechanical", total="$120,000.00", words=TWENTY)


def cedar() -> Scenario:
    return bidder_scenario("P-CEDAR", "B-CEDAR", "Cedar Row Builders", total="$130,000.00", words=THIRTY)


def entry(
    submission_id: str, bidder_id: str, packet_id: str, minutes_from_opening: int, solicitation: str = SOLICITATION_ID
) -> ReceiptEntry:
    return ReceiptEntry(
        submission_id=submission_id,
        solicitation_id=solicitation,
        bidder_id=bidder_id,
        packet_id=packet_id,
        received_at=OPENING + timedelta(minutes=minutes_from_opening),
    )


def test_receipts_operative_superseded_and_late() -> None:
    entries = [
        entry("S-2", "B-GRANITE", "P-GRANITE-2", -10),
        entry("S-1", "B-GRANITE", "P-GRANITE-1", -60),
        entry("S-3", "B-GRANITE", "P-GRANITE-3", 1),
        entry("S-4", "B-BLUEFIN", "P-BLUEFIN", 0),
        entry("S-5", "B-CEDAR", "P-CEDAR-OTHER", -5, solicitation="QF-2026-999"),
    ]
    assert classify_receipts(make_solicitation(), entries) == {
        "P-GRANITE-1": "SUPERSEDED",
        "P-GRANITE-2": "OPERATIVE",
        "P-GRANITE-3": "LATE",
        "P-BLUEFIN": "OPERATIVE",
    }


def test_simultaneous_receipts_resolve_by_submission_id() -> None:
    entries = [entry("S-9", "B-GRANITE", "P-B", -5), entry("S-1", "B-GRANITE", "P-A", -5)]
    assert classify_receipts(make_solicitation(), entries) == {"P-A": "SUPERSEDED", "P-B": "OPERATIVE"}


def test_corrected_ranking_differs_from_as_read() -> None:
    misread = bluefin().with_extraction(
        total_figures=found("$110,000.00", 2), total_words=found("One Hundred Ten Thousand Dollars and No Cents", 1)
    )
    worksheet = assemble([granite(), misread, cedar()])
    as_read = [(row.bidder_id, row.total_cents, row.rank) for row in worksheet.as_read.rows]
    corrected = [(row.bidder_id, row.total_cents, row.rank) for row in worksheet.corrected.rows]
    assert as_read == [("B-BLUEFIN", 11_000_000, 1), ("B-GRANITE", 12_500_000, 2), ("B-CEDAR", 13_000_000, 3)]
    assert corrected == [("B-BLUEFIN", 12_000_000, 1), ("B-GRANITE", 12_500_000, 2), ("B-CEDAR", 13_000_000, 3)]
    assert worksheet.proposed_lowest_responsive_bidder_id == "B-BLUEFIN"


def test_total_correction_can_reorder_the_ranking() -> None:
    low_on_paper = cedar().with_extraction(
        total_figures=found("$118,000.00", 2),
        total_words=found("One Hundred Eighteen Thousand Dollars and No Cents", 1),
    )
    worksheet = assemble([granite(), low_on_paper])
    assert [row.bidder_id for row in worksheet.as_read.rows] == ["B-CEDAR", "B-GRANITE"]
    assert [row.bidder_id for row in worksheet.corrected.rows] == ["B-GRANITE", "B-CEDAR"]
    assert worksheet.proposed_lowest_responsive_bidder_id == "B-GRANITE"


def test_ties_get_distinct_ranks_in_bidder_id_order() -> None:
    twin = bidder_scenario("P-AARDVARK", "B-AARDVARK", "Aardvark Air", total="$125,000.00", words=TWENTY_FIVE)
    worksheet = assemble([granite(), twin])
    assert [(row.bidder_id, row.rank) for row in worksheet.corrected.rows] == [("B-AARDVARK", 1), ("B-GRANITE", 2)]


def test_late_superseded_and_failed_packets() -> None:
    late = bluefin()
    superseded = cedar()
    failed = bidder_scenario(
        "P-DUNE", "B-DUNE", "Dune Air", total="$100,000.00", words="One Hundred Thousand Dollars and No Cents"
    )
    worksheet = assemble(
        [granite(), late, superseded, failed],
        receipt_status={"P-BLUEFIN": "LATE", "P-CEDAR": "SUPERSEDED"},
        failed=frozenset({"P-DUNE"}),
    )
    assert worksheet.packet_status == {
        "P-BLUEFIN": "LATE",
        "P-CEDAR": "SUPERSEDED",
        "P-DUNE": "FAILED_MODEL",
        "P-GRANITE": "REVIEWED",
    }
    assert [result.reason_code for result in worksheet.rule_results["P-BLUEFIN"]] == ["LATE_RECEIPT"]
    assert worksheet.rule_results["P-CEDAR"] == []
    assert [result.reason_code for result in worksheet.rule_results["P-DUNE"]] == ["ON_TIME"]
    assert worksheet.rule_results["P-GRANITE"][0].reason_code == "ON_TIME"
    assert [finding.finding_id for finding in worksheet.findings] == ["P-BLUEFIN/R01/LATE_RECEIPT"]
    statuses = {row.packet_id: (row.responsive_status, row.rank, row.total_cents) for row in worksheet.corrected.rows}
    assert statuses == {
        "P-GRANITE": ("RESPONSIVE", 1, 12_500_000),
        "P-BLUEFIN": ("EXCLUDED", None, None),
        "P-CEDAR": ("EXCLUDED", None, None),
        "P-DUNE": ("NOT_REVIEWED", None, None),
    }
    assert [row.packet_id for row in worksheet.corrected.rows] == ["P-GRANITE", "P-BLUEFIN", "P-CEDAR", "P-DUNE"]
    assert set(worksheet.extractions) == {"P-GRANITE"}
    assert set(worksheet.packet_sha256) == {"P-BLUEFIN", "P-CEDAR", "P-DUNE", "P-GRANITE"}
    assert worksheet.worksheet_hash == worksheet_digest(worksheet.model_dump(mode="json", exclude={"worksheet_hash"}))


def test_worksheet_hash_covers_the_whole_content() -> None:
    """contracts.md section 8: two configs replaying the same recordings, or a changed finding, change the hash."""
    first = assemble([granite(), bluefin()])
    other_config = assemble([granite(), bluefin()], config_id="C-other")
    fewer = assemble([granite(), bluefin()], receipt_status={"P-BLUEFIN": "LATE"})
    changed_finding = assemble([granite().with_extraction(bond_amount=found("5%", 7)), bluefin()])
    hashes = {first.worksheet_hash, other_config.worksheet_hash, fewer.worksheet_hash, changed_finding.worksheet_hash}
    assert len(hashes) == 4
    assert first.worksheet_hash == assemble([bluefin(), granite()]).worksheet_hash


def test_responsive_status_follows_the_most_severe_outcome() -> None:
    material = granite().with_extraction(bond_amount=found("5%", 7))
    undetermined = bluefin().with_extraction(sbe_pct=found("18", 13))
    review_only = cedar().with_extraction(bond_principal=found("Cedar Row Builders Inc", 9))
    worksheet = assemble([material, undetermined, review_only])
    statuses = {row.bidder_id: row.responsive_status for row in worksheet.corrected.rows}
    assert statuses == {
        "B-GRANITE": "NONRESPONSIVE_PROPOSED",
        "B-BLUEFIN": "UNDETERMINED",
        "B-CEDAR": "RESPONSIVE",
    }
    assert worksheet.proposed_lowest_responsive_bidder_id == "B-CEDAR"


def test_no_responsive_bidder_proposes_nobody() -> None:
    worksheet = assemble([granite().with_extraction(bond_amount=NOT_FOUND)])
    assert worksheet.proposed_lowest_responsive_bidder_id is None


def test_consistency_groups_need_two_packets() -> None:
    blank_notary = found("Notary Public: ____________", 15)
    worksheet = assemble(
        [
            granite().with_extraction(notary_present=blank_notary),
            bluefin().with_extraction(notary_present=blank_notary),
            cedar().with_extraction(validity_days=found("60 days", 17)),
        ]
    )
    groups = {finding.finding_id: finding.consistency_group for finding in worksheet.findings}
    assert groups == {
        "P-BLUEFIN/R08/NOTARY_BLOCK_BLANK": "R08:NOTARY_BLOCK_BLANK",
        "P-CEDAR/R10/VALIDITY_SHORT": None,
        "P-GRANITE/R08/NOTARY_BLOCK_BLANK": "R08:NOTARY_BLOCK_BLANK",
    }


def test_two_subjects_in_one_packet_do_not_form_a_group() -> None:
    worksheet = assemble([granite().with_extraction(addenda_refs=[])])
    finding = next(
        finding
        for finding in worksheet.findings
        if finding.result.reason_code == "CLARIFICATION_ADDENDUM_UNACKNOWLEDGED"
    )
    assert finding.finding_id == "P-GRANITE/R05/CLARIFICATION_ADDENDUM_UNACKNOWLEDGED/A1"
    assert finding.consistency_group is None


def test_findings_are_the_non_pass_results_in_packet_order() -> None:
    worksheet = assemble(
        [granite().with_extraction(bond_amount=found("5%", 7)), bluefin().with_extraction(validity_days=NOT_FOUND)]
    )
    assert [(finding.packet_id, finding.result.reason_code) for finding in worksheet.findings] == [
        ("P-BLUEFIN", "VALIDITY_NOT_STATED"),
        ("P-GRANITE", "SECURITY_INSUFFICIENT"),
    ]
    assert all(finding.result.outcome != "PASS" for finding in worksheet.findings)


def test_packet_missing_from_the_receipt_log_is_refused() -> None:
    scenario = granite()
    with pytest.raises(ValueError, match="receipt log"):
        assemble_worksheet(
            solicitation=make_solicitation(),
            config_id="C-test",
            rulebook=scenario.rulebook,
            packets=[scenario.packet],
            receipt_status={},
            extractions={},
            evaluations={},
            failed_packet_ids=set(),
            operating={},
        )


def test_operative_packet_without_evaluation_is_refused() -> None:
    scenario = granite()
    with pytest.raises(ValueError, match="no extraction"):
        assemble_worksheet(
            solicitation=make_solicitation(),
            config_id="C-test",
            rulebook=scenario.rulebook,
            packets=[scenario.packet],
            receipt_status={"P-GRANITE": "OPERATIVE"},
            extractions={},
            evaluations={},
            failed_packet_ids=set(),
            operating={},
        )
