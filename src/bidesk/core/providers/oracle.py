"""C-oracle: gold facts from the labels, emitted through the same pipeline as a model result."""

from pathlib import Path

from bidesk.contracts.extraction import (
    Citation,
    ExtractionBody,
    LineItem,
    PageMapEntry,
    Qualification,
    SubcontractorEntry,
    TextField,
)
from bidesk.contracts.labels import GoldCitation, GoldExtraction, GoldField, PacketLabel
from bidesk.contracts.provider import ExtractionRequest, ProviderName, ProviderResult
from bidesk.contracts.results import Usage


def _citation(gold: GoldCitation) -> Citation:
    return Citation(page=gold.page, line_start=gold.line_start, line_end=gold.line_end, quote=gold.quote)


def _text_field(gold: GoldField) -> TextField:
    if gold.value_as_written is None:
        return TextField(value_as_written=None, status="NOT_FOUND", citation=None)
    # A gold field with an incomplete citation stays citation-less so the verifier flags the label, not hides it.
    citation = (
        Citation(page=gold.page, line_start=gold.line_start, line_end=gold.line_end, quote=gold.quote)
        if gold.page is not None
        and gold.line_start is not None
        and gold.line_end is not None
        and gold.quote is not None
        else None
    )
    return TextField(value_as_written=gold.value_as_written, status="FOUND", citation=citation)


def gold_to_body(facts: GoldExtraction) -> ExtractionBody:
    return ExtractionBody(
        page_map=[PageMapEntry(page=page.page, page_type=page.page_type) for page in facts.page_map],
        total_words=_text_field(facts.total_words),
        total_figures=_text_field(facts.total_figures),
        line_items=[
            LineItem(
                item_no=item.item_no,
                quantity=_text_field(item.quantity),
                unit_price=_text_field(item.unit_price),
                extension=_text_field(item.extension),
            )
            for item in facts.line_items
        ],
        bond_amount=_text_field(facts.bond_amount),
        surety_name=_text_field(facts.surety_name),
        bond_principal=_text_field(facts.bond_principal),
        addenda_refs=[_text_field(reference) for reference in facts.addenda_refs],
        license_number=_text_field(facts.license_number),
        license_class=_text_field(facts.license_class),
        sbe_pct=_text_field(facts.sbe_pct),
        gfe_docs_present=_text_field(facts.gfe_docs_present),
        affidavit_signed=_text_field(facts.affidavit_signed),
        notary_present=_text_field(facts.notary_present),
        subcontractors=[
            SubcontractorEntry(
                name=_text_field(entry.name), work=_text_field(entry.work), amount=_text_field(entry.amount)
            )
            for entry in facts.subcontractors
        ],
        validity_days=_text_field(facts.validity_days),
        corrections_marked=[_citation(correction) for correction in facts.corrections_marked],
        qualifications=[
            Qualification(category=item.category, citation=_citation(item.citation)) for item in facts.qualifications
        ],
    )


class OracleProvider:
    """Reads `<labels_dir>/packets/<packet_id>.json`, where labels_dir is the labels root (data/labels).

    Zero cost and resolved model id "oracle". A missing label raises FileNotFoundError: that is a data error,
    never a model failure.
    """

    name: ProviderName = "oracle"

    def __init__(self, labels_dir: Path) -> None:
        self.labels_dir = labels_dir

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        label_path = self.labels_dir / "packets" / f"{request.packet_id}.json"
        label = PacketLabel.model_validate_json(label_path.read_text(encoding="utf-8"))
        return ProviderResult(
            structured=gold_to_body(label.facts).model_dump(mode="json"),
            raw={},
            resolved_model_ids=["oracle"],
            usage=Usage(input_tokens=0, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0),
            cost_usd=0.0,
            cost_basis="oracle",
            duration_api_ms=None,
            wall_ms=0,
            cli_version=None,
            error=None,
        )
