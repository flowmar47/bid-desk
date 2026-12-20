"""Expected outcomes, written independently of bidesk.core from contracts.md sections 6 and 8.

This is deliberate N-version programming: the C-oracle gate compares these labels with the real engine run on the
gold facts, and every disagreement is investigated. Inputs are the intended facts, never parsed packet text.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from bidesk.contracts.labels import ExpectedRuleOutcome
from bidesk.contracts.packet import ReceiptEntry
from bidesk.contracts.rules import OUTCOME_SEVERITY, REASON_CATALOG, RULE_IDS, LicenseRecord, Outcome
from synth.facts import PacketFacts

ReceiptStatus = Literal["OPERATIVE", "LATE", "SUPERSEDED"]
ResponsiveStatus = Literal["EXCLUDED", "NONRESPONSIVE_PROPOSED", "UNDETERMINED", "RESPONSIVE"]
UNNAMED = ("tbd", "to be determined", "")


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    reason_code: str
    subject: str | None


@dataclass(frozen=True)
class PacketOutcome:
    packet_id: str
    bidder_id: str
    results: tuple[RuleResult, ...]
    as_read_total_cents: int | None
    corrected_total_cents: int | None

    @property
    def findings(self) -> tuple[RuleResult, ...]:
        return tuple(result for result in self.results if REASON_CATALOG[result.reason_code][1] != "PASS")

    def by_rule(self) -> dict[str, ExpectedRuleOutcome]:
        expected: dict[str, ExpectedRuleOutcome] = {}
        for rule_id in RULE_IDS:
            rule_results = [result for result in self.results if result.rule_id == rule_id]
            if not rule_results:
                continue
            outcomes: list[Outcome] = [REASON_CATALOG[result.reason_code][1] for result in rule_results]
            expected[rule_id] = ExpectedRuleOutcome(
                outcome=max(outcomes, key=lambda outcome: OUTCOME_SEVERITY[outcome]),
                reason_codes=sorted({result.reason_code for result in rule_results}),
                subjects=sorted({result.subject for result in rule_results if result.subject is not None}),
            )
        return expected

    @property
    def responsive_status(self) -> ResponsiveStatus:
        severities = {REASON_CATALOG[result.reason_code][1] for result in self.results}
        if "MATERIAL_DEFECT" in severities:
            return "NONRESPONSIVE_PROPOSED"
        return "UNDETERMINED" if "CANNOT_DETERMINE" in severities else "RESPONSIVE"


def normalize_name(name: str) -> str:
    text = name.casefold().replace("&", "and")
    for character in ".,'’\"":
        text = text.replace(character, "")
    return " ".join(text.split())


def levenshtein(first: str, second: str) -> int:
    previous = list(range(len(second) + 1))
    for row, first_character in enumerate(first, start=1):
        current = [row]
        for column, second_character in enumerate(second, start=1):
            current.append(
                min(
                    previous[column] + 1,
                    current[column - 1] + 1,
                    previous[column - 1] + (first_character != second_character),
                )
            )
        previous = current
    return previous[-1]


def receipt_statuses(entries: list[ReceiptEntry], bid_opening: datetime) -> dict[str, ReceiptStatus]:
    statuses: dict[str, ReceiptStatus] = {}
    for bidder_id in sorted({entry.bidder_id for entry in entries}):
        own = sorted((entry for entry in entries if entry.bidder_id == bidder_id), key=lambda entry: entry.received_at)
        timely = [entry for entry in own if entry.received_at <= bid_opening]
        for entry in own:
            if entry.received_at > bid_opening:
                statuses[entry.packet_id] = "LATE"
            else:
                statuses[entry.packet_id] = "OPERATIVE" if entry is timely[-1] else "SUPERSEDED"
    return statuses


def evaluate_packet(
    facts: PacketFacts,
    receipt_status: ReceiptStatus,
    qualification_positions: list[tuple[str, int, int]],
    unreadable_pages: list[int],
    insurance_noted: bool,
    surety_register: list[str],
    licenses: dict[str, LicenseRecord],
) -> PacketOutcome:
    """qualification_positions holds (category, page, line_start) of each qualification the packet contains."""
    solicitation = facts.world.solicitation
    rulebook = facts.rulebook
    if receipt_status != "OPERATIVE":
        late = (RuleResult("R01", "LATE_RECEIPT", None),) if receipt_status == "LATE" else ()
        return PacketOutcome(facts.packet_id, facts.bidder.bidder_id, late, None, None)
    results: list[RuleResult] = [RuleResult("R01", "ON_TIME", None)]

    def emit(rule_id: str, reason_code: str, subject: str | None = None) -> None:
        assert REASON_CATALOG[reason_code][0] == rule_id, reason_code
        results.append(RuleResult(rule_id, reason_code, subject))

    visible = {item.schedule_item.item_no: item for item in facts.visible_items}
    base_numbers = [item.item_no for item in solicitation.schedule if item.added_by_addendum is None]
    for page in unreadable_pages:
        emit("R13", "PAGE_UNREADABLE", f"p{page:02d}")
    if any(number not in visible for number in base_numbers):
        emit("R13", "SCHEDULE_INCOMPLETE")
    complete = not any(result.rule_id == "R13" for result in results)
    if complete:
        emit("R13", "SCHEDULE_COMPLETE")

    corrected_total: int | None = None
    if not complete:
        emit("R11", "ARITHMETIC_NOT_COMPUTED")
    else:
        quantities = {item.item_no: item.quantity for item in solicitation.schedule}
        corrected_total = 0
        for number, item in visible.items():
            corrected = int((quantities[number] * item.unit_price_cents).quantize(Decimal(1), rounding="ROUND_HALF_UP"))
            corrected_total += corrected
            if corrected != item.written_extension_cents:
                emit("R11", "EXTENSION_CORRECTED", number)
        if facts.words_cents != facts.figures_cents:
            emit("R11", "WORDS_FIGURES_DISAGREE")
        if facts.words_cents != corrected_total:
            emit("R11", "TOTAL_CORRECTED")
        if not any(result.rule_id == "R11" for result in results):
            emit("R11", "ARITHMETIC_CONSISTENT")

    security_pct = rulebook.bid_security_pct
    if facts.bond_pct is not None:
        emit("R02", "SECURITY_SUFFICIENT" if facts.bond_pct >= security_pct else "SECURITY_INSUFFICIENT")
    elif facts.bond_cents is not None:
        if corrected_total is None:
            emit("R02", "SECURITY_BASE_UNKNOWN")
        else:
            sufficient = facts.bond_cents * 100 >= security_pct * corrected_total
            emit("R02", "SECURITY_SUFFICIENT" if sufficient else "SECURITY_INSUFFICIENT")
    else:
        emit("R02", "SECURITY_MISSING")

    if facts.surety is None:
        emit("R03", "SURETY_MISSING")
    else:
        written = normalize_name(facts.surety)
        register = [normalize_name(name) for name in surety_register]
        if written in register:
            emit("R03", "SURETY_ON_REGISTER")
        elif any(levenshtein(written, name) <= rulebook.surety_near_match_max_distance for name in register):
            emit("R03", "SURETY_NEAR_MATCH")
        else:
            emit("R03", "SURETY_NOT_ON_REGISTER")

    if facts.principal is None:
        emit("R04", "PRINCIPAL_MISSING")
    else:
        matches = normalize_name(facts.principal) == normalize_name(facts.bidder.name)
        emit("R04", "PRINCIPAL_MATCHES" if matches else "PRINCIPAL_MISMATCH")

    for addendum in solicitation.addenda:
        subject = f"A{addendum.number}"
        if addendum.number in facts.acknowledged:
            emit("R05", "ADDENDUM_ACKNOWLEDGED", subject)
        elif addendum.adds_items and all(number in visible for number in addendum.adds_items):
            emit("R05", "ADDENDUM_IMPLICITLY_ACKNOWLEDGED", subject)
        elif addendum.price_affecting:
            emit("R05", "PRICE_ADDENDUM_UNACKNOWLEDGED", subject)
        else:
            emit("R05", "CLARIFICATION_ADDENDUM_UNACKNOWLEDGED", subject)

    opening_date = solicitation.bid_opening.date()
    record = licenses.get(facts.license_number) if facts.license_number else None
    if facts.license_number is None:
        emit("R06", "LICENSE_MISSING")
    elif record is None:
        emit("R06", "LICENSE_NOT_IN_REGISTRY")
    elif not any(period.start <= opening_date <= period.end and period.status == "ACTIVE" for period in record.periods):
        emit("R06", "LICENSE_EXPIRED_AT_OPENING")
    elif record.license_class != solicitation.license_class:
        emit("R06", "LICENSE_CLASS_MISMATCH")
    else:
        emit("R06", "LICENSE_VALID")

    if facts.sbe_pct is None:
        emit("R07", "SBE_FORM_MISSING")
    elif facts.sbe_pct >= solicitation.sbe_goal_pct:
        emit("R07", "SBE_GOAL_MET")
    else:
        emit("R07", "SBE_GFE_SUBMITTED" if facts.spec.gfe else "SBE_BELOW_GOAL_NO_GFE")

    emit(
        "R08",
        {
            "complete": "AFFIDAVIT_COMPLETE",
            "notary_blank": "NOTARY_BLOCK_BLANK",
            "unsigned": "AFFIDAVIT_UNSIGNED",
            "missing": "AFFIDAVIT_MISSING",
        }[facts.spec.affidavit],
    )

    for index, entry in enumerate(facts.subcontractors, start=1):
        if normalize_name(entry.name) not in UNNAMED:
            continue
        if corrected_total is None:
            emit("R09", "SUB_THRESHOLD_BASE_UNKNOWN", f"S{index}")
        elif (
            entry.amount_cents * 100 > rulebook.subcontractor_listing_threshold_pct * corrected_total
            or entry.amount_cents > rulebook.subcontractor_listing_threshold_cents
        ):
            emit("R09", "SUBCONTRACTOR_NOT_NAMED", f"S{index}")
    if not any(result.rule_id == "R09" for result in results):
        emit("R09", "SUBCONTRACTORS_LISTED")

    days = facts.spec.validity_days
    if days is None:
        emit("R10", "VALIDITY_NOT_STATED")
    else:
        emit("R10", "VALIDITY_SUFFICIENT" if days >= solicitation.validity_days_required else "VALIDITY_SHORT")

    for category, page, line_start in qualification_positions:
        emit("R12", f"QUALIFICATION_{category.upper()}", f"p{page:02d}l{line_start:02d}")
    if not qualification_positions:
        emit("R12", "NO_QUALIFICATIONS")

    emit("R14", "INSURANCE_NOTED" if insurance_noted else "INSURANCE_NOT_PROVIDED")
    return PacketOutcome(facts.packet_id, facts.bidder.bidder_id, tuple(results), facts.figures_cents, corrected_total)


@dataclass(frozen=True)
class SolicitationOutcome:
    as_read_rank: list[str]
    corrected_rank: list[str]
    lowest_responsive: str | None
    consistency_groups: dict[str, list[str]]


def evaluate_solicitation(reviewed: list[PacketOutcome]) -> SolicitationOutcome:
    """Tabulation and consistency groups over operative (reviewed) packets only."""

    def rank(total_of: dict[str, int | None]) -> list[str]:
        ranked = [
            (total, outcome.bidder_id) for outcome in reviewed if (total := total_of[outcome.packet_id]) is not None
        ]
        return [bidder_id for _, bidder_id in sorted(ranked)]

    corrected = {outcome.packet_id: outcome.corrected_total_cents for outcome in reviewed}
    responsive = [
        (total, outcome.bidder_id)
        for outcome in reviewed
        if outcome.responsive_status == "RESPONSIVE" and (total := outcome.corrected_total_cents) is not None
    ]
    members: dict[str, set[str]] = {}
    for outcome in reviewed:
        for finding in outcome.findings:
            members.setdefault(f"{finding.rule_id}:{finding.reason_code}", set()).add(outcome.packet_id)
    return SolicitationOutcome(
        as_read_rank=rank({outcome.packet_id: outcome.as_read_total_cents for outcome in reviewed}),
        corrected_rank=rank(corrected),
        lowest_responsive=min(responsive)[1] if responsive else None,
        consistency_groups={key: sorted(packets) for key, packets in sorted(members.items()) if len(packets) >= 2},
    )
