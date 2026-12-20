"""The single model task: transcribe cited facts from one bid packet. The model never computes or judges."""

from typing import Literal

from pydantic import Field, JsonValue

from bidesk.contracts.base import Contract

PageType = Literal[
    "bid_form",
    "bid_schedule",
    "bid_bond",
    "addenda_acknowledgement",
    "license",
    "sbe_form",
    "affidavit",
    "subcontractor_list",
    "cover_letter",
    "insurance_certificate",
    "other",
]
FieldStatus = Literal["FOUND", "NOT_FOUND", "UNVERIFIED"]
QualificationCategory = Literal[
    "condition", "exclusion", "alternate_as_base", "short_validity", "escalation", "reviewer_directed_text"
]


class Citation(Contract):
    page: int
    line_start: int
    line_end: int
    quote: str = Field(description="Verbatim text copied from the cited lines. Never paraphrase or repair it.")


class TextField(Contract):
    value_as_written: str | None = Field(
        description="The value exactly as written in the packet, including errors. Null when NOT_FOUND."
    )
    status: FieldStatus
    citation: Citation | None


class PageMapEntry(Contract):
    page: int
    page_type: PageType


class LineItem(Contract):
    item_no: str
    quantity: TextField
    unit_price: TextField
    extension: TextField


class SubcontractorEntry(Contract):
    name: TextField
    work: TextField
    amount: TextField


class Qualification(Contract):
    category: QualificationCategory
    citation: Citation


class ExtractionBody(Contract):
    page_map: list[PageMapEntry]
    total_words: TextField = Field(description="Total bid amount written in words.")
    total_figures: TextField = Field(description="Total bid amount written in figures.")
    line_items: list[LineItem]
    bond_amount: TextField = Field(description="Bid security amount or percentage as written on the bond.")
    surety_name: TextField
    bond_principal: TextField
    addenda_refs: list[TextField] = Field(description="Each addendum acknowledgement exactly as written.")
    license_number: TextField
    license_class: TextField
    sbe_pct: TextField
    gfe_docs_present: TextField = Field(description="Heading line of good-faith-effort documentation, if any.")
    affidavit_signed: TextField = Field(description="The affidavit signature line exactly as written.")
    notary_present: TextField = Field(description="The notary signature line exactly as written.")
    subcontractors: list[SubcontractorEntry]
    validity_days: TextField = Field(description="Bid validity period exactly as written.")
    corrections_marked: list[Citation] = Field(description="Lines carrying handwritten-correction markers.")
    qualifications: list[Qualification]


class Extraction(ExtractionBody):
    packet_id: str


def _strip_schema(node: JsonValue, definitions: dict[str, JsonValue]) -> JsonValue:
    if isinstance(node, list):
        return [_strip_schema(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    reference = node.get("$ref")
    if isinstance(reference, str):
        return _strip_schema(definitions[reference.rsplit("/", 1)[-1]], definitions)
    stripped: dict[str, JsonValue] = {}
    for key, value in node.items():
        if key in ("title", "default"):
            continue
        if key == "properties" and isinstance(value, dict):
            stripped[key] = {name: _strip_schema(sub, definitions) for name, sub in value.items()}
        else:
            stripped[key] = _strip_schema(value, definitions)
    properties = stripped.get("properties")
    if stripped.get("type") == "object":
        stripped["additionalProperties"] = False
        stripped["required"] = list(properties) if isinstance(properties, dict) else []
    enum_values = stripped.get("enum")
    if isinstance(enum_values, list):
        stripped["enum"] = [value for value in enum_values if value != "UNVERIFIED"]
    return stripped


def extraction_json_schema() -> dict[str, JsonValue]:
    """Single source for the CLI --json-schema and the SDK tool input_schema. UNVERIFIED is code-only."""
    schema: dict[str, JsonValue] = ExtractionBody.model_json_schema()
    definitions = schema.pop("$defs", {})
    stripped = _strip_schema(schema, definitions if isinstance(definitions, dict) else {})
    if not isinstance(stripped, dict):
        raise TypeError("extraction schema must be a JSON object")
    return stripped
