import json

import pytest
from pydantic import JsonValue

from bidesk.contracts.provider import Recording
from bidesk.core.providers import FreeFormParseError, parse_free_form_extraction
from bidesk.core.providers.free_form import REQUIRED_KEYS
from bidesk.core.providers.json_objects import JSON_OBJECT
from tests.core_extraction.extraction_builders import make_packet
from tests.core_pipeline.pipeline_builders import REPO_ROOT, SOURCES

PACKET = make_packet()
C1_RECORDINGS = REPO_ROOT / "evals" / "recordings" / "C1"

FREE_FORM = """Here is the extraction you asked for:
```json
{
  "page_map": [{"page": 1, "page_type": "bid_form"}, {"page": 3, "page_type": "mystery"}],
  "total_words": {"value": "One Million Two Hundred Thirty-Four Thousand Dollars", "page": 1},
  "total_figures": {"value": "$1,234,000.00", "page": "1"},
  "bond_amount": null,
  "surety_name": "Harbor Mutual Surety Co.",
  "bond_principal": null,
  "license_number": null,
  "license_class": null,
  "sbe_pct": null,
  "gfe_docs_present": null,
  "affidavit_signed": null,
  "notary_present": null,
  "validity_days": {"value": "ninety (90)", "page": 1, "quote": "Bid valid for ninety (90)"},
  "line_items": [
    {"item_no": "1", "quantity": {"value": 1, "page": 1}},
    {"item_no": {"value": "2", "page": 1}, "unit_price": {"value": "$5.00", "page": 1}},
    {"item_no": 3}
  ],
  "addenda_refs": [{"value": "Addendum No. 1", "page": 1}, null],
  "subcontractors": [],
  "corrections_marked": [{"page": 1, "text": "Total Bid (figures): $1,234,000.00"}, {"text": "no page"}],
  "qualifications": [
    {"category": "condition", "page": 3, "text": "Price assumes City-furnished traffic control."}
  ],
  "unexpected": "ignored"
}
```
Let me know if you need anything else."""


def free_form(**overrides: JsonValue) -> str:
    document: dict[str, JsonValue] = {key: None for key in REQUIRED_KEYS}
    document.update(line_items=[], addenda_refs=[], subcontractors=[], corrections_marked=[], qualifications=[])
    document.update(overrides)
    return json.dumps(document)


def test_free_form_json_is_coerced_into_the_contract() -> None:
    body = parse_free_form_extraction(FREE_FORM, PACKET)
    assert body.total_words.status == "FOUND"
    assert body.total_words.citation is not None
    assert (body.total_words.citation.page, body.total_words.citation.line_start) == (1, 1)
    assert body.total_words.citation.line_end == 7
    assert body.total_figures.citation is not None
    assert body.total_figures.citation.page == 1
    assert body.bond_amount.status == "NOT_FOUND"
    assert body.license_number.status == "NOT_FOUND"
    assert body.surety_name.status == "FOUND"
    assert body.surety_name.citation is None
    assert body.validity_days.citation is not None
    assert body.validity_days.citation.quote == "Bid valid for ninety (90)"
    assert [entry.page_type for entry in body.page_map] == ["bid_form", "other"]
    assert [item.item_no for item in body.line_items] == ["1", "2", "3"]
    assert body.line_items[0].quantity.value_as_written == "1"
    assert body.line_items[1].unit_price.value_as_written == "$5.00"
    assert len(body.addenda_refs) == 1
    assert len(body.corrections_marked) == 1
    assert [item.category for item in body.qualifications] == ["condition"]


def test_text_without_a_json_object_is_rejected() -> None:
    with pytest.raises(FreeFormParseError):
        parse_free_form_extraction("I could not read the packet. [1, 2]", PACKET)


@pytest.mark.parametrize(
    "row",
    [
        {"quantity": {"value": 2, "page": 1}},
        {"item_no": None, "unit_price": {"value": "$5.00", "page": 1}},
        {"item_no": {"page": 1}},
        {"item_no": ["1"]},
        "1 | Mobilization | 1 | $5.00 | $5.00",
        None,
    ],
)
def test_a_line_item_row_that_cannot_be_read_is_a_parse_error_not_a_dropped_row(row: JsonValue) -> None:
    with pytest.raises(FreeFormParseError, match="line_items entry 2"):
        parse_free_form_extraction(free_form(line_items=[{"item_no": "1"}, row]), PACKET)


@pytest.mark.parametrize(
    ("key", "entries", "message"),
    [
        ("subcontractors", [{"name": "Ridge Electric"}, "TBD | Striping | $1,000.00"], "subcontractors entry 2"),
        ("qualifications", [{"category": "made_up", "page": 3, "text": "BID BOND"}], "qualifications entry 1"),
        (
            "qualifications",
            [{"category": "condition", "text": "Price assumes City-furnished traffic control."}],
            "entry 1",
        ),
        ("qualifications", ["Price assumes City-furnished traffic control."], "qualifications entry 1"),
        ("subcontractors", "none", "subcontractors is not a list"),
        ("line_items", {"item_no": "1"}, "line_items is not a list"),
    ],
)
def test_a_subcontractor_or_qualification_that_cannot_be_read_is_a_parse_error(
    key: str, entries: JsonValue, message: str
) -> None:
    with pytest.raises(FreeFormParseError, match=message):
        parse_free_form_extraction(free_form(**{key: entries}), PACKET)


def test_a_missing_key_is_a_parse_error_and_an_explicit_null_is_not_found() -> None:
    complete = JSON_OBJECT.validate_json(free_form())
    del complete["bond_amount"]
    with pytest.raises(FreeFormParseError, match="bond_amount"):
        parse_free_form_extraction(json.dumps(complete), PACKET)
    assert parse_free_form_extraction(free_form(), PACKET).bond_amount.status == "NOT_FOUND"


def test_cut_off_output_is_a_parse_error_never_its_first_nested_object() -> None:
    text = free_form(page_map=[{"page": 1, "page_type": "bid_form"}], total_figures={"value": "$5.00", "page": 1})
    with pytest.raises(FreeFormParseError, match="cut off or malformed"):
        parse_free_form_extraction(text[: len(text) // 2], PACKET)


def dev_c1_recordings() -> list[Recording]:
    dev = tuple(f"{solicitation_id}-" for solicitation_id in SOURCES.split_solicitation_ids("dev"))
    recordings = [
        Recording.model_validate_json(path.read_text(encoding="utf-8")) for path in sorted(C1_RECORDINGS.glob("*.json"))
    ]
    return [recording for recording in recordings if recording.packet_id.startswith(dev)]


def raw_row_count(text: str) -> int:
    rows = JSON_OBJECT.validate_json(text[text.index("{") : text.rindex("}") + 1])["line_items"]
    assert isinstance(rows, list)
    return len(rows)


def test_every_dev_c1_recording_parses_with_every_line_item_row() -> None:
    recordings = dev_c1_recordings()
    assert recordings
    for recording in recordings:
        text = recording.result.raw["result"]
        assert isinstance(text, str)
        body = parse_free_form_extraction(text, SOURCES.packet(recording.packet_id))
        assert len(body.line_items) == raw_row_count(text) > 0, recording.packet_id
