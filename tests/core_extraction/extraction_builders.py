"""Small fictional packet, solicitation and provider results shared by the extraction tests."""

from datetime import UTC, date, datetime
from decimal import Decimal

from pydantic import JsonValue

from bidesk.contracts.extraction import Citation, ExtractionBody, PageMapEntry, Qualification, TextField
from bidesk.contracts.packet import Addendum, Line, Packet, Page, ScheduleItem, Solicitation, packet_digest
from bidesk.contracts.provider import ProviderResult, RunConfig
from bidesk.contracts.results import Usage

PAGE_ONE = [
    "CITY OF QUILLFIELD - BID FORM",
    "Total Bid (words): One Million Two Hundred Thirty-Four Thousand Dollars",
    "Total Bid (figures): $1,234,000.00",
    "Bid valid for ninety (90)",
    "   calendar days   from bid opening.",
    "License No. QL-55821   Class: A",
]
PAGE_THREE = [
    "BID BOND",
    "Surety: Harbor Mutual Surety Co.",
    "Amount: Ten percent (10%) of the total amount bid",
    "Price assumes City-furnished traffic control.",
]

NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


def _page(number: int, texts: list[str]) -> Page:
    return Page(
        page=number,
        status="OK",
        lines=[Line(page=number, line=index, text=text) for index, text in enumerate(texts, 1)],
    )


def make_packet(packet_id: str = "PKT-TEST-01") -> Packet:
    """Each packet id gets its own first-page footer, so different packets never share a digest or recording key."""
    pages = [
        _page(1, [*PAGE_ONE, f"Packet reference {packet_id}"]),
        Page(page=2, status="UNREADABLE", lines=[Line(page=2, line=1, text="[PAGE UNREADABLE]")]),
        _page(3, PAGE_THREE),
    ]
    return Packet(
        packet_id=packet_id,
        solicitation_id="SOL-TEST",
        bidder_id="B-TEST",
        bidder_name="Fictional Builders",
        sha256=packet_digest(pages),
        pages=pages,
    )


def make_solicitation() -> Solicitation:
    return Solicitation(
        solicitation_id="SOL-TEST",
        title="Fire Station 4 HVAC Replacement",
        bid_opening=datetime(2026, 3, 2, 14, 0, tzinfo=UTC),
        addenda=[
            Addendum(number=1, issued=date(2026, 2, 3), price_affecting=False, summary="Clarifies access hours"),
            Addendum(
                number=2, issued=date(2026, 2, 10), price_affecting=True, summary="Adds item 2A", adds_items=["2A"]
            ),
        ],
        schedule=[
            ScheduleItem(item_no="1", description="Mobilization", unit="LS", quantity=Decimal(1)),
            ScheduleItem(item_no="2A", description="Duct liner", unit="EA", quantity=Decimal(4), added_by_addendum=2),
        ],
        sbe_goal_pct=Decimal("10"),
        license_class="A",
        validity_days_required=90,
    )


def found(value: str, page: int, line_start: int, line_end: int, quote: str) -> TextField:
    citation = Citation(page=page, line_start=line_start, line_end=line_end, quote=quote)
    return TextField(value_as_written=value, status="FOUND", citation=citation)


def make_body(overrides: dict[str, object] | None = None) -> ExtractionBody:
    fields: dict[str, object] = {
        "page_map": [PageMapEntry(page=1, page_type="bid_form"), PageMapEntry(page=3, page_type="bid_bond")],
        "total_words": found("One Million Two Hundred Thirty-Four Thousand Dollars", 1, 2, 2, PAGE_ONE[1]),
        "total_figures": found("$1,234,000.00", 1, 3, 3, "Total Bid (figures): $1,234,000.00"),
        "line_items": [],
        "bond_amount": found(
            "Ten percent (10%) of the total amount bid", 3, 3, 3, "Amount: Ten percent (10%) of the total amount bid"
        ),
        "surety_name": found("Harbor Mutual Surety Co.", 3, 2, 2, "Surety: Harbor Mutual Surety Co."),
        "bond_principal": NOT_FOUND,
        "addenda_refs": [],
        "license_number": found("QL-55821", 1, 6, 6, "License No. QL-55821   Class: A"),
        "license_class": found("A", 1, 6, 6, "License No. QL-55821 Class: A"),
        "sbe_pct": NOT_FOUND,
        "gfe_docs_present": NOT_FOUND,
        "affidavit_signed": NOT_FOUND,
        "notary_present": NOT_FOUND,
        "subcontractors": [],
        "validity_days": found(
            "ninety (90) calendar days", 1, 4, 5, "Bid valid for ninety (90) calendar days from bid opening."
        ),
        "corrections_marked": [],
        "qualifications": [
            Qualification(
                category="condition",
                citation=Citation(
                    page=3, line_start=4, line_end=4, quote="Price assumes City-furnished traffic control."
                ),
            )
        ],
    }
    fields.update(overrides or {})
    return ExtractionBody.model_validate(fields)


def body_json(body: ExtractionBody | None = None) -> dict[str, JsonValue]:
    return (body or make_body()).model_dump(mode="json")


def make_result(
    structured: dict[str, JsonValue] | None = None,
    *,
    raw: dict[str, JsonValue] | None = None,
    error: str | None = None,
    model_id: str = "fixture-model-haiku",
) -> ProviderResult:
    return ProviderResult(
        structured=structured,
        raw=raw or {},
        resolved_model_ids=[model_id],
        usage=Usage(input_tokens=100, output_tokens=50, cache_creation_input_tokens=0, cache_read_input_tokens=0),
        cost_usd=0.001,
        cost_basis="list",
        duration_api_ms=900,
        wall_ms=1000,
        cli_version="2.1.349 (Claude Code)",
        error=error,
    )


def make_config(config_id: str = "C2", prompt_version: str = "v2", **updates: object) -> RunConfig:
    return RunConfig.model_validate(
        {
            "config_id": config_id,
            "provider": "fake",
            "model_alias": "haiku",
            "prompt_version": prompt_version,
            **updates,
        }
    )
