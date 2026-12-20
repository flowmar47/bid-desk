"""Contract objects for the decision-side tests: one clean all-PASS bid that each test varies by one field."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal

from bidesk.contracts.extraction import Citation, Extraction, LineItem, PageMapEntry, SubcontractorEntry, TextField
from bidesk.contracts.packet import Addendum, Line, Packet, Page, ScheduleItem, Solicitation
from bidesk.contracts.results import DecisionInput, Worksheet
from bidesk.contracts.rules import (
    Clause,
    LicensePeriod,
    LicenseRecord,
    LicenseState,
    LicenseStatus,
    RegistryUnavailable,
    Rulebook,
    RuleSpec,
    SuretySnapshot,
)
from bidesk.core.assembly import assemble_worksheet
from bidesk.core.rulebook import FileLicenseRegistry
from bidesk.core.rules import PacketEvaluation, ReceiptStatus, Registers, evaluate_packet

SOLICITATION_ID = "QF-2026-004"
OPENING = datetime(2026, 3, 10, 14, 0, tzinfo=UTC)
WAIVER_CLAUSE = "QPC-9.2"
WAIVABLE_RULES = frozenset({"R05", "R08", "R11"})
OFFICER = "officer:ada.lindqvist"
PROPOSER = "system:worksheet"
REGISTERED_SURETY = "Harbor Mutual Surety Company"
LICENSE_NUMBER = "804512"

NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


def found(value: str, line: int, page: int = 1) -> TextField:
    return TextField(
        value_as_written=value,
        status="FOUND",
        citation=Citation(page=page, line_start=line, line_end=line, quote=value),
    )


def unverified(value: str, line: int, page: int = 1) -> TextField:
    return found(value, line, page).model_copy(update={"status": "UNVERIFIED"})


def clause_id(rule_id: str) -> str:
    return f"QPC-{rule_id[1:]}.1"


def make_rulebook(
    revision: str = "QPC-2026-03",
    *,
    effective_from: date = date(2026, 3, 1),
    effective_to: date | None = None,
    bid_security_pct: str = "10",
    threshold_pct: str = "1",
    threshold_cents: int = 2_500_000,
) -> Rulebook:
    rule_ids = [f"R{number:02d}" for number in range(1, 15)]
    clauses = [
        Clause(clause_id=clause_id(rule_id), title=f"Rule {rule_id}", text="FICTIONAL clause text.")
        for rule_id in rule_ids
    ]
    clauses.append(Clause(clause_id=WAIVER_CLAUSE, title="Waiver of minor irregularities", text="FICTIONAL."))
    return Rulebook(
        revision=revision,
        effective_from=effective_from,
        effective_to=effective_to,
        bid_security_pct=Decimal(bid_security_pct),
        subcontractor_listing_threshold_pct=Decimal(threshold_pct),
        subcontractor_listing_threshold_cents=threshold_cents,
        surety_near_match_max_distance=5,
        clauses=clauses,
        rules=[
            RuleSpec(
                rule_id=rule_id,
                clause_id=clause_id(rule_id),
                waiver_clause_id=WAIVER_CLAUSE if rule_id in WAIVABLE_RULES else None,
                title=f"Rule {rule_id}",
            )
            for rule_id in rule_ids
        ],
    )


def older_rulebook() -> Rulebook:
    return make_rulebook(
        "QPC-2025-11",
        effective_from=date(2025, 11, 1),
        effective_to=date(2026, 2, 28),
        bid_security_pct="5",
        threshold_pct="2",
        threshold_cents=5_000_000,
    )


def make_solicitation(opening: datetime = OPENING) -> Solicitation:
    return Solicitation(
        solicitation_id=SOLICITATION_ID,
        title="Fire Station 4 HVAC Replacement",
        bid_opening=opening,
        addenda=[
            Addendum(number=1, issued=date(2026, 2, 20), price_affecting=False, summary="Clarifies roof access."),
            Addendum(
                number=2, issued=date(2026, 2, 27), price_affecting=True, summary="Adds item 4.", adds_items=["4"]
            ),
        ],
        schedule=[
            ScheduleItem(item_no="1", description="Mobilization", unit="LS", quantity=Decimal("1")),
            ScheduleItem(item_no="2", description="Ductwork", unit="LF", quantity=Decimal("120")),
            ScheduleItem(item_no="3", description="Rooftop unit", unit="EA", quantity=Decimal("2")),
            ScheduleItem(item_no="4", description="Controls", unit="LS", quantity=Decimal("1"), added_by_addendum=2),
        ],
        sbe_goal_pct=Decimal("15"),
        license_class="B",
        validity_days_required=90,
    )


def line_item(item_no: str, unit_price: str, extension: str, line: int) -> LineItem:
    return LineItem(
        item_no=item_no,
        quantity=found("1", line),
        unit_price=found(unit_price, line),
        extension=found(extension, line),
    )


def make_extraction(packet_id: str = "P-ALPHA", bidder_name: str = "Granite Ledger Co") -> Extraction:
    """Total $125,000.00: items 1-3 plus addendum item 4, every rule PASS under QPC-2026-03."""
    return Extraction(
        packet_id=packet_id,
        page_map=[PageMapEntry(page=1, page_type="bid_form")],
        total_words=found("One Hundred Twenty-Five Thousand Dollars and No Cents", 1),
        total_figures=found("$125,000.00", 2),
        line_items=[
            line_item("1", "$10,000.00", "$10,000.00", 3),
            line_item("2", "$250.00", "$30,000.00", 4),
            line_item("3", "$40,000.00", "$80,000.00", 5),
            line_item("4", "$5,000.00", "$5,000.00", 6),
        ],
        bond_amount=found("10%", 7),
        surety_name=found(REGISTERED_SURETY, 8),
        bond_principal=found(bidder_name, 9),
        addenda_refs=[found("Receipt of Addenda Nos. 1 and 2 is acknowledged", 10)],
        license_number=found(LICENSE_NUMBER, 11),
        license_class=found("B", 12),
        sbe_pct=found("18%", 13),
        gfe_docs_present=NOT_FOUND,
        affidavit_signed=found("Signature: J. Ortega", 14),
        notary_present=found("Notary Public: M. Chen", 15),
        subcontractors=[
            SubcontractorEntry(
                name=found("Ridge Electric", 16), work=found("Controls wiring", 16), amount=found("$9,000.00", 16)
            )
        ],
        validity_days=found("90 days", 17),
        corrections_marked=[],
        qualifications=[],
    )


def packet_for(
    extraction: Extraction, *, bidder_id: str = "B-GRANITE", bidder_name: str = "Granite Ledger Co"
) -> Packet:
    """Page 1 holds every cited quote at its cited line, so citations of the baseline verify against the packet."""
    quotes: dict[int, str] = {}
    for citation in _citations(extraction):
        quotes[citation.line_start] = " ".join(filter(None, [quotes.get(citation.line_start), citation.quote]))
    last_line = max(quotes, default=1)
    lines = [Line(page=1, line=number, text=quotes.get(number, "")) for number in range(1, last_line + 1)]
    return Packet(
        packet_id=extraction.packet_id,
        solicitation_id=SOLICITATION_ID,
        bidder_id=bidder_id,
        bidder_name=bidder_name,
        sha256=f"sha-{extraction.packet_id}",
        pages=[Page(page=1, status="OK", lines=lines)],
    )


def _citations(extraction: Extraction) -> list[Citation]:
    fields = [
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
        *extraction.addenda_refs,
        *(item.unit_price for item in extraction.line_items),
        *(entry.name for entry in extraction.subcontractors),
    ]
    citations = [field.citation for field in fields if field.citation is not None]
    return citations + [qualification.citation for qualification in extraction.qualifications]


class StaticLicenseRegistry:
    def __init__(self, statuses: dict[str, LicenseStatus]) -> None:
        self.statuses = statuses

    def status(self, license_number: str, as_of: date) -> LicenseStatus | None:
        return self.statuses.get(license_number)


class UnavailableLicenseRegistry:
    def status(self, license_number: str, as_of: date) -> LicenseStatus | None:
        raise RegistryUnavailable("registry timed out")


def make_license_registry(license_class: str = "B", status: LicenseState = "ACTIVE") -> FileLicenseRegistry:
    return FileLicenseRegistry(
        [
            LicenseRecord(
                license_number=LICENSE_NUMBER,
                holder_name="Granite Ledger Co",
                license_class=license_class,
                periods=[LicensePeriod(start=date(2025, 1, 1), end=date(2027, 12, 31), status=status)],
            )
        ]
    )


def make_registers() -> Registers:
    return Registers(
        surety_snapshots=[
            SuretySnapshot(effective_from=date(2025, 11, 1), names=["Northgate Surety Company"]),
            SuretySnapshot(effective_from=date(2026, 3, 1), names=["Northgate Surety Company", REGISTERED_SURETY]),
        ],
        licenses=make_license_registry(),
    )


@dataclass(frozen=True)
class Scenario:
    packet: Packet
    extraction: Extraction
    solicitation: Solicitation
    registers: Registers
    rulebook: Rulebook

    def evaluate(self) -> PacketEvaluation:
        return evaluate_packet(self.packet, self.extraction, self.solicitation, self.registers, self.rulebook)

    def codes(self) -> list[str]:
        return [result.reason_code for result in self.evaluate().results]

    def with_extraction(self, **update: object) -> "Scenario":
        """Rebuilds page 1 too, so changed citations still verify unless a test breaks the packet on purpose."""
        extraction = self.extraction.model_copy(update=update)
        rebuilt = packet_for(extraction, bidder_id=self.packet.bidder_id, bidder_name=self.packet.bidder_name)
        other_pages = [page for page in self.packet.pages if page.page != 1]
        return replace(
            self, extraction=extraction, packet=rebuilt.model_copy(update={"pages": rebuilt.pages + other_pages})
        )


def baseline() -> Scenario:
    extraction = make_extraction()
    return Scenario(packet_for(extraction), extraction, make_solicitation(), make_registers(), make_rulebook())


type Variation = Callable[[Scenario], Scenario]


def bidder_scenario(packet_id: str, bidder_id: str, bidder_name: str, *, total: str, words: str) -> Scenario:
    """A clean bid with item 3 priced so the total is `total` (a figures string) and the words match."""
    extraction = make_extraction(packet_id, bidder_name)
    item_three_cents = int(Decimal(total.strip("$").replace(",", "")) * 100) - 4_500_000
    unit = f"${Decimal(item_three_cents) / 200:,.2f}"
    extension = f"${Decimal(item_three_cents) / 100:,.2f}"
    items = [*extraction.line_items[:2], line_item("3", unit, extension, 5), extraction.line_items[3]]
    extraction = extraction.model_copy(
        update={"line_items": items, "total_figures": found(total, 2), "total_words": found(words, 1)}
    )
    packet = packet_for(extraction, bidder_id=bidder_id, bidder_name=bidder_name)
    return Scenario(packet, extraction, make_solicitation(), make_registers(), make_rulebook())


def assemble(
    scenarios: list[Scenario],
    *,
    receipt_status: dict[str, ReceiptStatus] | None = None,
    failed: frozenset[str] = frozenset(),
    config_id: str = "C-test",
) -> Worksheet:
    statuses = receipt_status or {}
    packet_ids = [scenario.packet.packet_id for scenario in scenarios]
    reviewed = [
        scenario
        for scenario in scenarios
        if statuses.get(scenario.packet.packet_id, "OPERATIVE") == "OPERATIVE"
        and scenario.packet.packet_id not in failed
    ]
    return assemble_worksheet(
        solicitation=make_solicitation(),
        config_id=config_id,
        rulebook=scenarios[0].rulebook,
        packets=[scenario.packet for scenario in scenarios],
        receipt_status={packet_id: statuses.get(packet_id, "OPERATIVE") for packet_id in packet_ids},
        extractions={scenario.packet.packet_id: scenario.extraction for scenario in reviewed},
        evaluations={scenario.packet.packet_id: scenario.evaluate() for scenario in reviewed},
        failed_packet_ids=set(failed),
        operating={},
    )


def decide(
    finding_id: str,
    action: str = "confirm",
    *,
    clause: str | None = None,
    reason: str | None = None,
    distinguishing_reason: str | None = None,
    officer_id: str = OFFICER,
    proposer_id: str = PROPOSER,
    worksheet_hash: str | None = None,
) -> DecisionInput:
    """worksheet_hash defaults to the default review worksheet's hash, the one most tests decide against."""
    return DecisionInput.model_validate(
        {
            "finding_id": finding_id,
            "worksheet_hash": worksheet_hash or review_worksheet().worksheet_hash,
            "action": action,
            "clause_id": clause,
            "reason": reason,
            "distinguishing_reason": distinguishing_reason,
            "officer_id": officer_id,
            "proposer_id": proposer_id,
        }
    )


NOTARY_GRANITE = "P-GRANITE/R08/NOTARY_BLOCK_BLANK"
NOTARY_BLUEFIN = "P-BLUEFIN/R08/NOTARY_BLOCK_BLANK"
VALIDITY_GRANITE = "P-GRANITE/R10/VALIDITY_SHORT"
PRINCIPAL_BLUEFIN = "P-BLUEFIN/R04/PRINCIPAL_MISMATCH"


def review_worksheet(config_id: str = "C-test") -> Worksheet:
    """Two config ids give two worksheets with the same findings and different hashes, like a re-review."""
    blank_notary = found("Notary Public: ____________", 15)
    granite = bidder_scenario(
        "P-GRANITE",
        "B-GRANITE",
        "Granite Ledger Co",
        total="$125,000.00",
        words="One Hundred Twenty-Five Thousand Dollars and No Cents",
    ).with_extraction(notary_present=blank_notary, validity_days=found("60 days", 17))
    bluefin = bidder_scenario(
        "P-BLUEFIN",
        "B-BLUEFIN",
        "Bluefin Mechanical",
        total="$120,000.00",
        words="One Hundred Twenty Thousand Dollars and No Cents",
    ).with_extraction(notary_present=blank_notary, bond_principal=found("Bluefin Mech Inc", 9))
    return assemble([granite, bluefin], config_id=config_id)
