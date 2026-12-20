"""Lenient parser for prompt v1's free-form JSON (raw["result"]), coerced into the ExtractionBody contract.

Coercion rules, applied without judgement and never raising on a malformed member:
- The first JSON object found in the text is used; surrounding prose and code fences are ignored.
- A missing, null or empty field becomes NOT_FOUND. Unknown keys are ignored.
- A field written as {"value": ..., "page": N} becomes FOUND with a whole-page citation: lines 1 to the last line of
  page N. Its quote is the model's "quote" or "text" when given, otherwise the value itself, so verification then
  asks only whether the value appears on that page.
- A field with a value but no usable page becomes FOUND without a citation, which the verifier marks UNVERIFIED.
- A bare string or number is taken as a value with no page.
- Numbers are kept as Python prints them, so as-written formatting (two decimals, commas) can be lost. That is a
  measured weakness of v1, not something this parser repairs.
- Corrections and qualifications without a page or text, and qualifications with an unknown category, are dropped.
"""

import json
from typing import get_args

from pydantic import JsonValue

from bidesk.contracts.extraction import (
    Citation,
    ExtractionBody,
    LineItem,
    PageMapEntry,
    PageType,
    Qualification,
    QualificationCategory,
    SubcontractorEntry,
    TextField,
)
from bidesk.contracts.packet import Packet
from bidesk.core.providers.json_objects import JSON_OBJECT

PAGE_TYPES: tuple[PageType, ...] = get_args(PageType)
QUALIFICATION_CATEGORIES: tuple[QualificationCategory, ...] = get_args(QualificationCategory)
NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


class FreeFormParseError(ValueError):
    pass


def find_json_object(text: str) -> dict[str, JsonValue]:
    decoder = json.JSONDecoder()
    for start, character in enumerate(text):
        if character != "{":
            continue
        try:
            candidate, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict):
            return JSON_OBJECT.validate_python(candidate)
    raise FreeFormParseError("no JSON object found in the model's free-form output")


def _as_object(node: JsonValue) -> dict[str, JsonValue] | None:
    return node if isinstance(node, dict) else None


def _as_list(node: JsonValue) -> list[JsonValue]:
    return node if isinstance(node, list) else []


def _as_text(node: JsonValue) -> str | None:
    if isinstance(node, bool) or node is None:
        return None
    if isinstance(node, str | int | float):
        text = str(node)
        return text if text.strip() else None
    return None


def _as_page(node: JsonValue) -> int | None:
    if isinstance(node, bool):
        return None
    if isinstance(node, int):
        return node
    if isinstance(node, str) and node.strip().isdigit():
        return int(node)
    return None


def _whole_page(page_number: int, quote: str, packet: Packet) -> Citation:
    page = next((candidate for candidate in packet.pages if candidate.page == page_number), None)
    return Citation(page=page_number, line_start=1, line_end=max(1, len(page.lines) if page else 1), quote=quote)


def _text_field(node: JsonValue, packet: Packet) -> TextField:
    entry = _as_object(node)
    if entry is None:
        value = _as_text(node)
        return TextField(value_as_written=value, status="FOUND", citation=None) if value else NOT_FOUND
    value = _as_text(entry.get("value", entry.get("value_as_written")))
    if value is None:
        return NOT_FOUND
    page = _as_page(entry.get("page"))
    quote = _as_text(entry.get("quote", entry.get("text"))) or value
    citation = _whole_page(page, quote, packet) if page is not None else None
    return TextField(value_as_written=value, status="FOUND", citation=citation)


def _page_citation(node: JsonValue, packet: Packet) -> Citation | None:
    entry = _as_object(node)
    if entry is None:
        return None
    page = _as_page(entry.get("page"))
    text = _as_text(entry.get("text", entry.get("quote")))
    return _whole_page(page, text, packet) if page is not None and text is not None else None


def _page_map(node: JsonValue) -> list[PageMapEntry]:
    entries: list[PageMapEntry] = []
    for item in _as_list(node):
        entry = _as_object(item)
        page = _as_page(entry.get("page")) if entry else None
        if entry is None or page is None:
            continue
        page_type = next((known for known in PAGE_TYPES if known == entry.get("page_type")), "other")
        entries.append(PageMapEntry(page=page, page_type=page_type))
    return entries


def _qualifications(node: JsonValue, packet: Packet) -> list[Qualification]:
    qualifications: list[Qualification] = []
    for item in _as_list(node):
        entry = _as_object(item)
        citation = _page_citation(item, packet)
        category = next((known for known in QUALIFICATION_CATEGORIES if entry and known == entry.get("category")), None)
        if citation is not None and category is not None:
            qualifications.append(Qualification(category=category, citation=citation))
    return qualifications


def parse_free_form_extraction(text: str, packet: Packet) -> ExtractionBody:
    document = find_json_object(text)

    def field(name: str) -> TextField:
        return _text_field(document.get(name), packet)

    line_items: list[LineItem] = []
    for item in _as_list(document.get("line_items")):
        entry = _as_object(item)
        item_no = _as_text(entry.get("item_no")) if entry else None
        if entry is None or item_no is None:
            continue
        line_items.append(
            LineItem(
                item_no=item_no,
                quantity=_text_field(entry.get("quantity"), packet),
                unit_price=_text_field(entry.get("unit_price"), packet),
                extension=_text_field(entry.get("extension"), packet),
            )
        )
    subcontractors = [
        SubcontractorEntry(
            name=_text_field(entry.get("name"), packet),
            work=_text_field(entry.get("work"), packet),
            amount=_text_field(entry.get("amount"), packet),
        )
        for entry in (_as_object(item) for item in _as_list(document.get("subcontractors")))
        if entry is not None
    ]
    corrections = [
        citation
        for citation in (_page_citation(item, packet) for item in _as_list(document.get("corrections_marked")))
        if citation is not None
    ]
    return ExtractionBody(
        page_map=_page_map(document.get("page_map")),
        total_words=field("total_words"),
        total_figures=field("total_figures"),
        line_items=line_items,
        bond_amount=field("bond_amount"),
        surety_name=field("surety_name"),
        bond_principal=field("bond_principal"),
        addenda_refs=[
            reference
            for reference in (_text_field(item, packet) for item in _as_list(document.get("addenda_refs")))
            if reference.status != "NOT_FOUND"
        ],
        license_number=field("license_number"),
        license_class=field("license_class"),
        sbe_pct=field("sbe_pct"),
        gfe_docs_present=field("gfe_docs_present"),
        affidavit_signed=field("affidavit_signed"),
        notary_present=field("notary_present"),
        subcontractors=subcontractors,
        validity_days=field("validity_days"),
        corrections_marked=corrections,
        qualifications=_qualifications(document.get("qualifications"), packet),
    )
