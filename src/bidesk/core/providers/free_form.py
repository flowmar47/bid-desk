"""Lenient parser for prompt v1's free-form JSON (raw["result"]), coerced into the ExtractionBody contract.

Coercion rules, applied without judgement:
- The outermost JSON object is used: the one that opens at the first "{". Surrounding prose and code fences are
  ignored. An outermost object that does not decode (cut off or malformed) is a parse error; a nested object is never
  decoded in its place.
- Every ExtractionBody key must be present, as the v1 prompt asks. Only an explicit null says the packet lacks an
  item, so a missing key is a parse error. A null or empty field becomes NOT_FOUND. Unknown keys are ignored.
- A field written as {"value": ..., "page": N} becomes FOUND with a whole-page citation: lines 1 to the last line of
  page N. Its quote is the model's "quote" or "text" when given, otherwise the value itself, so verification then
  asks only whether the value appears on that page.
- A field with a value but no usable page becomes FOUND without a citation, which the verifier marks UNVERIFIED.
- A bare string or number is taken as a value with no page.
- Numbers are kept as Python prints them, so as-written formatting (two decimals, commas) can be lost. That is a
  measured weakness of v1, not something this parser repairs.
- A list field holding anything but a list or null is a parse error, and so is a line item, subcontractor or
  qualification that cannot be read: a line item that is not an object or whose item_no is neither bare text nor the
  value of a {"value", "page"} object, a subcontractor entry that is not an object, or a qualification without a
  known category, a page and its text. A dropped entry would read as absent and could pass its rule.
- Corrections without a page or text are dropped; no rule reads corrections.

A parse error sends the output to the one schema repair, and from there to FAILED_MODEL.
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
REQUIRED_KEYS: tuple[str, ...] = tuple(ExtractionBody.model_fields)
NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


class FreeFormParseError(ValueError):
    pass


def find_json_object(text: str) -> dict[str, JsonValue]:
    """The outermost JSON object in the text."""
    start = text.find("{")
    if start < 0:
        raise FreeFormParseError("no JSON object found in the model's free-form output")
    try:
        candidate, _ = json.JSONDecoder().raw_decode(text, start)
    except json.JSONDecodeError as error:
        raise FreeFormParseError(f"the model's JSON object is cut off or malformed: {error}") from error
    return JSON_OBJECT.validate_python(candidate)


def _as_object(node: JsonValue) -> dict[str, JsonValue] | None:
    return node if isinstance(node, dict) else None


def _as_list(node: JsonValue, key: str) -> list[JsonValue]:
    if node is None:
        return []
    if not isinstance(node, list):
        raise FreeFormParseError(f"{key} is not a list")
    return node


def _as_text(node: JsonValue) -> str | None:
    if isinstance(node, bool) or node is None:
        return None
    if isinstance(node, str | int | float):
        text = str(node)
        return text if text.strip() else None
    return None


def _value_text(node: JsonValue) -> str | None:
    """A bare string or number, or the "value" (or "value_as_written") member of an object."""
    entry = _as_object(node)
    if entry is None:
        return _as_text(node)
    return _as_text(entry.get("value", entry.get("value_as_written")))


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
    value = _value_text(node)
    if value is None:
        return NOT_FOUND
    entry = _as_object(node)
    page = _as_page(entry.get("page")) if entry is not None else None
    if entry is None or page is None:
        return TextField(value_as_written=value, status="FOUND", citation=None)
    quote = _as_text(entry.get("quote", entry.get("text"))) or value
    return TextField(value_as_written=value, status="FOUND", citation=_whole_page(page, quote, packet))


def _page_citation(node: JsonValue, packet: Packet) -> Citation | None:
    entry = _as_object(node)
    if entry is None:
        return None
    page = _as_page(entry.get("page"))
    text = _as_text(entry.get("text", entry.get("quote")))
    return _whole_page(page, text, packet) if page is not None and text is not None else None


def _page_map(node: JsonValue) -> list[PageMapEntry]:
    entries: list[PageMapEntry] = []
    for item in _as_list(node, "page_map"):
        entry = _as_object(item)
        page = _as_page(entry.get("page")) if entry else None
        if entry is None or page is None:
            continue
        page_type = next((known for known in PAGE_TYPES if known == entry.get("page_type")), "other")
        entries.append(PageMapEntry(page=page, page_type=page_type))
    return entries


def _line_item(node: JsonValue, position: int, packet: Packet) -> LineItem:
    entry = _as_object(node)
    item_no = _value_text(entry.get("item_no")) if entry is not None else None
    if entry is None or item_no is None:
        raise FreeFormParseError(f"line_items entry {position} has no readable item_no")
    return LineItem(
        item_no=item_no,
        quantity=_text_field(entry.get("quantity"), packet),
        unit_price=_text_field(entry.get("unit_price"), packet),
        extension=_text_field(entry.get("extension"), packet),
    )


def _qualification(node: JsonValue, position: int, packet: Packet) -> Qualification:
    entry = _as_object(node)
    citation = _page_citation(node, packet)
    category = next((known for known in QUALIFICATION_CATEGORIES if entry and known == entry.get("category")), None)
    if citation is None or category is None:
        raise FreeFormParseError(f"qualifications entry {position} lacks a known category, a page or its text")
    return Qualification(category=category, citation=citation)


def _subcontractor(node: JsonValue, position: int, packet: Packet) -> SubcontractorEntry:
    entry = _as_object(node)
    if entry is None:
        raise FreeFormParseError(f"subcontractors entry {position} is not an object")
    return SubcontractorEntry(
        name=_text_field(entry.get("name"), packet),
        work=_text_field(entry.get("work"), packet),
        amount=_text_field(entry.get("amount"), packet),
    )


def parse_free_form_extraction(text: str, packet: Packet) -> ExtractionBody:
    document = find_json_object(text)
    missing = [key for key in REQUIRED_KEYS if key not in document]
    if missing:
        raise FreeFormParseError(f"the JSON object lacks the keys {', '.join(missing)}")

    def field(name: str) -> TextField:
        return _text_field(document.get(name), packet)

    def entries(name: str) -> list[JsonValue]:
        return _as_list(document.get(name), name)

    citations = (_page_citation(item, packet) for item in entries("corrections_marked"))
    corrections = [citation for citation in citations if citation is not None]
    return ExtractionBody(
        page_map=_page_map(document.get("page_map")),
        total_words=field("total_words"),
        total_figures=field("total_figures"),
        line_items=[_line_item(item, position, packet) for position, item in enumerate(entries("line_items"), 1)],
        bond_amount=field("bond_amount"),
        surety_name=field("surety_name"),
        bond_principal=field("bond_principal"),
        addenda_refs=[
            reference
            for reference in (_text_field(item, packet) for item in entries("addenda_refs"))
            if reference.status != "NOT_FOUND"
        ],
        license_number=field("license_number"),
        license_class=field("license_class"),
        sbe_pct=field("sbe_pct"),
        gfe_docs_present=field("gfe_docs_present"),
        affidavit_signed=field("affidavit_signed"),
        notary_present=field("notary_present"),
        subcontractors=[
            _subcontractor(item, position, packet) for position, item in enumerate(entries("subcontractors"), 1)
        ],
        validity_days=field("validity_days"),
        corrections_marked=corrections,
        qualifications=[
            _qualification(item, position, packet) for position, item in enumerate(entries("qualifications"), 1)
        ],
    )
