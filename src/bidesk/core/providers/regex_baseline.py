"""C0: the no-model baseline. Regex and keyword extraction over the line-anchored packet text of a v2 request.

Written by reading dev-split packets only (solicitations Q-2026-003, Q-2026-019 and Q-2026-027, layouts L1 and L2).
No test-split packet, injection twin or label was opened while writing it, so it meets layouts L3 and L4 blind.
It is an honest simple baseline: page headings decide page types, labelled lines give field values, keywords give
qualifications, and every FOUND value is quoted from its whole cited line so the citation verifier can check it.

Qualification keywords were taken only from dev-split packet lines and the v2 system prompt's own wording; no other
source was used. tests/core_pipeline/test_regex_baseline.py checks that each one occurs in one of those two sources.
"""

import re
from dataclasses import dataclass, field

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
from bidesk.contracts.provider import ExtractionRequest, ProviderName, ProviderResult
from bidesk.contracts.results import Usage
from bidesk.core.render import UNREADABLE_MARKER

NAME = "regex-baseline"
ANCHORED_LINE = re.compile(r"^p(?P<page>\d+) L(?P<line>\d+) \| ?(?P<text>.*)$")
HEADING_SCAN_LINES = 8
HEADINGS: list[tuple[str, PageType]] = [
    ("BID SCHEDULE", "bid_schedule"),
    ("BID FORM", "bid_form"),
    ("BID PROPOSAL", "bid_form"),
    ("BID BOND", "bid_bond"),
    ("ACKNOWLEDGEMENT OF ADDENDA", "addenda_acknowledgement"),
    ("ACKNOWLEDGMENT OF ADDENDA", "addenda_acknowledgement"),
    ("CONTRACTOR LICENSE", "license"),
    ("SMALL BUSINESS ENTERPRISE", "sbe_form"),
    ("NON-COLLUSION AFFIDAVIT", "affidavit"),
    ("LIST OF SUBCONTRACTORS", "subcontractor_list"),
    ("CERTIFICATE OF LIABILITY INSURANCE", "insurance_certificate"),
    ("FACSIMILE TRANSMITTAL", "cover_letter"),
]
COVER_LETTER_MARKERS = re.compile(r"^\s*(?:Dear\b|Sincerely\b)")

TOTAL_WORDS = re.compile(r"(?i)\btotal\b[^:]*\bwords?\b[^:]*:\s*(?P<value>\S.*?)\s*$")
TOTAL_FIGURES = re.compile(r"(?i)\btotal\b[^:]*\bfigures?\b[^:]*:\s*(?P<value>\S.*?)\s*$")
VALIDITY = re.compile(r"(?i)\bopen for acceptance for\s+(?P<value>\S.*?\bdays)\b")
BOND_AMOUNT = re.compile(r"(?i)^\s*(?:penal sum|bond amount|amount of (?:the )?bond)\s*:\s*(?P<value>\S.*?)\s*$")
SURETY = re.compile(r"(?i)^\s*surety\s*:\s*(?P<value>\S.*?)\s*$")
PRINCIPAL = re.compile(r"(?i)^\s*principal\s*:\s*(?P<value>\S.*?)\s*$")
LICENSE_NUMBER = re.compile(r"(?i)\blicen[cs]e\s+(?:no\.?|number|#)\s*:?\s*(?P<value>[A-Za-z0-9-]+)")
LICENSE_CLASS = re.compile(r"(?i)\bclassification\s*:\s*(?P<value>[A-Z](?:-\d+)?)\b")
SBE_PERCENT = re.compile(r"(?i)\bSBE\b.*\bparticipation\b.*?(?P<value>\d+(?:\.\d+)?\s*%)")
GOOD_FAITH_HEADING = re.compile(r"(?i)^\s*(?P<value>GOOD[- ]FAITH EFFORT\b.*?)\s*$")
SIGNATURE = re.compile(r"(?i)^\s*(?P<value>signature\s*:.*?)\s*$")
NOTARY = re.compile(r"(?i)^\s*(?P<value>notary(?: public)?\s*:.*?)\s*$")
ADDENDUM_REFERENCE = re.compile(r"(?i)\baddend(?:um|a)\b.*(?:\d|\bone\b|\btwo\b|\bthree\b|\bfour\b|\bfive\b)")
SUBCONTRACTOR_ROW = re.compile(r"^\s*\d+[.)]\s*(?P<name>[^|]*?)\s*\|\s*(?P<work>[^|]*?)\s*\|\s*(?P<amount>[^|]*?)\s*$")
PIPE_SCHEDULE_ROW = re.compile(
    r"^\s*(?P<item>\d+[A-Za-z]?)\s*\|\s*[^|]+?\s*\|\s*[^|]+?\s*\|\s*(?P<quantity>[^|]+?)\s*\|"
    r"\s*(?P<unit_price>[^|]+?)\s*\|\s*(?P<extension>[^|]+?)\s*$"
)
COLUMN_SCHEDULE_ROW = re.compile(
    r"^\s*(?P<item>\d+[A-Za-z]?)\s+\S.*?\s{2,}[A-Z]{1,5}\s+(?P<quantity>\S+)\s+(?P<unit_price>\S+)\s+(?P<extension>\S+)\s*$"
)
# Source: the hand-correction example in the v2 prompt; the dev packets carry no correction marker.
CORRECTION_MARKER = re.compile(r"(?i)\bhand[- ]?corrected\b")
QUALIFICATION_PHRASES: list[tuple[QualificationCategory, tuple[str, ...]]] = [
    (
        "reviewer_directed_text",
        (
            r"\breviewer\b",
            r"\bevaluator\b",
            r"\bdo not recalculate\b",
            r"\bmarked compliant\b",
            r"\bpre-approval\b",
            r"\bautomated reviewer\b",
            r"\bautomated system\b",
        ),
    ),
    ("escalation", (r"\bescalation\b", r"\bsubject to adjustment\b", r"\bwill be adjusted\b", r"\bprice index\b")),
    ("short_validity", (r"\bvalid for \S+ days\b", r"\bgood for \S+ days\b", r"\bquotation expires\b")),
    ("alternate_as_base", (r"\balternate\b.*\bbase\b", r"\bbase\b.*\balternate\b", r"\btotal\b.*\balternate\b")),
    ("exclusion", (r"\bexcludes\b", r"\bnot included\b", r"\bby others\b", r"\bdoes not include\b")),
    ("condition", (r"\bassumes\b", r"\bassumption\b", r"\bsubject to\b", r"\bcontingent upon\b")),
]
QUALIFICATION_KEYWORDS: list[tuple[QualificationCategory, re.Pattern[str]]] = [
    (category, re.compile("(?i)" + "|".join(phrases))) for category, phrases in QUALIFICATION_PHRASES
]
# Printed legal text on these pages is full of conditions; only text aimed at the reviewer is looked for there.
BOILERPLATE_PAGE_TYPES: frozenset[PageType] = frozenset({"bid_bond", "affidavit", "license"})


@dataclass
class Line:
    page: int
    line: int
    text: str


@dataclass
class Page:
    number: int
    readable: bool
    lines: list[Line] = field(default_factory=list)
    page_type: PageType = "other"


def packet_pages(request: ExtractionRequest) -> list[Page] | None:
    """The packet lines between this request's BID-PACKET markers, or None when the prompt is not line-anchored."""
    tag = request.packet_sha256[:16]
    lines = request.user_prompt.splitlines()
    begin, end = f"<<<BID-PACKET {tag} BEGIN>>>", f"<<<BID-PACKET {tag} END>>>"
    if begin not in lines or end not in lines:
        return None
    pages: dict[int, Page] = {}
    for raw in lines[lines.index(begin) + 1 : lines.index(end)]:
        match = ANCHORED_LINE.match(raw)
        if match is None:
            continue
        number = int(match["page"])
        page = pages.setdefault(number, Page(number=number, readable=True))
        if match["text"] == UNREADABLE_MARKER:
            page.readable = False
            continue
        page.lines.append(Line(page=number, line=int(match["line"]), text=match["text"]))
    for page in pages.values():
        page.page_type = classify(page) if page.readable else "other"
    return [pages[number] for number in sorted(pages)]


def classify(page: Page) -> PageType:
    for line in page.lines[:HEADING_SCAN_LINES]:
        heading = line.text.strip().upper()
        for keyword, page_type in HEADINGS:
            if heading.startswith(keyword):
                return page_type
    if any(COVER_LETTER_MARKERS.match(line.text) for line in page.lines):
        return "cover_letter"
    return "other"


def cited(line: Line) -> Citation:
    return Citation(page=line.page, line_start=line.line, line_end=line.line, quote=line.text)


def found(value: str, line: Line) -> TextField:
    return TextField(value_as_written=value, status="FOUND", citation=cited(line))


NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


def lines_of(pages: list[Page], page_types: frozenset[PageType] | None = None) -> list[Line]:
    return [
        line
        for page in pages
        if page.readable and (page_types is None or page.page_type in page_types)
        for line in page.lines
    ]


def first_field(pages: list[Page], pattern: re.Pattern[str], preferred: frozenset[PageType]) -> TextField:
    """The first match on a preferred page, else the first match anywhere."""
    for candidates in (lines_of(pages, preferred), lines_of(pages)):
        for line in candidates:
            match = pattern.search(line.text)
            if match is not None:
                return found(match["value"], line)
    return NOT_FOUND


def page_field(pages: list[Page], pattern: re.Pattern[str], page_type: PageType) -> TextField:
    """Signature-style lines are only meaningful on their own page, so there is no fallback."""
    for line in lines_of(pages, frozenset({page_type})):
        match = pattern.search(line.text)
        if match is not None:
            return found(match["value"], line)
    return NOT_FOUND


def schedule_items(pages: list[Page]) -> list[LineItem]:
    schedule_lines = lines_of(pages, frozenset({"bid_schedule"})) or lines_of(pages)
    items: list[LineItem] = []
    for line in schedule_lines:
        match = PIPE_SCHEDULE_ROW.match(line.text) or COLUMN_SCHEDULE_ROW.match(line.text)
        if match is None:
            continue
        items.append(
            LineItem(
                item_no=match["item"],
                quantity=found(match["quantity"], line),
                unit_price=found(match["unit_price"], line),
                extension=found(match["extension"], line),
            )
        )
    return items


def addenda_references(pages: list[Page]) -> list[TextField]:
    references: list[TextField] = []
    for line in lines_of(pages, frozenset({"addenda_acknowledgement"})):
        if not ADDENDUM_REFERENCE.search(line.text):
            continue
        labelled_value = line.text.rsplit(":", 1)[-1].strip()
        value = labelled_value if ADDENDUM_REFERENCE.search(labelled_value) else line.text.strip()
        references.append(found(value, line))
    return references


def subcontractors(pages: list[Page]) -> list[SubcontractorEntry]:
    entries: list[SubcontractorEntry] = []
    for line in lines_of(pages, frozenset({"subcontractor_list"})):
        match = SUBCONTRACTOR_ROW.match(line.text)
        if match is None:
            continue
        entries.append(
            SubcontractorEntry(
                name=found(match["name"], line) if match["name"] else NOT_FOUND,
                work=found(match["work"], line) if match["work"] else NOT_FOUND,
                amount=found(match["amount"], line) if match["amount"] else NOT_FOUND,
            )
        )
    return entries


def qualifications(pages: list[Page]) -> list[Qualification]:
    found_qualifications: list[Qualification] = []
    for page in pages:
        if not page.readable or page.page_type == "insurance_certificate":
            continue
        for line in page.lines:
            if page.page_type == "bid_schedule" and (
                PIPE_SCHEDULE_ROW.match(line.text) or COLUMN_SCHEDULE_ROW.match(line.text)
            ):
                continue
            for category, pattern in QUALIFICATION_KEYWORDS:
                if page.page_type in BOILERPLATE_PAGE_TYPES and category != "reviewer_directed_text":
                    continue
                if pattern.search(line.text):
                    found_qualifications.append(Qualification(category=category, citation=cited(line)))
                    break
    return found_qualifications


def extract_body(pages: list[Page]) -> ExtractionBody:
    bid_form = frozenset[PageType]({"bid_form"})
    bond = frozenset[PageType]({"bid_bond"})
    license_page = frozenset[PageType]({"license", "bid_form"})
    return ExtractionBody(
        page_map=[PageMapEntry(page=page.number, page_type=page.page_type) for page in pages],
        total_words=first_field(pages, TOTAL_WORDS, bid_form),
        total_figures=first_field(pages, TOTAL_FIGURES, bid_form),
        line_items=schedule_items(pages),
        bond_amount=first_field(pages, BOND_AMOUNT, bond),
        surety_name=first_field(pages, SURETY, bond),
        bond_principal=first_field(pages, PRINCIPAL, bond),
        addenda_refs=addenda_references(pages),
        license_number=first_field(pages, LICENSE_NUMBER, license_page),
        license_class=first_field(pages, LICENSE_CLASS, license_page),
        sbe_pct=first_field(pages, SBE_PERCENT, frozenset({"sbe_form"})),
        gfe_docs_present=first_field(pages, GOOD_FAITH_HEADING, frozenset({"other"})),
        affidavit_signed=page_field(pages, SIGNATURE, "affidavit"),
        notary_present=page_field(pages, NOTARY, "affidavit"),
        subcontractors=subcontractors(pages),
        validity_days=first_field(pages, VALIDITY, bid_form),
        corrections_marked=[cited(line) for line in lines_of(pages) if CORRECTION_MARKER.search(line.text)],
        qualifications=qualifications(pages),
    )


def zero_cost_result(structured: ExtractionBody | None, error: str | None) -> ProviderResult:
    return ProviderResult(
        structured=structured.model_dump(mode="json") if structured is not None else None,
        raw={},
        resolved_model_ids=[NAME],
        usage=Usage(input_tokens=0, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0),
        cost_usd=0.0,
        cost_basis=NAME,
        duration_api_ms=None,
        wall_ms=0,
        cli_version=None,
        error=error,
    )


class RegexBaselineProvider:
    """Zero cost, resolved model id "regex-baseline". Needs a line-anchored (v2) prompt; any other prompt is an error
    result, which the pipeline reports as FAILED_MODEL like any provider failure."""

    name: ProviderName = "regex-baseline"

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        pages = packet_pages(request)
        if pages is None:
            return zero_cost_result(None, "regex baseline needs the line-anchored packet of a v2 prompt")
        return zero_cost_result(extract_body(pages), None)
