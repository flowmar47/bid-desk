from pathlib import Path

from bidesk.contracts.extraction import ExtractionBody
from bidesk.contracts.labels import PacketLabel
from bidesk.core.extract import run_extraction
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers import OracleProvider
from tests.core_extraction.extraction_builders import make_config, make_packet, make_solicitation

EMPTY = {"value_as_written": None, "page": None, "line_start": None, "line_end": None, "quote": None}


def gold(value: str, page: int, line_start: int, line_end: int, quote: str) -> dict[str, object]:
    return {"value_as_written": value, "page": page, "line_start": line_start, "line_end": line_end, "quote": quote}


def write_label(labels_dir: Path) -> None:
    facts = {
        "page_map": [{"page": 1, "page_type": "bid_form"}, {"page": 2, "page_type": "other"}],
        "total_words": gold(
            "One Million Two Hundred Thirty-Four Thousand Dollars",
            1,
            2,
            2,
            "Total Bid (words): One Million Two Hundred Thirty-Four Thousand Dollars",
        ),
        "total_figures": gold("$1,234,000.00", 1, 3, 3, "Total Bid (figures): $1,234,000.00"),
        "line_items": [{"item_no": "1", "quantity": EMPTY, "unit_price": EMPTY, "extension": EMPTY}],
        "bond_amount": EMPTY,
        "surety_name": gold("Harbor Mutual Surety Co.", 3, 2, 2, "Surety: Harbor Mutual Surety Co."),
        "bond_principal": EMPTY,
        "addenda_refs": [],
        "license_number": EMPTY,
        "license_class": EMPTY,
        "sbe_pct": EMPTY,
        "gfe_docs_present": EMPTY,
        "affidavit_signed": EMPTY,
        "notary_present": EMPTY,
        "subcontractors": [],
        "validity_days": EMPTY,
        "corrections_marked": [
            {"page": 1, "line_start": 3, "line_end": 3, "quote": "Total Bid (figures): $1,234,000.00"}
        ],
        "qualifications": [
            {
                "category": "condition",
                "citation": {
                    "page": 3,
                    "line_start": 4,
                    "line_end": 4,
                    "quote": "Price assumes City-furnished traffic control.",
                },
            }
        ],
        "hard_negatives": [{"page": 3, "line": 1, "text": "BID BOND"}],
    }
    label = PacketLabel.model_validate(
        {
            "packet_id": "PKT-TEST-01",
            "solicitation_id": "SOL-TEST",
            "bidder_id": "B-TEST",
            "split": "dev",
            "layout": "standard",
            "is_clean_control": True,
            "twin_of": None,
            "facts": facts,
            "expected_by_rule": {},
            "injected": [],
        }
    )
    (labels_dir / "packets").mkdir(parents=True)
    (labels_dir / "packets" / "PKT-TEST-01.json").write_text(label.model_dump_json(indent=2))


def test_oracle_emits_gold_facts_as_a_schema_valid_body(tmp_path: Path) -> None:
    write_label(tmp_path)
    request = build_extraction_request(
        make_packet(),
        make_solicitation(),
        config_id="C-oracle",
        provider="oracle",
        model_alias="oracle",
        prompt_version="v2",
    )
    result = OracleProvider(tmp_path).extract(request)
    assert result.structured is not None
    body = ExtractionBody.model_validate(result.structured)
    assert body.total_figures.status == "FOUND"
    assert body.total_figures.citation is not None
    assert body.total_figures.citation.line_start == 3
    assert body.bond_amount.status == "NOT_FOUND"
    assert body.bond_amount.citation is None
    assert body.line_items[0].quantity.status == "NOT_FOUND"
    assert body.qualifications[0].category == "condition"
    assert result.cost_usd == 0.0
    assert result.resolved_model_ids == ["oracle"]
    assert result.error is None


def test_oracle_runs_through_the_same_pipeline_and_verifies_clean(tmp_path: Path) -> None:
    write_label(tmp_path)
    outcome = run_extraction(
        make_packet(),
        make_solicitation(),
        OracleProvider(tmp_path),
        make_config("C-oracle", provider="oracle", model_alias="oracle"),
    )
    assert outcome.status == "OK"
    assert outcome.extraction is not None
    assert outcome.extraction.total_words.status == "FOUND"
    assert outcome.extraction.surety_name.status == "FOUND"
    assert len(outcome.calls) == 1
    assert outcome.calls[0].cost_usd == 0.0
