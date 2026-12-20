import json

import pytest
from pydantic import JsonValue

from bidesk.contracts.extraction import Citation
from bidesk.contracts.provider import Recording
from bidesk.core.parsers import token_bounded_prefixes
from bidesk.core.pipeline import review_packet
from bidesk.core.providers import FakeProvider, FreeFormParseError, parse_free_form_extraction
from bidesk.core.providers.free_form import REQUIRED_KEYS
from bidesk.core.providers.json_objects import JSON_OBJECT
from tests.core_extraction.extraction_builders import found, make_packet
from tests.core_pipeline.pipeline_builders import C2, REPO_ROOT, SOURCES, result

PACKET = make_packet()
C1 = C2.model_copy(update={"config_id": "C1", "prompt_version": "v1"})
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
  "validity_days": {"value": "ninety (90)", "page": 1, "quote": "valid ninety days"},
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
    total_words = "One Million Two Hundred Thirty-Four Thousand Dollars"
    assert body.total_words == found(total_words, 1, 2, 2, f"Total Bid (words): {total_words}")
    assert body.total_figures == found("$1,234,000.00", 1, 3, 3, "Total Bid (figures): $1,234,000.00")
    assert body.bond_amount.status == "NOT_FOUND"
    assert body.license_number.status == "NOT_FOUND"
    assert body.surety_name.status == "FOUND"
    assert body.surety_name.citation is None
    assert body.validity_days == found("ninety (90)", 1, 4, 4, "Bid valid for ninety (90)")
    assert body.line_items[0].quantity.status == "UNVERIFIED"
    assert body.addenda_refs[0].status == "UNVERIFIED"
    assert [entry.page_type for entry in body.page_map] == ["bid_form", "other"]
    assert [item.item_no for item in body.line_items] == ["1", "2", "3"]
    assert body.line_items[0].quantity.value_as_written == "1"
    assert body.line_items[1].unit_price.value_as_written == "$5.00"
    assert len(body.addenda_refs) == 1
    assert len(body.corrections_marked) == 1
    assert [item.category for item in body.qualifications] == ["condition"]


@pytest.mark.parametrize(
    ("value", "page"), [("$1,234", 1), ("1", 1), ("[PAGE UNREADABLE]", 2), ("Harbor Mutual Surety Co.", 9)]
)
def test_a_value_no_line_of_its_page_holds_is_unverified_and_keeps_its_page(value: str, page: int) -> None:
    field = parse_free_form_extraction(free_form(surety_name={"value": value, "page": page}), PACKET).surety_name
    assert field.status == "UNVERIFIED"
    assert field.citation is not None
    assert (field.citation.page, field.citation.line_start, field.citation.quote) == (page, 1, value)


def test_a_value_printed_on_several_lines_is_cited_at_the_first_of_them() -> None:
    value = "Bid"
    field = parse_free_form_extraction(free_form(surety_name={"value": value, "page": 1}), PACKET).surety_name
    holding = [line for line in PACKET.pages[0].lines if token_bounded_prefixes(value, line.text)]
    assert len(holding) > 1
    assert field.status == "FOUND"
    assert field.citation == Citation(
        page=1, line_start=holding[0].line, line_end=holding[0].line, quote=holding[0].text
    )


@pytest.mark.parametrize("name", ["affidavit_signed", "notary_present"])
def test_a_line_bearing_value_printed_on_several_lines_is_unverified(name: str) -> None:
    answer: dict[str, JsonValue] = {name: {"value": "Bid", "page": 1}}
    body = parse_free_form_extraction(free_form(**answer), PACKET)
    assert getattr(body, name).status == "UNVERIFIED"


def test_an_addendum_reference_printed_on_several_lines_is_unverified_and_keeps_its_page() -> None:
    body = parse_free_form_extraction(free_form(addenda_refs=[{"value": "Bid", "page": 1}]), PACKET)
    [reference] = body.addenda_refs
    assert reference.status == "UNVERIFIED"
    assert reference.citation is not None
    assert (reference.citation.page, reference.citation.quote) == (1, "Bid")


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
    with pytest.raises(FreeFormParseError, match="lacks the keys bond_amount"):
        parse_free_form_extraction(json.dumps(complete), PACKET)
    assert parse_free_form_extraction(free_form(), PACKET).bond_amount.status == "NOT_FOUND"


@pytest.mark.parametrize(
    ("key", "node", "message"),
    [
        ("affidavit_signed", True, "affidavit_signed has no readable value"),
        ("affidavit_signed", {"value": True, "page": 1}, "affidavit_signed has no readable value"),
        ("affidavit_signed", {"text": "Signature: /s/ Dana Whitfield", "page": 1}, "affidavit_signed"),
        ("bond_amount", [{"value": "10%", "page": 3}], "bond_amount has no readable value"),
        ("surety_name", {"value": None, "page": 3}, "surety_name has no readable value"),
        ("surety_name", "  ", "surety_name has no readable value"),
        ("addenda_refs", [{"text": "Addendum No. 1", "page": 1}], "addenda_refs entry 1 has no readable value"),
        ("line_items", [{"item_no": "1", "unit_price": {"page": 1}}], "line_items entry 1 unit_price"),
        ("subcontractors", [{"name": True}], "subcontractors entry 1 name"),
    ],
)
def test_a_present_field_without_a_readable_value_is_a_parse_error_not_not_found(
    key: str, node: JsonValue, message: str
) -> None:
    with pytest.raises(FreeFormParseError, match=message):
        parse_free_form_extraction(free_form(**{key: node}), PACKET)


def test_cut_off_output_is_a_parse_error_never_its_first_nested_object() -> None:
    text = free_form(page_map=[{"page": 1, "page_type": "bid_form"}], total_figures={"value": "$5.00", "page": 1})
    with pytest.raises(FreeFormParseError, match="cut off or malformed"):
        parse_free_form_extraction(text[: len(text) // 2], PACKET)


@pytest.mark.parametrize(
    "preamble",
    ['Each field is given as {"value", "page"}.\n', 'For example {"value": "$5.00", "page": 1}.\n', "{ not JSON }\n"],
)
def test_a_brace_in_the_preamble_does_not_hide_the_extraction(preamble: str) -> None:
    body = parse_free_form_extraction(preamble + free_form(total_figures={"value": "$1,234,000.00", "page": 1}), PACKET)
    assert body.total_figures.value_as_written == "$1,234,000.00"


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


def test_v1_values_anchored_to_their_printed_line_read_its_box_and_pass_the_signature_grammar() -> None:
    packet_id = "Q-2026-003-B07"
    recording = next(recording for recording in dev_c1_recordings() if recording.packet_id == packet_id)
    text = recording.result.raw["result"]
    assert isinstance(text, str)
    document = JSON_OBJECT.validate_json(text[text.index("{") : text.rindex("}") + 1])
    document["addenda_refs"] = [{"value": "Addendum No. 1", "page": 5}, {"value": "Addendum No. 2", "page": 5}]
    document["affidavit_signed"] = {"value": "Signature: /s/ Jonah Pell", "page": 8}
    document["notary_present"] = {"value": "Notary Public: /s/ E. Sorensen, Commission No. 2292743", "page": 8}
    raw_result = result().model_copy(update={"raw": {"result": json.dumps(document)}})
    review = review_packet(packet_id, FakeProvider({packet_id: raw_result}), C1, SOURCES)
    assert review.extraction is not None
    assert [reference.citation for reference in review.extraction.addenda_refs] == [
        Citation(page=5, line_start=10, line_end=10, quote="[ ] Addendum No. 1"),
        Citation(page=5, line_start=11, line_end=11, quote="[ ] Addendum No. 2"),
    ]
    r05 = {outcome.subject: outcome.reason_code for outcome in review.rule_results if outcome.rule_id == "R05"}
    assert r05 == {"A1": "CLARIFICATION_ADDENDUM_UNACKNOWLEDGED", "A2": "PRICE_ADDENDUM_UNACKNOWLEDGED"}
    assert [outcome.reason_code for outcome in review.rule_results if outcome.rule_id == "R08"] == [
        "AFFIDAVIT_COMPLETE"
    ]
