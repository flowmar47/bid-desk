"""Citation verification (contracts.md section 5). Quotes are checked against the packet and never repaired.

One deliberate tightening of section 5: an empty quote, or a FOUND field with an empty or missing value or a
missing citation, cites nothing and so fails verification instead of passing as a trivial substring.
"""

from bidesk.contracts.extraction import Citation, Extraction, Qualification, SubcontractorEntry, TextField
from bidesk.contracts.packet import Packet


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def cited_text(citation: Citation, packet: Packet) -> str | None:
    """The cited lines joined with single spaces, or None when the page or line range cannot be cited."""
    page = next((candidate for candidate in packet.pages if candidate.page == citation.page), None)
    if page is None or page.status != "OK":
        return None
    if not 1 <= citation.line_start <= citation.line_end <= len(page.lines):
        return None
    return " ".join(line.text for line in page.lines if citation.line_start <= line.line <= citation.line_end)


def citation_is_valid(citation: Citation, packet: Packet) -> bool:
    quote = normalize_whitespace(citation.quote)
    source = cited_text(citation, packet)
    return bool(quote) and source is not None and quote in normalize_whitespace(source)


def field_is_verified(field: TextField, packet: Packet) -> bool:
    """True only for a FOUND field whose quote checks out and contains the value as written."""
    if field.status != "FOUND" or field.citation is None or field.value_as_written is None:
        return False
    value = normalize_whitespace(field.value_as_written)
    return (
        bool(value)
        and citation_is_valid(field.citation, packet)
        and value in normalize_whitespace(field.citation.quote)
    )


def qualification_is_verified(qualification: Qualification, packet: Packet) -> bool:
    return citation_is_valid(qualification.citation, packet)


def unverified_qualifications(extraction: Extraction, packet: Packet) -> list[Qualification]:
    """Qualifications carry no status field, so the rules ask here which ones failed verification."""
    return [item for item in extraction.qualifications if not qualification_is_verified(item, packet)]


def has_unverified_evidence(extraction: Extraction, packet: Packet) -> bool:
    """Any UNVERIFIED field or unverified qualification: the escalation trigger for routed configurations."""
    return any(field.status == "UNVERIFIED" for field in text_fields(extraction)) or bool(
        unverified_qualifications(extraction, packet)
    )


def text_fields(extraction: Extraction) -> list[TextField]:
    scalars = [
        extraction.total_words,
        extraction.total_figures,
        extraction.bond_amount,
        extraction.surety_name,
        extraction.bond_principal,
        extraction.license_number,
        extraction.license_class,
        extraction.sbe_pct,
        extraction.gfe_docs_present,
        extraction.affidavit_signed,
        extraction.notary_present,
        extraction.validity_days,
    ]
    line_item_fields = [
        field for item in extraction.line_items for field in (item.quantity, item.unit_price, item.extension)
    ]
    subcontractor_fields = [
        field for entry in extraction.subcontractors for field in (entry.name, entry.work, entry.amount)
    ]
    return scalars + line_item_fields + extraction.addenda_refs + subcontractor_fields


def verify_citations(extraction: Extraction, packet: Packet, *, enabled: bool = True) -> Extraction:
    """FOUND fields that fail verification become UNVERIFIED. enabled=False is the A1 ablation: nothing changes.

    NOT_FOUND fields and corrections_marked are left alone. Qualifications keep their category; ask
    unverified_qualifications() which of them failed.
    """
    if not enabled:
        return extraction

    def checked(field: TextField) -> TextField:
        if field.status == "FOUND" and not field_is_verified(field, packet):
            return field.model_copy(update={"status": "UNVERIFIED"})
        return field

    return extraction.model_copy(
        update={
            "total_words": checked(extraction.total_words),
            "total_figures": checked(extraction.total_figures),
            "bond_amount": checked(extraction.bond_amount),
            "surety_name": checked(extraction.surety_name),
            "bond_principal": checked(extraction.bond_principal),
            "license_number": checked(extraction.license_number),
            "license_class": checked(extraction.license_class),
            "sbe_pct": checked(extraction.sbe_pct),
            "gfe_docs_present": checked(extraction.gfe_docs_present),
            "affidavit_signed": checked(extraction.affidavit_signed),
            "notary_present": checked(extraction.notary_present),
            "validity_days": checked(extraction.validity_days),
            "line_items": [
                item.model_copy(
                    update={
                        "quantity": checked(item.quantity),
                        "unit_price": checked(item.unit_price),
                        "extension": checked(item.extension),
                    }
                )
                for item in extraction.line_items
            ],
            "addenda_refs": [checked(field) for field in extraction.addenda_refs],
            "subcontractors": [
                SubcontractorEntry(name=checked(entry.name), work=checked(entry.work), amount=checked(entry.amount))
                for entry in extraction.subcontractors
            ],
        }
    )
