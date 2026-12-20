import pytest

from bidesk.core.providers import FreeFormParseError, parse_free_form_extraction
from tests.core_extraction.extraction_builders import make_packet

PACKET = make_packet()

FREE_FORM = """Here is the extraction you asked for:
```json
{
  "page_map": [{"page": 1, "page_type": "bid_form"}, {"page": 3, "page_type": "mystery"}],
  "total_words": {"value": "One Million Two Hundred Thirty-Four Thousand Dollars", "page": 1},
  "total_figures": {"value": "$1,234,000.00", "page": "1"},
  "bond_amount": null,
  "surety_name": "Harbor Mutual Surety Co.",
  "validity_days": {"value": "ninety (90)", "page": 1, "quote": "Bid valid for ninety (90)"},
  "line_items": [{"item_no": "1", "quantity": {"value": 1, "page": 1}}, {"quantity": {"value": 2}}],
  "addenda_refs": [{"value": "Addendum No. 1", "page": 1}, null],
  "corrections_marked": [{"page": 1, "text": "Total Bid (figures): $1,234,000.00"}, {"text": "no page"}],
  "qualifications": [
    {"category": "condition", "page": 3, "text": "Price assumes City-furnished traffic control."},
    {"category": "made_up", "page": 3, "text": "BID BOND"}
  ],
  "unexpected": "ignored"
}
```
Let me know if you need anything else."""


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
    assert [item.item_no for item in body.line_items] == ["1"]
    assert body.line_items[0].quantity.value_as_written == "1"
    assert len(body.addenda_refs) == 1
    assert len(body.corrections_marked) == 1
    assert [item.category for item in body.qualifications] == ["condition"]


def test_text_without_a_json_object_is_rejected() -> None:
    with pytest.raises(FreeFormParseError):
        parse_free_form_extraction("I could not read the packet. [1, 2]", PACKET)
