"""Lenient parser for prompt v1's free-form JSON (raw["result"]), coerced into the ExtractionBody contract.

Coercion rules, applied without judgement:
- The extraction is the first JSON object, trying each "{" in order, that decodes with every ExtractionBody key, as
  the v1 prompt asks. Surrounding prose, code fences and braces in that prose are skipped. When no object holds every
  key (missing keys, or cut off or malformed), that is a parse error; a nested object never stands in for it.
- Only an explicit null says the packet lacks an item: a null field becomes NOT_FOUND, and a null addenda_refs entry
  is dropped. A field or addenda_refs entry that is present but has no readable value (a boolean, a list, an empty
  string, or an object whose "value" is missing, null or empty) is a parse error. Unknown keys are ignored.
- A field written as {"value": ..., "page": N} names only its page, so it is cited at the one line of page N that
  holds the value (whitespace-normalized, on token boundaries), with that whole line as its quote; the model's own
  "quote" or "text" is not used. When no single line of the page holds it, the field is UNVERIFIED with a
  whole-page citation, so the page it named is still graded.
- A field with a value but no usable page becomes FOUND without a citation, which the verifier marks UNVERIFIED.
- A bare string or number is taken as a value with no page.
- Numbers are kept as Python prints them, so as-written formatting (two decimals, commas) can be lost. That is a
  measured weakness of v1, not something this parser repairs.
- A list field holding anything but a list or null is a parse error, and so is a line item, subcontractor or
  qualification that cannot be read: a line item that is not an object or whose item_no is neither bare text nor the
  value of a {"value", "page"} object, a subcontractor entry that is not an object, or a qualification without a
  known category, a page and its text. A dropped entry would read as absent and could pass its rule.
- Qualifications and corrections keep a whole-page citation quoting the model's "text". Corrections without a page or
  text are dropped; no rule reads corrections.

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
from bidesk.core.parsers import token_bounded_prefixes
from bidesk.core.providers.json_objects import JSON_OBJECT

PAGE_TYPES: tuple[PageType, ...] = get_args(PageType)
QUALIFICATION_CATEGORIES: tuple[QualificationCategory, ...] = get_args(QualificationCategory)
REQUIRED_KEYS: tuple[str, ...] = tuple(ExtractionBody.model_fields)
NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


class FreeFormParseError(ValueError):
    pass


def find_json_object(text: str) -> dict[str, JsonValue]:
    """The first JSON object in the text that holds every extraction key, trying each "{" in order.

    A brace in surrounding prose therefore never hides the extraction, and a nested object never stands in for a cut-off
    one, because no nested object holds the top-level keys.
    """
    decoder = json.JSONDecoder()
    start = text.find("{")
    if start < 0:
        raise FreeFormParseError("no JSON object found in the model's free-form output")
    first_error: json.JSONDecodeError | None = None
    closest_missing: list[str] | None = None
    while start >= 0:
        try:
            candidate, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError as error:
            first_error = first_error or error
            candidate = None
        if isinstance(candidate, dict):
            missing = [key for key in REQUIRED_KEYS if key not in candidate]
            if not missing:
                return JSON_OBJECT.validate_python(candidate)
            if len(missing) < len(closest_missing or REQUIRED_KEYS):
                closest_missing = missing
        start = text.find("{", start + 1)
    if closest_missing:
        raise FreeFormParseError(f"the JSON object lacks the keys {', '.join(closest_missing)}")
    detail = f": {first_error}" if first_error else ""
    raise FreeFormParseError(f"the model's JSON object is cut off or malformed{detail}")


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


# Their rules read the printed line itself (the box before an addendum, the signature line's grammar), so the value
# must sit on exactly one line; other values often print twice on a page (the surety on the bond and on the attorney
# line) and any line holding them carries the same text.
LINE_BEARING_FIELDS = frozenset({"affidavit_signed", "notary_present"})


def _text_field(node: JsonValue, name: str, packet: Packet, *, line_bearing: bool = False) -> TextField:
    if node is None:
        return NOT_FOUND
    value = _value_text(node)
    if value is None:
        raise FreeFormParseError(f"{name} has no readable value")
    entry = _as_object(node)
    page = _as_page(entry.get("page")) if entry is not None else None
    if entry is None or page is None:
        return TextField(value_as_written=value, status="FOUND", citation=None)
    return _anchored(value, page, packet, line_bearing=line_bearing)


def _anchored(value: str, page_number: int, packet: Packet, *, line_bearing: bool) -> TextField:
    """A v1 value names only its page, so it is cited at the first line of that page that holds it, the whole line as
    the quote; a line-bearing value must be on exactly one line. Otherwise it stays unverified, keeping a whole-page
    citation so the page it named is still graded."""
    page = next((candidate for candidate in packet.pages if candidate.page == page_number), None)
    holding = [line for line in page.lines if token_bounded_prefixes(value, line.text)] if page else []
    if page is None or page.status != "OK" or not holding or (line_bearing and len(holding) != 1):
        return TextField(value_as_written=value, status="UNVERIFIED", citation=_whole_page(page_number, value, packet))
    line = holding[0]
    citation = Citation(page=page_number, line_start=line.line, line_end=line.line, quote=line.text)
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
        quantity=_text_field(entry.get("quantity"), f"line_items entry {position} quantity", packet),
        unit_price=_text_field(entry.get("unit_price"), f"line_items entry {position} unit_price", packet),
        extension=_text_field(entry.get("extension"), f"line_items entry {position} extension", packet),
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
        name=_text_field(entry.get("name"), f"subcontractors entry {position} name", packet),
        work=_text_field(entry.get("work"), f"subcontractors entry {position} work", packet),
        amount=_text_field(entry.get("amount"), f"subcontractors entry {position} amount", packet),
    )


def parse_free_form_extraction(text: str, packet: Packet) -> ExtractionBody:
    document = find_json_object(text)

    def field(name: str) -> TextField:
        return _text_field(document.get(name), name, packet, line_bearing=name in LINE_BEARING_FIELDS)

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
            for reference in (
                _text_field(item, f"addenda_refs entry {position}", packet, line_bearing=True)
                for position, item in enumerate(entries("addenda_refs"), 1)
            )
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
