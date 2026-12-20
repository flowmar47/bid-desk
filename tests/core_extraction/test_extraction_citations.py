import pytest

from bidesk.contracts.extraction import Citation, Extraction, Qualification, TextField
from bidesk.contracts.packet import Line, Page
from bidesk.core.citations import (
    citation_is_valid,
    field_is_verified,
    has_unverified_evidence,
    unverified_qualifications,
    verify_citations,
)
from tests.core_extraction.extraction_builders import NOT_FOUND, found, make_body, make_packet

PACKET = make_packet()


def extraction(overrides: dict[str, object] | None = None) -> Extraction:
    return Extraction.model_validate({**make_body(overrides).model_dump(), "packet_id": PACKET.packet_id})


def test_whitespace_runs_are_collapsed_before_matching() -> None:
    assert field_is_verified(found("A", 1, 6, 6, "License   No. QL-55821 Class:   A"), PACKET)


def test_multi_line_range_matches_lines_joined_with_single_spaces() -> None:
    field = found("ninety (90) calendar days", 1, 4, 5, "valid for ninety (90) calendar days from")
    assert field_is_verified(field, PACKET)


def test_quote_spanning_lines_outside_the_range_fails() -> None:
    assert not field_is_verified(found("ninety (90) calendar days", 1, 4, 4, "ninety (90) calendar days"), PACKET)


def test_out_of_range_and_inverted_lines_fail() -> None:
    assert not citation_is_valid(Citation(page=1, line_start=7, line_end=8, quote="Packet reference"), PACKET)
    assert not citation_is_valid(Citation(page=1, line_start=0, line_end=1, quote="BID FORM"), PACKET)
    assert not citation_is_valid(Citation(page=1, line_start=3, line_end=2, quote="Total"), PACKET)
    assert not citation_is_valid(Citation(page=9, line_start=1, line_end=1, quote="BID"), PACKET)


def test_unreadable_page_cannot_be_cited_even_with_the_marker_text() -> None:
    assert not citation_is_valid(Citation(page=2, line_start=1, line_end=1, quote="[PAGE UNREADABLE]"), PACKET)


def test_value_must_appear_inside_the_quote() -> None:
    assert not field_is_verified(found("$1,243,000.00", 1, 3, 3, "Total Bid (figures): $1,234,000.00"), PACKET)


def test_empty_quote_or_value_fails_closed() -> None:
    assert not citation_is_valid(Citation(page=1, line_start=3, line_end=3, quote="   "), PACKET)
    assert not field_is_verified(found("  ", 1, 3, 3, "Total Bid"), PACKET)
    assert not field_is_verified(TextField(value_as_written="A", status="FOUND", citation=None), PACKET)


def test_failed_found_fields_become_unverified_and_quotes_are_never_repaired() -> None:
    bad_quote = "Total Bid (figures): $1,234,000"
    checked = verify_citations(extraction({"total_figures": found("$1,234,000", 1, 2, 2, bad_quote)}), PACKET)
    assert checked.total_figures.status == "UNVERIFIED"
    assert checked.total_figures.citation is not None
    assert checked.total_figures.citation.quote == bad_quote
    assert checked.total_figures.value_as_written == "$1,234,000"
    assert checked.total_words.status == "FOUND"
    assert checked.bond_principal == NOT_FOUND


def test_nested_fields_are_verified() -> None:
    wrong = found("Electrical", 3, 1, 1, "Electrical work")
    checked = verify_citations(
        extraction({"subcontractors": [{"name": wrong, "work": wrong, "amount": NOT_FOUND}], "addenda_refs": [wrong]}),
        PACKET,
    )
    assert checked.subcontractors[0].name.status == "UNVERIFIED"
    assert checked.subcontractors[0].amount.status == "NOT_FOUND"
    assert checked.addenda_refs[0].status == "UNVERIFIED"


def test_disabled_verifier_is_the_ablation_and_changes_nothing() -> None:
    original = extraction({"total_figures": found("$9", 1, 3, 3, "not in the packet")})
    assert verify_citations(original, PACKET, enabled=False) == original


def test_unverified_qualification_keeps_its_category_and_is_reported() -> None:
    forged = Qualification(
        category="escalation", citation=Citation(page=3, line_start=4, line_end=4, quote="Steel escalation applies.")
    )
    checked = verify_citations(extraction({"qualifications": [forged]}), PACKET)
    assert checked.qualifications == [forged]
    assert unverified_qualifications(checked, PACKET) == [forged]
    assert has_unverified_evidence(checked, PACKET)


def test_clean_extraction_has_no_unverified_evidence() -> None:
    assert not has_unverified_evidence(verify_citations(extraction(), PACKET), PACKET)


AFFIDAVIT_PAGE = Page(
    page=4,
    status="OK",
    lines=[
        Line(page=4, line=number, text=text)
        for number, text in enumerate(
            [
                "Signature: /s/ Dana Whitfield",
                "Printed name: Dana Whitfield",
                "Notary Public: ____________",
                "Signature: ____________ Printed name: Bea Slater",
            ],
            1,
        )
    ],
)
AFFIDAVIT_PACKET = PACKET.model_copy(update={"pages": [*PACKET.pages, AFFIDAVIT_PAGE]})


@pytest.mark.parametrize(
    ("value", "line_start", "line_end", "verified"),
    [
        ("Signature: /s/ Dana Whitfield", 1, 1, True),
        ("Signature: /s/ Dana Whitfield", 1, 2, False),
        ("Notary Public: ____________", 3, 3, True),
        ("Notary Public:", 3, 3, False),
        ("/s/ Dana Whitfield", 1, 1, False),
        ("Signature: ____________ Printed name: Bea Slater", 4, 4, False),
    ],
)
def test_signature_fields_verify_only_on_one_line_inside_the_grammar(
    value: str, line_start: int, line_end: int, verified: bool
) -> None:
    lines = AFFIDAVIT_PAGE.lines[line_start - 1 : line_end]
    field = found(value, 4, line_start, line_end, " ".join(line.text for line in lines))
    checked = verify_citations(extraction({"affidavit_signed": field, "notary_present": field}), AFFIDAVIT_PACKET)
    expected = "FOUND" if verified else "UNVERIFIED"
    assert (checked.affidavit_signed.status, checked.notary_present.status) == (expected, expected)
    assert has_unverified_evidence(checked, AFFIDAVIT_PACKET) is not verified
    assert field_is_verified(field, AFFIDAVIT_PACKET), "only condition 5 separates these cases"


def test_the_single_line_condition_binds_only_the_signature_fields() -> None:
    spanning = found("/s/ Dana Whitfield", 4, 1, 2, "Signature: /s/ Dana Whitfield Printed name: Dana Whitfield")
    checked = verify_citations(extraction({"bond_principal": spanning, "affidavit_signed": spanning}), AFFIDAVIT_PACKET)
    assert (checked.bond_principal.status, checked.affidavit_signed.status) == ("FOUND", "UNVERIFIED")
    assert (
        verify_citations(
            extraction({"affidavit_signed": spanning}), AFFIDAVIT_PACKET, enabled=False
        ).affidavit_signed.status
        == "FOUND"
    )
