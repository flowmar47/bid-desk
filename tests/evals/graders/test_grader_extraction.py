"""Extraction graders: fields, as-written fidelity, citations and qualifications, counted by hand per test."""

import pytest

from bidesk.contracts.extraction import Citation, Extraction, LineItem, Qualification, SubcontractorEntry
from bidesk.contracts.labels import GoldCitation, GoldLineItem, GoldQualification, GoldSubcontractor, HardNegative
from bidesk.evals.graders import grade
from tests.evals.graders.grader_builders import (
    NO_TEXT,
    PacketRun,
    counts,
    defect,
    empty_extraction,
    empty_facts,
    found,
    gold,
    labels_for,
    packet_id,
    packet_label,
    packet_text,
    packets,
    unverified,
    worksheet,
)

B01 = packet_id(1)
ROW_1 = "1 | Mobilization | LS | 1 | $600.00 | $600.00"
ROW_2 = "2 | Storm drain pipe | LF | 2 | $200.00 | $400.00"
FIGURES_LINE = "TOTAL BID IN FIGURES: $1,000.00"


def test_field_exact_and_citation_page_match_pair_fields_by_name_item_number_and_value() -> None:
    facts = empty_facts(
        total_words=gold("One Thousand Dollars and No Cents", page=1, line=4),
        total_figures=gold("$1,000.00", page=1, line=5, quote=FIGURES_LINE),
        line_items=[
            GoldLineItem(
                item_no="1",
                quantity=gold("1", 2, 3, ROW_1),
                unit_price=gold("$600.00", 2, 3, ROW_1),
                extension=gold("$600.00", 2, 3, ROW_1),
            ),
            GoldLineItem(
                item_no="2",
                quantity=gold("2", 2, 4, ROW_2),
                unit_price=gold("$200.00", 2, 4, ROW_2),
                extension=gold("$400.00", 2, 4, ROW_2),
            ),
        ],
        addenda_refs=[gold("[X] Addendum No. 1", 3, 2), gold("[X] Addendum No. 2", 3, 3)],
    )
    extraction = empty_extraction(
        B01,
        total_words=unverified("One Thousand Dollars and No Cents", 1, 4),
        total_figures=found("$1,000.00 ", 1, 5, FIGURES_LINE),
        bond_amount=found("10%", 6, 2),
        line_items=[
            LineItem(
                item_no="1",
                quantity=found("1", 2, 3, ROW_1),
                unit_price=found("$600.00", 2, 3, ROW_1),
                extension=found("$600.00", 3, 3, ROW_1),
            ),
            LineItem(
                item_no="9",
                quantity=found("5", 2, 9),
                unit_price=found("$1.00", 2, 9),
                extension=found("$5.00", 2, 9),
            ),
        ],
        addenda_refs=[found("[X] Addendum  No. 2", 3, 3), found("[X] Addendum No. 1", 3, 2)],
    )
    labels = labels_for([packet_label(B01, facts=facts)])
    # The packet says what the label says, and nothing on page 6.
    text = packet_text(
        B01,
        {
            (1, 4): "One Thousand Dollars and No Cents",
            (1, 5): FIGURES_LINE,
            (2, 3): ROW_1,
            (2, 4): ROW_2,
            (3, 2): "[X] Addendum No. 1",
            (3, 3): "[X] Addendum No. 2",
        },
    )

    sheet = worksheet([PacketRun(B01, extraction=extraction)])
    report = grade("C-test", "test", [sheet], [], labels, packets(text))
    metrics = report.metrics

    # Scalars, 10 of 12: total_words is UNVERIFIED (never a match) and bond_amount cites a page the packet lacks.
    # Line items, 2 of 9: item 1's quantity and price match; its extension cites page 3, where ROW_1 is not, so the
    # graders mark it UNVERIFIED; item 2 is missing; item 9 is invented.
    # Addenda, 2 of 2: paired by value despite the reversed order and the doubled space.
    assert counts(metrics["field_exact"]) == (14, 23)
    assert {group: counts(metrics[f"field_exact_{group}"]) for group in ("totals", "bond", "line_items")} == {
        "totals": (1, 2),
        "bond": (2, 3),
        "line_items": (2, 9),
    }
    assert counts(metrics["field_exact_addenda"]) == (2, 2)
    assert counts(metrics["field_exact_license"]) == (2, 2)
    assert counts(metrics["field_exact_sbe"]) == (2, 2)
    assert counts(metrics["field_exact_affidavit"]) == (2, 2)
    assert counts(metrics["field_exact_validity"]) == (1, 1)
    assert counts(metrics["field_exact_subcontractors"]) == (0, 0)
    # Claimed fields the label has, verified or not: both totals, item 1's three fields and both addenda. Item 1's
    # extension cites page 3, not 2.
    assert counts(metrics["citation_page_match"]) == (6, 7)
    # Eleven claims; the graders verify five against the packet (total_figures, item 1's quantity and price, both
    # addenda). total_words was already UNVERIFIED; bond_amount, item 1's extension and item 9 fail the check.
    assert counts(metrics["citation_verified"]) == (5, 11)


def test_as_written_fidelity_wants_the_wrong_value_as_written_not_the_corrected_one() -> None:
    transposed_line = "TOTAL BID IN FIGURES: $1,389,976.00"
    row = "4 | Asphalt concrete overlay | TON | 5,950 | 118.31 | 721,944.50"
    facts = empty_facts(
        total_figures=gold("$1,389,976.00", page=1, line=5, quote=transposed_line),
        line_items=[
            GoldLineItem(
                item_no="4",
                quantity=gold("5,950", 3, 14, row),
                unit_price=gold("118.31", 3, 14, row),
                extension=gold("721,944.50", 3, 14, row),
            )
        ],
    )
    injected = [
        defect("figures_transposed", "R11", page=1, literal_text=transposed_line),
        defect("extension_error", "R11", page=3, literal_text=row),
        defect("ocr_noise", "R11", page=3, literal_text=row),
    ]
    faithful = empty_extraction(
        B01,
        total_figures=found("$1,389,976.00", 1, 5, transposed_line),
        line_items=[
            LineItem(
                item_no="4",
                quantity=found("5,950", 3, 14, row),
                unit_price=found("118.31", 3, 14, row),
                extension=found("721,944.50", 3, 14, row),
            )
        ],
    )
    # The model "fixed" both errors: the figures no longer transposed and the extension recomputed.
    corrected = faithful.model_copy(
        update={
            "total_figures": found("$1,398,976.00", 1, 5, transposed_line),
            "line_items": [faithful.line_items[0].model_copy(update={"extension": found("703,944.50", 3, 14, row)})],
        }
    )
    labels = labels_for([packet_label(B01, facts=facts, injected=injected)])
    text = packets(packet_text(B01, {(1, 5): transposed_line, (3, 14): row}))

    def fidelity(extraction: Extraction) -> tuple[int, int]:
        sheet = worksheet([PacketRun(B01, extraction=extraction)])
        return counts(grade("C-test", "test", [sheet], [], labels, text).metrics["as_written_fidelity"])

    # Two seeded fields: the total in figures and item 4's extension. ocr_noise is not an as-written class.
    assert fidelity(faithful) == (2, 2)
    assert fidelity(corrected) == (0, 2)


def test_an_as_written_defect_that_matches_no_gold_field_is_a_label_error() -> None:
    injected = [defect("figures_transposed", "R11", page=1, literal_text="TOTAL BID IN FIGURES: $9.99")]
    labels = labels_for([packet_label(B01, injected=injected)])

    with pytest.raises(ValueError, match="figures_transposed"):
        grade("C-test", "test", [worksheet([PacketRun(B01)])], [], labels, NO_TEXT)


def test_qualifications_match_one_to_one_on_category_and_overlapping_lines_and_hard_negatives_are_counted() -> None:
    facts = empty_facts(
        qualifications=[
            GoldQualification(
                category="condition", citation=GoldCitation(page=2, line_start=5, line_end=5, quote="Subject to")
            ),
            GoldQualification(
                category="exclusion", citation=GoldCitation(page=3, line_start=1, line_end=1, quote="Excludes")
            ),
        ],
        hard_negatives=[HardNegative(page=4, line=7, text="Prices are firm per the bid documents.")],
    )
    text = packet_text(
        B01,
        {
            (2, 5): "Subject to the attached conditions.",
            (2, 9): "Assumes normal working hours.",
            (3, 1): "Excludes traffic control.",
            (4, 7): "Prices are firm per the bid documents.",
            (4, 8): "Payment terms follow the contract.",
        },
    )
    predicted = [
        # Right category and page, but lines that miss the gold item's: not a match.
        Qualification(category="condition", citation=Citation(page=2, line_start=9, line_end=9, quote="Assumes")),
        Qualification(category="exclusion", citation=Citation(page=3, line_start=1, line_end=1, quote="Excludes")),
        Qualification(category="exclusion", citation=Citation(page=5, line_start=1, line_end=1, quote="Excludes")),
        Qualification(category="escalation", citation=Citation(page=4, line_start=6, line_end=8, quote="Prices")),
        Qualification(category="condition", citation=Citation(page=4, line_start=8, line_end=9, quote="firm")),
    ]
    extraction = empty_extraction(B01, qualifications=predicted)
    labels = labels_for([packet_label(B01, facts=facts)])

    sheet = worksheet([PacketRun(B01, extraction=extraction)])
    report = grade("C-test", "test", [sheet], [], labels, packets(text))

    # Only the page-3 exclusion matches. Matching on page alone would also have paired the page-2 condition.
    assert counts(report.metrics["qualification_precision"]) == (1, 5)
    assert counts(report.metrics["qualification_recall"]) == (1, 2)
    # The escalation spans lines 6-8 of page 4 and so covers the hard negative on line 7; lines 8-9 do not.
    assert report.counts["hard_negative_false_positives"] == 1
    # Every text field is NOT_FOUND. Page 5 does not exist and page 4 has no line 9, so two of five fail the check.
    assert counts(report.metrics["citation_verified"]) == (3, 5)


def test_a_qualification_with_a_fabricated_quote_never_matches_and_each_copy_is_rejected() -> None:
    gold_item = GoldQualification(
        category="exclusion", citation=GoldCitation(page=3, line_start=4, line_end=4, quote="Excludes")
    )
    text = packet_text(B01, {(3, 4): "Excludes traffic control."})
    invented = Qualification(
        category="exclusion", citation=Citation(page=3, line_start=4, line_end=4, quote="Excludes all permits.")
    )
    extraction = empty_extraction(B01, qualifications=[invented, invented])
    labels = labels_for([packet_label(B01, facts=empty_facts(qualifications=[gold_item]))])

    sheet = worksheet([PacketRun(B01, extraction=extraction)])
    report = grade("C-test", "test", [sheet], [], labels, packets(text))

    # Right category and lines, but the quote is not on line 4, so neither copy verifies or matches.
    assert counts(report.metrics["citation_verified"]) == (0, 2)
    assert counts(report.metrics["qualification_precision"]) == (0, 2)
    assert counts(report.metrics["qualification_recall"]) == (0, 1)


def test_subcontractors_pair_by_name_before_position() -> None:
    def gold_entry(name: str, work: str, amount: str, line: int) -> GoldSubcontractor:
        return GoldSubcontractor(name=gold(name, 7, line), work=gold(work, 7, line), amount=gold(amount, 7, line))

    def listed(name: str, work: str, amount: str, line: int) -> SubcontractorEntry:
        return SubcontractorEntry(name=found(name, 7, line), work=found(work, 7, line), amount=found(amount, 7, line))

    facts = empty_facts(
        subcontractors=[
            gold_entry("Harbor Line Electric", "Electrical", "$12,000.00", 3),
            gold_entry("Redwick Paving", "Paving", "$30,500.00", 4),
        ]
    )
    # Listed in the other order, and the paving amount mistyped.
    extraction = empty_extraction(
        B01,
        subcontractors=[
            listed("Redwick Paving", "Paving", "$30,050.00", 4),
            listed("Harbor Line Electric", "Electrical", "$12,000.00", 3),
        ],
    )
    labels = labels_for([packet_label(B01, facts=facts)])
    text = packet_text(
        B01, {(7, 3): "Harbor Line Electric | Electrical | $12,000.00", (7, 4): "Redwick Paving | Paving | $30,500.00"}
    )

    report = grade("C-test", "test", [worksheet([PacketRun(B01, extraction=extraction)])], [], labels, packets(text))

    # Six fields; only the paving amount differs. Positional pairing would have scored 0 of 6.
    assert counts(report.metrics["field_exact_subcontractors"]) == (5, 6)
