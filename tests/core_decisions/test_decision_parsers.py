from datetime import date
from decimal import Decimal

import pytest

from bidesk.contracts.packet import Addendum
from bidesk.core.parsers import (
    BondAmount,
    ParseError,
    format_cents,
    format_percent,
    is_signed_line,
    is_unnamed_subcontractor,
    levenshtein,
    normalize_name,
    parse_addenda_ref,
    parse_bond,
    parse_days,
    parse_license_number,
    parse_money_cents,
    parse_percent,
    parse_words_cents,
    token_bounded_prefixes,
)

ADDENDA = [
    Addendum(number=1, issued=date(2026, 1, 20), price_affecting=False, summary="Clarifies traffic control"),
    Addendum(number=2, issued=date(2026, 2, 3), price_affecting=True, summary="Adds item 14", adds_items=["14"]),
    Addendum(number=3, issued=date(2026, 2, 10), price_affecting=True, summary="Revises quantities"),
]


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("$1,234,567.89", 123456789),
        ("1,234,567.89", 123456789),
        ("$1234567.89", 123456789),
        ("$0.05", 5),
        ("12.00", 1200),
        (" $45,000.00 ", 4500000),
        ("$1,2S4.OO", 125400),
        ("$l,234.56", 123456),
        ("$4S.l0", 4510),
    ],
)
def test_money_forms(text: str, cents: int) -> None:
    assert parse_money_cents(text) == cents


@pytest.mark.parametrize(
    "text",
    ["$1,234", "1,234.5", "12,34.00", "$1,234.567", "one dollar", "", "$", "1O%", "$1,234.56 per unit", "-$5.00"],
)
def test_money_rejects_other_forms(text: str) -> None:
    with pytest.raises(ParseError):
        parse_money_cents(text)


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("One Million Two Hundred Thirty-Four Thousand Five Hundred Sixty-Seven Dollars and No Cents", 123456700),
        ("one million two hundred thirty-four thousand five hundred sixty-seven dollars and 89/100", 123456789),
        ("TWENTY-FIVE THOUSAND DOLLARS AND FIFTY CENTS", 2500050),
        ("Four Hundred Eighty-Two Million Dollars and No Cents", 48200000000),
        (
            "Nine Hundred Ninety-Nine Million Nine Hundred Ninety-Nine Thousand Nine Hundred Ninety-Nine Dollars and "
            "Ninety-Nine Cents",
            99999999999,
        ),
        ("Twelve Hundred Dollars and 05/100", 120005),
        ("One Hundred and Five Dollars and No Cents", 10500),
        ("One Dollar and One Cent", 101),
        ("Ten Thousand Dollars and No Cents.", 1000000),
        ("Seven Dollars and 00/100", 700),
    ],
)
def test_words_forms(text: str, cents: int) -> None:
    assert parse_words_cents(text) == cents


@pytest.mark.parametrize(
    "text",
    [
        "Ten Thousand Dollars",
        "Ten Thousand and No Cents",
        "Ten Thousnd Dollars and No Cents",
        "Five Twenty Dollars and No Cents",
        "One Thousand Two Million Dollars and No Cents",
        "Dollars and No Cents",
        "Ten Dollars and One Hundred Cents",
        "Ten Dollars and 100/100",
        "Ten Dollars and some change",
        "$10.00",
    ],
)
def test_words_rejects_malformed(text: str) -> None:
    with pytest.raises(ParseError):
        parse_words_cents(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ten percent (10%) of the total amount bid", BondAmount(percent=Decimal(10), cents=None)),
        ("10% of the total amount bid", BondAmount(percent=Decimal(10), cents=None)),
        ("five percent (5%) of the bid", BondAmount(percent=Decimal(5), cents=None)),
        ("Five percent of the bid", BondAmount(percent=Decimal(5), cents=None)),
        ("$125,000.00", BondAmount(percent=None, cents=12500000)),
        ("$l25,000.00", BondAmount(percent=None, cents=12500000)),
    ],
)
def test_bond_forms(text: str, expected: BondAmount) -> None:
    assert parse_bond(text) == expected


@pytest.mark.parametrize("text", ["percent of the bid", "a bond", "$125,000", "Bid bond attached"])
def test_bond_rejects_malformed(text: str) -> None:
    with pytest.raises(ParseError):
        parse_bond(text)


@pytest.mark.parametrize(
    ("text", "value"), [("9.8%", Decimal("9.8")), ("12.0 %", Decimal("12.0")), ("12 percent", Decimal(12))]
)
def test_percent_forms(text: str, value: Decimal) -> None:
    assert parse_percent(text) == value


@pytest.mark.parametrize("text", ["9.8", "nine percent", "9.8% of contract", "S%"])
def test_percent_rejects_malformed(text: str) -> None:
    with pytest.raises(ParseError):
        parse_percent(text)


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("ninety (90) calendar days", 90),
        ("90 days", 90),
        ("thirty (30) days", 30),
        ("60 calendar days", 60),
        ("ninety calendar days", 90),
        ("one hundred twenty days", 120),
        ("sixty (90) days", 90),
    ],
)
def test_days_forms(text: str, days: int) -> None:
    assert parse_days(text) == days


@pytest.mark.parametrize("text", ["calendar days", "", "until award"])
def test_days_rejects_malformed(text: str) -> None:
    with pytest.raises(ParseError):
        parse_days(text)


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("Addendum No. 2", {2}),
        ("Addendum No. 2 dated 2026-02-03", {2}),
        ("Addenda Nos. 1, 2 and 3", {1, 2, 3}),
        ("Addenda 1 and 2", {1, 2}),
        ("Addenda One through Three", {1, 2, 3}),
        ("addenda one through three", {1, 2, 3}),
        ("Addenda 1 through 3", {1, 2, 3}),
        ("Addendum dated February 3, 2026", {2}),
        ("Addendum dated 2026-02-10", {3}),
        ("Addendum dated Feb. 3, 2026", {2}),
        ("[X] Addendum No. 1", {1}),
        ("[x] Addendum No. 3", {3}),
        ("[ ] Addendum No. 3", set()),
        ("[] Addendum No. 1", set()),
        ("[  ] Addendum No. 2", set()),
        ("[ X ] Addendum No. 2", {2}),
        ("Receipt acknowledged: Addendum No. 1", {1}),
        ("Addendum #2", {2}),
        ("Addenda 1 & 3", {1, 3}),
    ],
)
def test_addenda_reference_forms(text: str, numbers: set[int]) -> None:
    assert parse_addenda_ref(text, ADDENDA, [text]) == numbers


@pytest.mark.parametrize(
    ("text", "printed", "numbers"),
    [
        ("Addendum No. 2", "[ ] Addendum No. 2", set()),
        ("Addendum No. 2", "[  ]   Addendum No. 2", set()),
        ("Addendum No. 2", "[X] Addendum No. 1   [ ] Addendum No. 2", set()),
        ("Addendum No. 1", "[X] Addendum No. 1   [ ] Addendum No. 2", {1}),
        ("Addendum No. 2", "[X] Addendum No. 2", {2}),
        ("[X] Addendum No. 2", "[X] Addendum No. 2", {2}),
        ("Addenda 1 and 2", "Receipt acknowledged: Addenda 1 and 2", {1, 2}),
        ("Addendum No. 1", "[ ] Receipt of Addendum No. 1", set()),
        ("Addendum No. 1", "[ ] Addendum No. 12   [X] Addendum No. 1", {1}),
        ("Addendum No. 1", "[X] Addendum No. 12   [ ] Addendum No. 1", set()),
    ],
)
def test_the_box_printed_before_the_value_on_its_packet_line_governs(
    text: str, printed: str, numbers: set[int]
) -> None:
    assert parse_addenda_ref(text, ADDENDA, ["Bidder acknowledges receipt of:", printed]) == numbers


@pytest.mark.parametrize(
    "printed",
    [
        ["[ ] Addendum No. 12"],
        ["[X] Addendum No. 1", "[ ] Addendum No. 1"],
        ["[X] Addendum No. 1   [ ] Addendum No. 1"],
        [],
    ],
)
def test_a_value_held_by_no_cited_line_or_by_several_places_does_not_parse(printed: list[str]) -> None:
    with pytest.raises(ParseError):
        parse_addenda_ref("Addendum No. 1", ADDENDA, printed)


@pytest.mark.parametrize(
    "text",
    [
        "Acknowledged",
        "Addendum",
        "Addendum dated March 9, 2026",
        "Addendum dated 2026-02-30",
        "Addenda 3 through 1",
        "Addenda 1 through",
        "[?] Addendum No. 1",
        "[XX] Addendum No. 1",
    ],
)
def test_addenda_reference_rejects_unresolvable(text: str) -> None:
    with pytest.raises(ParseError):
        parse_addenda_ref(text, ADDENDA, [text])


def test_an_unrecognized_box_before_the_value_on_its_line_does_not_parse() -> None:
    with pytest.raises(ParseError):
        parse_addenda_ref("Addendum No. 1", ADDENDA, ["[?] Addendum No. 1"])


@pytest.mark.parametrize(
    ("value", "text", "prefixes"),
    [
        ("Addendum No. 1", "[ ] Addendum No. 12 [X] Addendum No. 1", ["[ ] Addendum No. 12 [X] "]),
        ("Addendum No. 1", "Addendum No. 1.", [""]),
        ("1", "1  Mobilization  LS  1  $1,234.00  $1.50", ["", "1 Mobilization LS "]),
        ("____", "Signature: ________", []),
        ("$1,234.00", "Total:$1,234.00", ["Total:"]),
        ("Bea  Slater", "Printed name: Bea   Slater", ["Printed name: "]),
        ("  ", "anything", []),
    ],
)
def test_values_are_found_on_token_boundaries(value: str, text: str, prefixes: list[str]) -> None:
    assert token_bounded_prefixes(value, text) == prefixes


def test_license_number_is_digits_only() -> None:
    assert parse_license_number(" 1048213 ") == "1048213"
    for text in ["No. 1048213", "1O48213", "", "１２３"]:
        with pytest.raises(ParseError):
            parse_license_number(text)


@pytest.mark.parametrize(
    ("text", "signed"),
    [
        ("Signature: /s/ Dana Whitfield", True),
        ("Signature: ____________", False),
        ("Notary Public: /s/ R. Okafor, Commission No. 2291044", True),
        ("Notary Public: ____________", False),
        ("Notary Public:   ____", False),
    ],
)
def test_signature_lines(text: str, signed: bool) -> None:
    assert is_signed_line(text) is signed


@pytest.mark.parametrize(
    "text",
    [
        "/s/ Dana Whitfield",
        ": /s/ Dana Whitfield",
        "Signature: ____________ Printed name: Bea Slater",
        "Signature: ____________ Bea Slater",
        "Notary Public: ____ M. Chen",
        "Notary Public: ____________ My commission expires: ____________",
        "Signature: Dana: Whitfield",
        "Signature: ----------",
        "Signature:",
        "Notary Public:   ",
    ],
)
def test_signature_line_outside_the_grammar_does_not_parse(text: str) -> None:
    with pytest.raises(ParseError):
        is_signed_line(text)


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("Granite Ledger Surety Co.", "granite ledger surety co"),
        ("  Smith & Sons,  Inc. ", "smith and sons inc"),
        ('O’Neil "Paving" L.L.C.', "oneil paving llc"),
        ("Ridgeback Civil Constructors LLC", "ridgeback civil constructors llc"),
    ],
)
def test_name_normalization(text: str, normalized: str) -> None:
    assert normalize_name(text) == normalized


def test_levenshtein() -> None:
    assert levenshtein("", "") == 0
    assert levenshtein("abc", "") == 3
    assert levenshtein("kitten", "sitting") == 3
    assert (
        levenshtein(normalize_name("Granite Ledger Surety Co."), normalize_name("Granite Ledger Surety Company")) == 5
    )


@pytest.mark.parametrize(
    ("text", "unnamed"),
    [("TBD", True), ("t.b.d.", True), ("To Be Determined", True), ("", True), ("  ", True), ("Delta Electric", False)],
)
def test_unnamed_subcontractor(text: str, unnamed: bool) -> None:
    assert is_unnamed_subcontractor(text) is unnamed


def test_formatting() -> None:
    assert format_cents(123456789) == "$1,234,567.89"
    assert format_cents(5) == "$0.05"
    assert format_cents(Decimal("2500000.5")) == "$25,000.01"
    assert format_percent(Decimal("10")) == "10"
    assert format_percent(Decimal("9.80")) == "9.8"
