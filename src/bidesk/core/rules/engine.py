"""Rules R02 to R14 for one reviewed packet (contracts.md section 6). Pure code: no model prose, no model calls."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import partial

from bidesk.contracts.extraction import Citation, Extraction, LineItem
from bidesk.contracts.packet import Packet, Solicitation
from bidesk.contracts.results import RuleResult
from bidesk.contracts.rules import RULE_IDS, LicenseRegistry, RegistryUnavailable, Rulebook, SuretySnapshot
from bidesk.core.citations import cited_lines, qualification_is_verified
from bidesk.core.parsers import (
    format_cents,
    format_percent,
    is_signed_line,
    is_unnamed_subcontractor,
    levenshtein,
    normalize_name,
    parse_addenda_ref,
    parse_bond,
    parse_days,
    parse_license_number,
    parse_money_cents,
    parse_percent,
    parse_words_cents,
)
from bidesk.core.rulebook import surety_snapshot_for
from bidesk.core.rules.evidence import (
    Found,
    Missing,
    Unverified,
    as_written,
    citations,
    read_field,
)
from bidesk.core.rules.results import ResultFactory


@dataclass(frozen=True)
class Registers:
    surety_snapshots: list[SuretySnapshot]
    licenses: LicenseRegistry


@dataclass(frozen=True)
class PacketEvaluation:
    results: list[RuleResult]
    as_read_total_cents: int | None
    corrected_total_cents: int | None


def evaluate_packet(
    packet: Packet, extraction: Extraction, solicitation: Solicitation, registers: Registers, rulebook: Rulebook
) -> PacketEvaluation:
    if extraction.packet_id != packet.packet_id:
        raise ValueError(f"extraction {extraction.packet_id} does not belong to packet {packet.packet_id}")
    factory = ResultFactory(rulebook)
    opening_date = solicitation.bid_opening.date()
    line_items = keyed_line_items(extraction.line_items)
    present_items = present_item_numbers(line_items)
    completeness = check_completeness(packet, present_items, solicitation, factory)
    complete = all(result.outcome == "PASS" for result in completeness)
    arithmetic, as_read_total, corrected_total = check_arithmetic(
        extraction, line_items, solicitation, complete, factory
    )
    results = [
        *check_security(extraction, rulebook, corrected_total, factory),
        *check_surety(extraction, registers, rulebook, opening_date, factory),
        *check_principal(packet, extraction, factory),
        *check_addenda(packet, extraction, line_items, present_items, solicitation, factory),
        *check_license(extraction, solicitation, registers, opening_date, factory),
        *check_small_business(extraction, solicitation, factory),
        *check_affidavit(extraction, factory),
        *check_subcontractors(extraction, rulebook, corrected_total, factory),
        *check_validity(extraction, solicitation, factory),
        *arithmetic,
        *check_qualifications(packet, extraction, factory),
        *completeness,
        *check_insurance(extraction, factory),
    ]
    return PacketEvaluation(
        results=_in_rule_order_without_duplicates(results),
        as_read_total_cents=as_read_total,
        corrected_total_cents=corrected_total,
    )


def _in_rule_order_without_duplicates(results: list[RuleResult]) -> list[RuleResult]:
    """A repeated qualification would otherwise yield two findings with one finding id."""
    unique: dict[tuple[str, str, str | None], RuleResult] = {}
    for result in sorted(results, key=lambda result: RULE_IDS.index(result.rule_id)):
        unique.setdefault((result.rule_id, result.reason_code, result.subject), result)
    return list(unique.values())


def check_security(
    extraction: Extraction, rulebook: Rulebook, corrected_total: int | None, factory: ResultFactory
) -> list[RuleResult]:
    required = format_percent(rulebook.bid_security_pct)
    evidence = citations(extraction.bond_amount)
    bond = read_field(extraction.bond_amount, parse_bond)
    if isinstance(bond, Missing):
        return [factory.result("SECURITY_MISSING", evidence=evidence, required=required)]
    if isinstance(bond, Unverified):
        return [factory.result("SECURITY_UNVERIFIED", evidence=evidence, problem=bond.problem)]
    percent, bond_cents = bond.value.percent, bond.value.cents
    if percent is not None:
        code = "SECURITY_SUFFICIENT" if percent >= rulebook.bid_security_pct else "SECURITY_INSUFFICIENT"
        return [
            factory.result(
                code, evidence=evidence, required=required, percent=format_percent(percent), bond=None, total=None
            )
        ]
    if bond_cents is None:
        raise ValueError("a parsed bond holds neither a percentage nor an amount")
    if corrected_total is None:
        return [
            factory.result("SECURITY_BASE_UNKNOWN", evidence=evidence, required=required, bond=format_cents(bond_cents))
        ]
    sufficient = Decimal(bond_cents * 100) >= rulebook.bid_security_pct * corrected_total
    return [
        factory.result(
            "SECURITY_SUFFICIENT" if sufficient else "SECURITY_INSUFFICIENT",
            evidence=evidence,
            required=required,
            percent=None,
            bond=format_cents(bond_cents),
            total=format_cents(corrected_total),
        )
    ]


def check_surety(
    extraction: Extraction, registers: Registers, rulebook: Rulebook, opening_date: date, factory: ResultFactory
) -> list[RuleResult]:
    evidence = citations(extraction.surety_name)
    surety = read_field(extraction.surety_name, as_written)
    if isinstance(surety, Missing):
        return [factory.result("SURETY_MISSING", evidence=evidence)]
    if isinstance(surety, Unverified):
        return [factory.result("SURETY_UNVERIFIED", evidence=evidence, problem=surety.problem)]
    snapshot = surety_snapshot_for(registers.surety_snapshots, opening_date)
    register_date = snapshot.effective_from.isoformat()
    written = normalize_name(surety.value)
    if any(normalize_name(name) == written for name in snapshot.names):
        return [
            factory.result("SURETY_ON_REGISTER", evidence=evidence, surety=surety.value, register_date=register_date)
        ]
    if snapshot.names:
        closest = min(snapshot.names, key=lambda name: levenshtein(written, normalize_name(name)))
        distance = levenshtein(written, normalize_name(closest))
        if distance <= rulebook.surety_near_match_max_distance:
            return [
                factory.result(
                    "SURETY_NEAR_MATCH",
                    evidence=evidence,
                    surety=surety.value,
                    register_name=closest,
                    distance=str(distance),
                    register_date=register_date,
                )
            ]
    return [
        factory.result(
            "SURETY_NOT_ON_REGISTER",
            evidence=evidence,
            surety=surety.value,
            register_date=register_date,
            max_distance=str(rulebook.surety_near_match_max_distance),
        )
    ]


def check_principal(packet: Packet, extraction: Extraction, factory: ResultFactory) -> list[RuleResult]:
    evidence = citations(extraction.bond_principal)
    principal = read_field(extraction.bond_principal, as_written)
    if isinstance(principal, Missing):
        return [factory.result("PRINCIPAL_MISSING", evidence=evidence, bidder=packet.bidder_name)]
    if isinstance(principal, Unverified):
        return [factory.result("PRINCIPAL_UNVERIFIED", evidence=evidence, problem=principal.problem)]
    matches = normalize_name(principal.value) == normalize_name(packet.bidder_name)
    return [
        factory.result(
            "PRINCIPAL_MATCHES" if matches else "PRINCIPAL_MISMATCH",
            evidence=evidence,
            principal=principal.value,
            bidder=packet.bidder_name,
        )
    ]


def keyed_line_items(items: list[LineItem]) -> dict[str, list[LineItem]]:
    """Every row of each item_no, item numbers in first-printed order. R05, R11 and R13 read this one keyed set."""
    keyed: dict[str, list[LineItem]] = {}
    for item in items:
        keyed.setdefault(item.item_no, []).append(item)
    return keyed


def present_item_numbers(line_items: dict[str, list[LineItem]]) -> set[str]:
    """Items with a row that has a verified quantity, unit price or extension (R05 and R13): a row with none is no
    evidence that the item was priced."""
    return {
        item_no
        for item_no, rows in line_items.items()
        if any(field.status == "FOUND" for row in rows for field in (row.quantity, row.unit_price, row.extension))
    }


def _line_item_citations(items: list[LineItem]) -> list[Citation]:
    return [citation for item in items for citation in citations(item.unit_price, item.extension)]


def check_addenda(
    packet: Packet,
    extraction: Extraction,
    line_items: dict[str, list[LineItem]],
    present_items: set[str],
    solicitation: Solicitation,
    factory: ResultFactory,
) -> list[RuleResult]:
    acknowledging: dict[int, list[Citation]] = {}
    unverified_evidence: list[Citation] = []
    any_unverified = False
    for reference in extraction.addenda_refs:
        printed = cited_lines(reference.citation, packet) if reference.citation is not None else None
        reading = read_field(
            reference, partial(parse_addenda_ref, addenda=solicitation.addenda, cited_lines=printed or [])
        )
        if isinstance(reading, Unverified):
            any_unverified = True
            unverified_evidence.extend(citations(reference))
        elif isinstance(reading, Found):
            for acknowledged_number in reading.value:
                acknowledging.setdefault(acknowledged_number, []).extend(citations(reference))
    results = []
    for addendum in sorted(solicitation.addenda, key=lambda addendum: addendum.number):
        subject = f"A{addendum.number}"
        number = str(addendum.number)
        if addendum.number in acknowledging:
            results.append(
                factory.result(
                    "ADDENDUM_ACKNOWLEDGED", subject=subject, evidence=acknowledging[addendum.number], number=number
                )
            )
        elif any_unverified:
            results.append(
                factory.result("ADDENDUM_REF_UNVERIFIED", subject=subject, evidence=unverified_evidence, number=number)
            )
        elif addendum.adds_items and all(item_no in present_items for item_no in addendum.adds_items):
            results.append(
                factory.result(
                    "ADDENDUM_IMPLICITLY_ACKNOWLEDGED",
                    subject=subject,
                    evidence=_line_item_citations(
                        [row for item_no in addendum.adds_items for row in line_items[item_no]]
                    ),
                    number=number,
                    items=", ".join(addendum.adds_items),
                )
            )
        else:
            code = (
                "PRICE_ADDENDUM_UNACKNOWLEDGED" if addendum.price_affecting else "CLARIFICATION_ADDENDUM_UNACKNOWLEDGED"
            )
            results.append(factory.result(code, subject=subject, number=number, issued=addendum.issued.isoformat()))
    return results


def check_license(
    extraction: Extraction,
    solicitation: Solicitation,
    registers: Registers,
    opening_date: date,
    factory: ResultFactory,
) -> list[RuleResult]:
    evidence = citations(extraction.license_number)
    license_number = read_field(extraction.license_number, parse_license_number)
    if isinstance(license_number, Missing):
        return [factory.result("LICENSE_MISSING", evidence=evidence)]
    if isinstance(license_number, Unverified):
        return [factory.result("LICENSE_UNVERIFIED", evidence=evidence, problem=license_number.problem)]
    facts = {"number": license_number.value, "opening": opening_date.isoformat()}
    try:
        status = registers.licenses.status(license_number.value, opening_date)
    except RegistryUnavailable:
        return [factory.result("REGISTRY_UNAVAILABLE", evidence=evidence, **facts)]
    if status is None:
        return [factory.result("LICENSE_NOT_IN_REGISTRY", evidence=evidence, **facts)]
    if status.status != "ACTIVE":
        return [factory.result("LICENSE_EXPIRED_AT_OPENING", evidence=evidence, status=status.status, **facts)]
    if status.license_class != solicitation.license_class:
        return [
            factory.result(
                "LICENSE_CLASS_MISMATCH",
                evidence=evidence,
                registry_class=status.license_class,
                required_class=solicitation.license_class,
                **facts,
            )
        ]
    return [factory.result("LICENSE_VALID", evidence=evidence, registry_class=status.license_class, **facts)]


def check_small_business(
    extraction: Extraction, solicitation: Solicitation, factory: ResultFactory
) -> list[RuleResult]:
    goal = format_percent(solicitation.sbe_goal_pct)
    participation = read_field(extraction.sbe_pct, parse_percent)
    if isinstance(participation, Missing):
        return [factory.result("SBE_FORM_MISSING", goal=goal)]
    if isinstance(participation, Unverified):
        return [
            factory.result(
                "SBE_UNVERIFIED",
                evidence=citations(extraction.sbe_pct),
                what="SBE participation percentage",
                problem=participation.problem,
            )
        ]
    facts = {"percent": format_percent(participation.value), "goal": goal}
    if participation.value >= solicitation.sbe_goal_pct:
        return [factory.result("SBE_GOAL_MET", evidence=citations(extraction.sbe_pct), **facts)]
    evidence = citations(extraction.sbe_pct, extraction.gfe_docs_present)
    good_faith = read_field(extraction.gfe_docs_present, as_written)
    if isinstance(good_faith, Unverified):
        return [
            factory.result(
                "SBE_UNVERIFIED",
                evidence=evidence,
                what="good-faith-effort documentation heading",
                problem=good_faith.problem,
            )
        ]
    code = "SBE_GFE_SUBMITTED" if isinstance(good_faith, Found) else "SBE_BELOW_GOAL_NO_GFE"
    return [factory.result(code, evidence=evidence, **facts)]


def check_affidavit(extraction: Extraction, factory: ResultFactory) -> list[RuleResult]:
    evidence = citations(extraction.affidavit_signed, extraction.notary_present)
    signature = read_field(extraction.affidavit_signed, is_signed_line)
    notary = read_field(extraction.notary_present, is_signed_line)
    if isinstance(signature, Missing):
        return [factory.result("AFFIDAVIT_MISSING", evidence=evidence)]
    if isinstance(signature, Unverified):
        return [
            factory.result("AFFIDAVIT_UNVERIFIED", evidence=evidence, what="signature line", problem=signature.problem)
        ]
    if isinstance(notary, Unverified):
        return [factory.result("AFFIDAVIT_UNVERIFIED", evidence=evidence, what="notary line", problem=notary.problem)]
    if not signature.value:
        return [factory.result("AFFIDAVIT_UNSIGNED", evidence=evidence)]
    if isinstance(notary, Missing) or not notary.value:
        return [factory.result("NOTARY_BLOCK_BLANK", evidence=evidence)]
    return [factory.result("AFFIDAVIT_COMPLETE", evidence=evidence)]


def check_subcontractors(
    extraction: Extraction, rulebook: Rulebook, corrected_total: int | None, factory: ResultFactory
) -> list[RuleResult]:
    threshold = (
        None
        if corrected_total is None
        else min(
            rulebook.subcontractor_listing_threshold_pct * corrected_total / 100,
            Decimal(rulebook.subcontractor_listing_threshold_cents),
        )
    )
    results = []
    for index, entry in enumerate(extraction.subcontractors, 1):
        subject = f"S{index}"
        evidence = citations(entry.name, entry.amount)
        name = read_field(entry.name, as_written)
        amount = read_field(entry.amount, parse_money_cents)
        unverified = next((reading for reading in (name, amount) if isinstance(reading, Unverified)), None)
        if unverified is not None:
            results.append(
                factory.result(
                    "SUBCONTRACTOR_UNVERIFIED",
                    subject=subject,
                    evidence=evidence,
                    index=subject,
                    problem=unverified.problem,
                )
            )
        elif isinstance(name, Found) and not is_unnamed_subcontractor(name.value):
            continue
        elif isinstance(amount, Missing):
            results.append(
                factory.result(
                    "SUBCONTRACTOR_UNVERIFIED",
                    subject=subject,
                    evidence=evidence,
                    index=subject,
                    problem="it is not named and no amount is stated to compare with the listing threshold",
                )
            )
        elif threshold is None:
            results.append(
                factory.result("SUB_THRESHOLD_BASE_UNKNOWN", subject=subject, evidence=evidence, index=subject)
            )
        elif isinstance(amount, Found) and Decimal(amount.value) > threshold:
            results.append(
                factory.result(
                    "SUBCONTRACTOR_NOT_NAMED",
                    subject=subject,
                    evidence=evidence,
                    index=subject,
                    amount=format_cents(amount.value),
                    threshold=format_cents(threshold),
                )
            )
    if results:
        return results
    return [
        factory.result(
            "SUBCONTRACTORS_LISTED",
            count=str(len(extraction.subcontractors)),
            threshold=None if threshold is None else format_cents(threshold),
        )
    ]


def check_validity(extraction: Extraction, solicitation: Solicitation, factory: ResultFactory) -> list[RuleResult]:
    required = str(solicitation.validity_days_required)
    evidence = citations(extraction.validity_days)
    days = read_field(extraction.validity_days, parse_days)
    if isinstance(days, Missing):
        return [factory.result("VALIDITY_NOT_STATED", evidence=evidence, required=required)]
    if isinstance(days, Unverified):
        return [factory.result("VALIDITY_UNVERIFIED", evidence=evidence, problem=days.problem)]
    code = "VALIDITY_SUFFICIENT" if days.value >= solicitation.validity_days_required else "VALIDITY_SHORT"
    return [factory.result(code, evidence=evidence, days=str(days.value), required=required)]


def corrected_extension_cents(quantity: Decimal, unit_price_cents: int) -> int:
    return int((quantity * unit_price_cents).to_integral_value(rounding=ROUND_HALF_UP))


def _verified_prices(rows: list[LineItem]) -> list[tuple[int, int]] | None:
    """Each row's unit price and extension in cents, or None when any row's price or extension is not verified."""
    prices: list[tuple[int, int]] = []
    for row in rows:
        unit_price = read_field(row.unit_price, parse_money_cents)
        extension = read_field(row.extension, parse_money_cents)
        if not isinstance(unit_price, Found) or not isinstance(extension, Found):
            return None
        prices.append((unit_price.value, extension.value))
    return prices


def check_arithmetic(
    extraction: Extraction,
    line_items: dict[str, list[LineItem]],
    solicitation: Solicitation,
    complete: bool,
    factory: ResultFactory,
) -> tuple[list[RuleResult], int | None, int | None]:
    """Returns the R11 results, the as-read total and the corrected total.

    Duplicate rows of one item count once when they agree on the parsed unit price and extension; rows that disagree
    leave the corrected total unknown.
    """
    figures = read_field(extraction.total_figures, parse_money_cents)
    as_read_total = figures.value if isinstance(figures, Found) else None
    if not complete:
        return [factory.result("ARITHMETIC_NOT_COMPUTED")], as_read_total, None
    quantities = {item.item_no: item.quantity for item in solicitation.schedule}
    unverified_items: list[str] = []
    conflicting_items: list[str] = []
    unusable_rows: list[LineItem] = []
    corrections: list[RuleResult] = []
    corrected_total = 0
    for item_no, rows in line_items.items():
        if item_no not in quantities:
            continue
        prices = _verified_prices(rows)
        if prices is None:
            unverified_items.append(item_no)
            unusable_rows.extend(rows)
            continue
        if len(set(prices)) > 1:
            conflicting_items.append(item_no)
            unusable_rows.extend(rows)
            continue
        unit_price, written = prices[0]
        corrected = corrected_extension_cents(quantities[item_no], unit_price)
        corrected_total += corrected
        if corrected != written:
            corrections.append(
                factory.result(
                    "EXTENSION_CORRECTED",
                    subject=item_no,
                    evidence=_line_item_citations(rows),
                    item=item_no,
                    quantity=f"{quantities[item_no]:f}",
                    unit_price=format_cents(unit_price),
                    corrected=format_cents(corrected),
                    written=format_cents(written),
                )
            )
    if unusable_rows:
        unverified = factory.result(
            "ARITHMETIC_UNVERIFIED",
            evidence=_line_item_citations(unusable_rows),
            items=", ".join(unverified_items) or None,
            duplicated=", ".join(conflicting_items) or None,
        )
        return [unverified], as_read_total, None
    words = read_field(extraction.total_words, parse_words_cents)
    total = format_cents(corrected_total)
    results = corrections
    if isinstance(words, Found) and isinstance(figures, Found) and words.value != figures.value:
        results.append(
            factory.result(
                "WORDS_FIGURES_DISAGREE",
                evidence=citations(extraction.total_words, extraction.total_figures),
                words=format_cents(words.value),
                figures=format_cents(figures.value),
            )
        )
    stated, basis, stated_field = (
        (words, "total in words", extraction.total_words)
        if isinstance(words, Found)
        else (figures, "total in figures", extraction.total_figures)
    )
    if not isinstance(stated, Found):
        results.append(
            factory.result(
                "ARITHMETIC_UNVERIFIED",
                evidence=citations(extraction.total_words, extraction.total_figures),
                items=None,
                duplicated=None,
            )
        )
        return results, as_read_total, None
    if stated.value != corrected_total:
        results.append(
            factory.result(
                "TOTAL_CORRECTED",
                evidence=citations(stated_field),
                stated=format_cents(stated.value),
                basis=basis,
                total=total,
            )
        )
    if not results:
        results.append(factory.result("ARITHMETIC_CONSISTENT", evidence=citations(extraction.total_words), total=total))
    return results, as_read_total, corrected_total


def check_qualifications(packet: Packet, extraction: Extraction, factory: ResultFactory) -> list[RuleResult]:
    """Qualifications carry no status, so each citation is verified here against the packet."""
    results = []
    for qualification in extraction.qualifications:
        citation = qualification.citation
        verified = qualification_is_verified(qualification, packet)
        results.append(
            factory.result(
                f"QUALIFICATION_{qualification.category.upper()}" if verified else "QUALIFICATION_UNVERIFIED",
                subject=f"p{citation.page:02d}l{citation.line_start:02d}",
                evidence=[citation],
                page=str(citation.page),
                line=str(citation.line_start),
                category=qualification.category.replace("_", " "),
            )
        )
    return results or [factory.result("NO_QUALIFICATIONS")]


def check_completeness(
    packet: Packet, present_items: set[str], solicitation: Solicitation, factory: ResultFactory
) -> list[RuleResult]:
    results = [
        factory.result(
            "PAGE_UNREADABLE",
            subject=f"p{page.page:02d}",
            evidence=[
                Citation(page=page.page, line_start=line.line, line_end=line.line, quote=line.text)
                for line in page.lines[:1]
            ],
            page=str(page.page),
        )
        for page in packet.pages
        if page.status == "UNREADABLE"
    ]
    base_items = [item.item_no for item in solicitation.schedule if item.added_by_addendum is None]
    missing = [item_no for item_no in base_items if item_no not in present_items]
    if missing:
        results.append(factory.result("SCHEDULE_INCOMPLETE", items=", ".join(missing)))
    return results or [factory.result("SCHEDULE_COMPLETE", count=str(len(base_items)))]


def check_insurance(extraction: Extraction, factory: ResultFactory) -> list[RuleResult]:
    pages = [entry.page for entry in extraction.page_map if entry.page_type == "insurance_certificate"]
    if pages:
        return [factory.result("INSURANCE_NOTED", pages=", ".join(str(page) for page in pages))]
    return [factory.result("INSURANCE_NOT_PROVIDED")]
