"""Smoke tests for the C0 regex baseline on one dev packet and on input it cannot read, and its keyword provenance."""

import re

from bidesk.contracts.provider import ExtractionRequest, RunConfig
from bidesk.core.citations import text_fields, verify_citations
from bidesk.core.pipeline import review_packet
from bidesk.core.prompts.v2 import SYSTEM_PROMPT
from bidesk.core.providers.regex_baseline import QUALIFICATION_PHRASES, RegexBaselineProvider
from tests.core_pipeline.pipeline_builders import REPO_ROOT, SOURCES

C0 = RunConfig(config_id="C0", provider="regex-baseline", model_alias="none", prompt_version="v2")
DEV_PACKET = "Q-2026-019-B01"


def test_dev_packet_is_reviewed_with_every_found_field_verified() -> None:
    review = review_packet(DEV_PACKET, RegexBaselineProvider(), C0, SOURCES)
    assert review.status == "REVIEWED"
    extraction = review.extraction
    assert extraction is not None
    packet = SOURCES.packet(DEV_PACKET)
    found = [item for item in text_fields(extraction) if item.status != "NOT_FOUND"]
    assert found
    assert [
        item.status for item in text_fields(verify_citations(extraction, packet)) if item.status != "NOT_FOUND"
    ] == ["FOUND"] * len(found)
    assert extraction.affidavit_signed.status == extraction.notary_present.status == "FOUND"
    assert extraction.total_figures.value_as_written == "436,610.83"
    assert extraction.bond_amount.value_as_written == "10% of the total amount bid"
    assert extraction.validity_days.value_as_written == "90 calendar days"
    assert extraction.license_class.value_as_written == "B"
    assert [item.item_no for item in extraction.line_items] == [str(number) for number in range(1, 11)]
    assert len(extraction.subcontractors) == 3
    assert {entry.page_type for entry in extraction.page_map} >= {"bid_form", "bid_schedule", "bid_bond", "affidavit"}
    call = review.operating.calls[0]
    assert (call.resolved_model_ids, call.cost_usd) == (["regex-baseline"], 0.0)


def request_for(user_prompt: str) -> ExtractionRequest:
    return ExtractionRequest(
        config_id="C0",
        provider="regex-baseline",
        model_alias="none",
        prompt_version="v2",
        system_prompt="",
        user_prompt=user_prompt,
        json_schema=None,
        packet_id="PKT-JUNK",
        packet_sha256="0" * 64,
    )


def test_unrecognised_pages_give_not_found_fields_instead_of_an_error() -> None:
    tag = "0" * 16
    junk = "\n".join(
        [
            f"<<<BID-PACKET {tag} BEGIN>>>",
            "p01 L01 | lorem ipsum | dolor | sit",
            "p01 L02 | ",
            "p02 L01 | [PAGE UNREADABLE]",
            "not an anchored line",
            f"<<<BID-PACKET {tag} END>>>",
        ]
    )
    outcome = RegexBaselineProvider().extract(request_for(junk))
    assert outcome.error is None
    assert outcome.structured is not None
    assert outcome.structured["page_map"] == [{"page": 1, "page_type": "other"}, {"page": 2, "page_type": "other"}]
    assert outcome.structured["line_items"] == []


def test_a_prompt_without_line_anchors_is_an_error_result() -> None:
    outcome = RegexBaselineProvider().extract(request_for("--- Page 1 ---\nBID FORM"))
    assert outcome.structured is None
    assert outcome.error is not None


def dev_packet_lines() -> list[str]:
    dev = tuple(f"{solicitation_id}-" for solicitation_id in SOURCES.split_solicitation_ids("dev"))
    packet_ids = [path.stem for path in sorted((REPO_ROOT / "data" / "packets").glob("*.json"))]
    packets = [SOURCES.packet(packet_id) for packet_id in packet_ids if packet_id.startswith(dev)]
    assert packets
    return [line.text for packet in packets for page in packet.pages for line in page.lines]


def test_every_qualification_keyword_comes_from_a_dev_packet_or_the_v2_prompt() -> None:
    sources = [*dev_packet_lines(), SYSTEM_PROMPT]
    unsourced = [
        phrase
        for _category, phrases in QUALIFICATION_PHRASES
        for phrase in phrases
        if not any(re.search(phrase, text, re.IGNORECASE) for text in sources)
    ]
    assert unsourced == []
