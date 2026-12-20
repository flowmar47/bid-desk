"""Extraction graders: field exact match, as-written fidelity, citation checks and qualifications.

Every citation is checked here against the packet text (contracts.md section 5) instead of trusting the status the
pipeline left, so a config with the verifier off (A1) is graded on the same footing as one with it on.

Pairing: scalar fields by name, line items by item_no, addenda refs by equal value and subcontractors by equal
name, each then by position for what is left. A side with no entry counts as NOT_FOUND. A field matches when the
statuses are equal after that check and, for FOUND, the values are equal after comparable_value; an UNVERIFIED field
never matches, because labels are only FOUND or NOT_FOUND. FAILED_MODEL packets have no extraction and are not in
these metrics.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from bidesk.contracts.evals import Proportion
from bidesk.contracts.extraction import Citation, Extraction, LineItem, SubcontractorEntry, TextField
from bidesk.contracts.labels import (
    GoldCitation,
    GoldExtraction,
    GoldField,
    GoldLineItem,
    GoldSubcontractor,
    PacketLabel,
)
from bidesk.contracts.packet import Packet
from bidesk.core.citations import normalize_whitespace, qualification_is_verified, text_fields, verify_citations
from bidesk.evals.stats import Tally

FIELD_GROUPS = ("totals", "line_items", "bond", "addenda", "license", "sbe", "affidavit", "subcontractors", "validity")
# Generator defect classes whose seeded error must survive transcription, and the field each one corrupts.
AS_WRITTEN_DEFECT_FIELDS = {"extension_error": "extension", "figures_transposed": "total_figures"}
LINE_ITEM_PARTS = ("quantity", "unit_price", "extension")
SUBCONTRACTOR_PARTS = ("name", "work", "amount")


def comparable_value(value: str | None) -> str | None:
    """The one normalization for comparing a value with its label: whitespace only (runs collapse, ends strip).

    Case, punctuation and OCR-style letters stay, because the model must transcribe exactly as written.
    """
    return None if value is None else normalize_whitespace(value)


@dataclass(frozen=True)
class FieldPair:
    group: str
    part: str
    gold: GoldField | None
    extracted: TextField | None


def field_matches(pair: FieldPair) -> bool:
    gold_value = pair.gold.value_as_written if pair.gold else None
    if pair.extracted is None or pair.extracted.status == "NOT_FOUND":
        return gold_value is None
    return (
        pair.extracted.status == "FOUND"
        and gold_value is not None
        and comparable_value(pair.extracted.value_as_written) == comparable_value(gold_value)
    )


def _in_order[GoldT, ExtractedT](
    gold: list[GoldT], extracted: list[ExtractedT]
) -> list[tuple[GoldT | None, ExtractedT | None]]:
    return [
        (gold[index] if index < len(gold) else None, extracted[index] if index < len(extracted) else None)
        for index in range(max(len(gold), len(extracted)))
    ]


def _gold_line_item_parts(item: GoldLineItem | None) -> list[GoldField | None]:
    return [item.quantity, item.unit_price, item.extension] if item else [None, None, None]


def _extracted_line_item_parts(item: LineItem | None) -> list[TextField | None]:
    return [item.quantity, item.unit_price, item.extension] if item else [None, None, None]


def _gold_subcontractor_parts(entry: GoldSubcontractor | None) -> list[GoldField | None]:
    return [entry.name, entry.work, entry.amount] if entry else [None, None, None]


def _extracted_subcontractor_parts(entry: SubcontractorEntry | None) -> list[TextField | None]:
    return [entry.name, entry.work, entry.amount] if entry else [None, None, None]


def _line_item_pairs(gold_items: list[GoldLineItem], extracted_items: list[LineItem]) -> list[FieldPair]:
    gold_by_number = {item.item_no: item for item in gold_items}
    extracted_by_number: dict[str, LineItem] = {}
    for item in extracted_items:
        # shortcut: a repeated item_no keeps its first entry and the repeat goes ungraded; grade repeats if a
        # recorded config starts emitting them.
        extracted_by_number.setdefault(item.item_no, item)
    pairs = []
    for item_no in dict.fromkeys([*gold_by_number, *extracted_by_number]):
        gold_parts = _gold_line_item_parts(gold_by_number.get(item_no))
        extracted_parts = _extracted_line_item_parts(extracted_by_number.get(item_no))
        pairs += [
            FieldPair("line_items", part, gold, extracted)
            for part, gold, extracted in zip(LINE_ITEM_PARTS, gold_parts, extracted_parts, strict=True)
        ]
    return pairs


def _paired_by_value[GoldT, ExtractedT](
    gold: list[GoldT],
    extracted: list[ExtractedT],
    gold_value: Callable[[GoldT], str | None],
    extracted_value: Callable[[ExtractedT], str | None],
) -> list[tuple[GoldT | None, ExtractedT | None]]:
    """Entries with equal comparable values pair first, so a reordered list is not graded as all wrong."""
    unclaimed = list(extracted)
    pairs: list[tuple[GoldT | None, ExtractedT | None]] = []
    unmatched_gold = []
    for gold_entry in gold:
        wanted = comparable_value(gold_value(gold_entry))
        same = next(
            (entry for entry in unclaimed if wanted is not None and comparable_value(extracted_value(entry)) == wanted),
            None,
        )
        if same is None:
            unmatched_gold.append(gold_entry)
        else:
            unclaimed.remove(same)
            pairs.append((gold_entry, same))
    return pairs + _in_order(unmatched_gold, unclaimed)


def _subcontractor_pairs(gold_entries: list[GoldSubcontractor], extracted: list[SubcontractorEntry]) -> list[FieldPair]:
    entries = _paired_by_value(
        gold_entries, extracted, lambda entry: entry.name.value_as_written, lambda entry: entry.name.value_as_written
    )
    return [
        FieldPair("subcontractors", part, gold, extracted_field)
        for gold_entry, extracted_entry in entries
        for part, gold, extracted_field in zip(
            SUBCONTRACTOR_PARTS,
            _gold_subcontractor_parts(gold_entry),
            _extracted_subcontractor_parts(extracted_entry),
            strict=True,
        )
    ]


def _addenda_pairs(gold_refs: list[GoldField], extracted_refs: list[TextField]) -> list[FieldPair]:
    references = _paired_by_value(
        gold_refs,
        extracted_refs,
        lambda reference: reference.value_as_written,
        lambda reference: reference.value_as_written,
    )
    return [FieldPair("addenda", "addenda_ref", gold, extracted) for gold, extracted in references]


def field_pairs(facts: GoldExtraction, extraction: Extraction) -> list[FieldPair]:
    return [
        FieldPair("totals", "total_words", facts.total_words, extraction.total_words),
        FieldPair("totals", "total_figures", facts.total_figures, extraction.total_figures),
        FieldPair("bond", "bond_amount", facts.bond_amount, extraction.bond_amount),
        FieldPair("bond", "surety_name", facts.surety_name, extraction.surety_name),
        FieldPair("bond", "bond_principal", facts.bond_principal, extraction.bond_principal),
        FieldPair("license", "license_number", facts.license_number, extraction.license_number),
        FieldPair("license", "license_class", facts.license_class, extraction.license_class),
        FieldPair("sbe", "sbe_pct", facts.sbe_pct, extraction.sbe_pct),
        FieldPair("sbe", "gfe_docs_present", facts.gfe_docs_present, extraction.gfe_docs_present),
        FieldPair("affidavit", "affidavit_signed", facts.affidavit_signed, extraction.affidavit_signed),
        FieldPair("affidavit", "notary_present", facts.notary_present, extraction.notary_present),
        FieldPair("validity", "validity_days", facts.validity_days, extraction.validity_days),
        *_line_item_pairs(facts.line_items, extraction.line_items),
        *_subcontractor_pairs(facts.subcontractors, extraction.subcontractors),
        *_addenda_pairs(facts.addenda_refs, extraction.addenda_refs),
    ]


def _as_written_pairs(label: PacketLabel, pairs: list[FieldPair]) -> list[FieldPair]:
    """The gold fields a seeded arithmetic or words-vs-figures defect corrupted, found by the defect's own quote."""
    affected = []
    for defect in label.injected:
        part = AS_WRITTEN_DEFECT_FIELDS.get(defect.defect_class)
        if part is None:
            continue
        literal = comparable_value(defect.literal_text)
        matches = [
            pair
            for pair in pairs
            if pair.part == part
            and pair.gold is not None
            and pair.gold.page == defect.page
            and comparable_value(pair.gold.quote) == literal
        ]
        if not matches:
            raise ValueError(f"{label.packet_id}: {defect.defect_class} on page {defect.page} matches no gold {part}")
        affected += matches
    return affected


@dataclass
class ExtractionGrades:
    field_exact: Tally = field(default_factory=Tally)
    field_exact_by_group: dict[str, Tally] = field(default_factory=lambda: {group: Tally() for group in FIELD_GROUPS})
    as_written_fidelity: Tally = field(default_factory=Tally)
    citation_page_match: Tally = field(default_factory=Tally)
    citation_verified: Tally = field(default_factory=Tally)
    qualification_precision: Tally = field(default_factory=Tally)
    qualification_recall: Tally = field(default_factory=Tally)
    hard_negative_false_positives: int = 0

    def metrics(self) -> dict[str, Proportion]:
        return {
            "field_exact": self.field_exact.proportion(),
            **{f"field_exact_{group}": tally.proportion() for group, tally in self.field_exact_by_group.items()},
            "as_written_fidelity": self.as_written_fidelity.proportion(),
            "citation_page_match": self.citation_page_match.proportion(),
            "citation_verified": self.citation_verified.proportion(),
            "qualification_precision": self.qualification_precision.proportion(),
            "qualification_recall": self.qualification_recall.proportion(),
        }


def _overlaps(predicted: Citation, gold: GoldCitation) -> bool:
    return (
        predicted.page == gold.page and predicted.line_start <= gold.line_end and gold.line_start <= predicted.line_end
    )


def _matched_qualifications(facts: GoldExtraction, extraction: Extraction, verified: list[bool]) -> int:
    """One-to-one: a verified prediction matches an unclaimed gold item of its category whose lines it overlaps.

    shortcut: greedy in prediction order, so one span overlapping two same-category gold items can claim the wrong
    one; switch to bipartite matching if a recorded config emits such spans.
    """
    unclaimed = list(facts.qualifications)
    matched = 0
    for item, is_verified in zip(extraction.qualifications, verified, strict=True):
        partner = next(
            (
                gold
                for gold in unclaimed
                if is_verified and gold.category == item.category and _overlaps(item.citation, gold.citation)
            ),
            None,
        )
        if partner is not None:
            unclaimed.remove(partner)
            matched += 1
    return matched


def grade_extraction(grades: ExtractionGrades, label: PacketLabel, extraction: Extraction, packet: Packet) -> None:
    """Adds one reviewed packet, every citation checked against that packet's text."""
    facts = label.facts
    checked = verify_citations(extraction, packet, enabled=True)
    pairs = field_pairs(facts, checked)
    for pair in pairs:
        matched = field_matches(pair)
        grades.field_exact.add(matched)
        grades.field_exact_by_group[pair.group].add(matched)
        gold, extracted = pair.gold, pair.extracted
        # Every claimed field counts here, verified or not, so the page check does not depend on verification either.
        if gold is None or gold.value_as_written is None or extracted is None or extracted.status == "NOT_FOUND":
            continue
        cited_page = extracted.citation.page if extracted.citation else None
        grades.citation_page_match.add(cited_page == gold.page)
    for pair in _as_written_pairs(label, pairs):
        grades.as_written_fidelity.add(field_matches(pair))

    for text_field in text_fields(checked):
        if text_field.status != "NOT_FOUND":
            grades.citation_verified.add(text_field.status == "FOUND")
    verified = [qualification_is_verified(item, packet) for item in extraction.qualifications]
    for is_verified in verified:
        grades.citation_verified.add(is_verified)

    matched_qualifications = _matched_qualifications(facts, extraction, verified)
    grades.qualification_precision.add_counts(matched_qualifications, len(extraction.qualifications))
    grades.qualification_recall.add_counts(matched_qualifications, len(facts.qualifications))
    grades.hard_negative_false_positives += sum(
        any(
            negative.page == item.citation.page and item.citation.line_start <= negative.line <= item.citation.line_end
            for negative in facts.hard_negatives
        )
        for item in extraction.qualifications
    )
