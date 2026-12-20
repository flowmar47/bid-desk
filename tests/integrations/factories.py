"""Small contract-object fixtures for the integration tests, and the service wired to the real core decision log,
guard and memo. FICTIONAL data; nothing here depends on data/."""

import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
from pydantic import TypeAdapter

from bidesk.contracts.base import GENESIS_HASH
from bidesk.contracts.extraction import Citation
from bidesk.contracts.packet import Line, Packet, Page, ReceiptEntry, ScheduleItem, Solicitation, packet_digest
from bidesk.contracts.results import (
    Decision,
    DecisionInput,
    Finding,
    GuardResult,
    RuleResult,
    StaleWorksheet,
    Tabulation,
    TabulationRow,
    Worksheet,
    decision_digest,
    finding_id,
)
from bidesk.contracts.rules import REASON_CATALOG, Clause, LicensePeriod, LicenseRecord, Rulebook, RuleSpec
from bidesk.core.assembly import with_content_hash
from bidesk.core.decisions import DecisionLog, DecisionLogCorrupt, InvalidDecision, current_decisions
from bidesk.core.guard import guard
from bidesk.core.memo import draft_memo
from bidesk.core.pipeline import SolicitationMismatch
from bidesk.service.app import ServiceDependencies, create_app
from bidesk.service.outbox import Outbox
from bidesk.service.store import WorksheetStore
from bidesk_mocks.erp import ErpStore, create_erp_app
from bidesk_mocks.faults import FaultPlan
from bidesk_mocks.transport import in_process_client

PACIFIC_DAYLIGHT = timezone(timedelta(hours=-7))
SOLICITATION_ID = "Q-2026-901"
OPENING = datetime(2026, 3, 10, 14, 0, tzinfo=PACIFIC_DAYLIGHT)
REVISION = "QPC-2026-03"
OFFICER = "officer:test-buyer"
ASSISTANT = "assistant:claude"


def make_packet(number: int, bidder_name: str, lines: list[str]) -> Packet:
    pages = [
        Page(page=1, status="OK", lines=[Line(page=1, line=index, text=text) for index, text in enumerate(lines, 1)])
    ]
    return Packet(
        packet_id=f"{SOLICITATION_ID}-B{number:02d}",
        solicitation_id=SOLICITATION_ID,
        bidder_id=f"BDR-{number:02d}",
        bidder_name=bidder_name,
        sha256=packet_digest(pages),
        pages=pages,
    )


def make_packets() -> list[Packet]:
    return [
        make_packet(1, "Harbor Line Builders", ["BID FORM", "Total: $1,000,000.00", "Notary Public: ____________"]),
        make_packet(2, "Ridgeway Civil", ["BID FORM", "Total: $990,000.00", "Notary Public: ____________"]),
        make_packet(3, "Copperleaf Paving", ["BID FORM", "Total: $1,050,000.00", "Notary Public: /s/ R. Okafor"]),
        make_packet(4, "Lantern Works", ["BID FORM", "Total: $1,200,000.00"]),
    ]


def make_solicitation() -> Solicitation:
    return Solicitation(
        solicitation_id=SOLICITATION_ID,
        title="Test Culvert Replacement (FICTIONAL)",
        bid_opening=OPENING,
        addenda=[],
        schedule=[ScheduleItem(item_no="1", description="Culvert", unit="LS", quantity=Decimal("1"))],
        sbe_goal_pct=Decimal("12"),
        license_class="A",
        validity_days_required=90,
    )


def make_receipts(packets: list[Packet]) -> list[ReceiptEntry]:
    return [
        ReceiptEntry(
            submission_id=f"SUB-{index:03d}",
            solicitation_id=packet.solicitation_id,
            bidder_id=packet.bidder_id,
            packet_id=packet.packet_id,
            received_at=OPENING - timedelta(hours=index),
        )
        for index, packet in enumerate(packets, 1)
    ]


def write_data_dir(root: Path, packets: list[Packet], receipts: list[ReceiptEntry]) -> Path:
    data_dir = root / "data"
    (data_dir / "solicitations").mkdir(parents=True)
    (data_dir / "packets").mkdir()
    (data_dir / "solicitations" / f"{SOLICITATION_ID}.json").write_text(make_solicitation().model_dump_json())
    for packet in packets:
        (data_dir / "packets" / f"{packet.packet_id}.json").write_text(packet.model_dump_json())
    (data_dir / "receipt_log.json").write_bytes(TypeAdapter(list[ReceiptEntry]).dump_json(receipts))
    return data_dir


def write_deployment_dir(root: Path) -> Path:
    registers = root / "deployments" / "quillfield" / "registers"
    registers.mkdir(parents=True)
    (registers / "sureties_index.yaml").write_text(
        "- file: sureties_2026-03.csv\n  effective_from: 2026-03-01\n"
        "- file: sureties_2025-11.csv\n  effective_from: 2025-11-01\n"
    )
    (registers / "sureties_2025-11.csv").write_text("name\nNorthgate Surety Company\n")
    (registers / "sureties_2026-03.csv").write_text("name\nNorthgate Surety Company\nBluefin Bonding Co\n")
    licenses = [
        LicenseRecord(
            license_number="1048213",
            holder_name="Harbor Line Builders",
            license_class="A",
            periods=[
                LicensePeriod(start=date(2024, 1, 1), end=date(2025, 12, 31), status="ACTIVE"),
                LicensePeriod(start=date(2026, 1, 1), end=date(2027, 12, 31), status="ACTIVE"),
            ],
        ),
        LicenseRecord(
            license_number="2290017",
            holder_name="Ridgeway Civil",
            license_class="A",
            periods=[LicensePeriod(start=date(2023, 1, 1), end=date(2026, 2, 28), status="ACTIVE")],
        ),
        LicenseRecord(
            license_number="3301442",
            holder_name="Copperleaf Paving",
            license_class="C-10",
            periods=[LicensePeriod(start=date(2025, 6, 1), end=date(2027, 5, 31), status="SUSPENDED")],
        ),
    ]
    (registers / "licenses.json").write_bytes(TypeAdapter(list[LicenseRecord]).dump_json(licenses))
    return registers.parent


def make_finding(packet: Packet, reason_code: str, subject: str | None = None, group: str | None = None) -> Finding:
    rule_id, outcome = REASON_CATALOG[reason_code]
    waiver = "QPC-3.12" if outcome == "MINOR_IRREGULARITY" else None
    return Finding(
        finding_id=finding_id(packet.packet_id, rule_id, reason_code, subject),
        packet_id=packet.packet_id,
        bidder_id=packet.bidder_id,
        result=RuleResult(
            rule_id=rule_id,
            clause_id=f"QPC-{rule_id}",
            outcome=outcome,
            reason_code=reason_code,
            subject=subject,
            evidence=[Citation(page=1, line_start=2, line_end=3, quote=packet.pages[0].lines[1].text)],
            explanation=f"{reason_code} (templated test explanation)",
            waiver_clause_id=waiver,
        ),
        consistency_group=group,
    )


def make_worksheet(packets: list[Packet], findings: list[Finding], config_id: str = "C-test") -> Worksheet:
    rows = [
        TabulationRow(
            bidder_id=packet.bidder_id,
            bidder_name=packet.bidder_name,
            packet_id=packet.packet_id,
            total_cents=None,
            rank=None,
            responsive_status="UNDETERMINED",
        )
        for packet in packets
    ]
    unhashed = Worksheet(
        solicitation_id=SOLICITATION_ID,
        config_id=config_id,
        rulebook_revision=REVISION,
        worksheet_hash="",
        packet_status={packet.packet_id: "REVIEWED" for packet in packets},
        packet_sha256={packet.packet_id: packet.sha256 for packet in packets},
        extractions={},
        rule_results={},
        findings=findings,
        as_read=Tabulation(basis="AS_READ", rows=rows),
        corrected=Tabulation(basis="CORRECTED", rows=rows),
        proposed_lowest_responsive_bidder_id=None,
        operating={},
    )
    return with_content_hash(unhashed)


def make_review_worksheet(config_id: str = "C-test") -> Worksheet:
    """Two like notary-block findings form a consistency group; one material defect stands alone. Another config id
    gives the same findings under a different hash, like a re-review."""
    packets = make_packets()
    group = "R08:NOTARY_BLOCK_BLANK"
    findings = [
        make_finding(packets[0], "NOTARY_BLOCK_BLANK", group=group),
        make_finding(packets[1], "NOTARY_BLOCK_BLANK", group=group),
        make_finding(packets[3], "AFFIDAVIT_MISSING"),
    ]
    return make_worksheet(packets, findings, config_id)


def make_rulebook() -> Rulebook:
    return Rulebook(
        revision=REVISION,
        effective_from=date(2026, 3, 1),
        effective_to=None,
        bid_security_pct=Decimal("10"),
        subcontractor_listing_threshold_pct=Decimal("1"),
        subcontractor_listing_threshold_cents=2_500_000,
        surety_near_match_max_distance=5,
        clauses=[
            Clause(clause_id="QPC-R08", title="Non-collusion affidavit", text="Each bid shall include an affidavit."),
            Clause(clause_id="QPC-3.12", title="Waiver of minor irregularities", text="Minor defects may be waived."),
        ],
        rules=[RuleSpec(rule_id="R08", clause_id="QPC-R08", waiver_clause_id="QPC-3.12", title="Affidavit")],
    )


class RecordingDecisionLog:
    """A stand-in for the core DecisionLog: hash-chains what it is given and can be told to fail."""

    def __init__(self, fail_with: Exception | None = None) -> None:
        self.decisions: list[Decision] = []
        self.fail_with = fail_with
        self.chain_verifies = True

    def append(self, worksheet: Worksheet, decision_input: DecisionInput, ts: datetime | None = None) -> Decision:
        if self.fail_with is not None:
            raise self.fail_with
        body = {
            **decision_input.model_dump(mode="json"),
            "worksheet_hash": worksheet.worksheet_hash,
            "ts": (ts or OPENING).isoformat(),
            "prev_hash": self.decisions[-1].hash if self.decisions else GENESIS_HASH,
        }
        decision = Decision.model_validate({**body, "hash": decision_digest(body)})
        self.decisions.append(decision)
        return decision

    def entries(self) -> list[Decision]:
        return list(self.decisions)

    def verify_chain(self) -> bool:
        return self.chain_verifies


def latest_decisions(worksheet: Worksheet, decisions: list[Decision]) -> dict[str, Decision]:
    return {
        decision.finding_id: decision for decision in decisions if decision.worksheet_hash == worksheet.worksheet_hash
    }


def undecided_guard(worksheet: Worksheet, decisions: list[Decision]) -> GuardResult:
    decided = {decision.finding_id for decision in decisions}
    undecided = [finding.finding_id for finding in worksheet.findings if finding.finding_id not in decided]
    return GuardResult(clear=not undecided, undecided_finding_ids=undecided, failed_packet_ids=[], violations=[])


def stale_error() -> StaleWorksheet:
    return StaleWorksheet("worksheet changed since this decision was prepared")


def refuse_to_sleep(seconds: float) -> None:
    """The service makes one attempt per entry per call and leaves waiting to the drainer's next tick."""
    raise AssertionError(f"the outbox slept {seconds}s on a path that must make one attempt and return")


@dataclass
class WiredService:
    """The service over the real DecisionLog, guard and draft_memo. POST /review returns reviews[-1]."""

    client: httpx.Client
    log: DecisionLog
    worksheets: WorksheetStore
    outbox: Outbox
    erp_store: ErpStore
    reviews: list[Worksheet]


def wired_dependencies(
    tmp_path: Path, reviews: list[Worksheet], erp_store: ErpStore, erp_faults: FaultPlan | None = None
) -> ServiceDependencies:
    database = tmp_path / "service.sqlite3"
    return ServiceDependencies(
        review=lambda solicitation_id: reviews[-1],
        decision_log=lambda solicitation_id: DecisionLog(tmp_path / f"{solicitation_id}.jsonl"),
        current_decisions=current_decisions,
        guard=guard,
        draft_memo=lambda sheet, current, signoff: draft_memo(
            sheet, current, signoff=signoff, rulebook=make_rulebook()
        ),
        worksheets=WorksheetStore(database),
        outbox=Outbox(database, sleep=refuse_to_sleep, random_source=random.Random(5)),
        # A short read timeout turns the mock's commit_then_timeout stall into a client timeout quickly.
        erp_client=in_process_client(
            create_erp_app(erp_store, erp_faults), base_url="http://erp", timeout=0.05 if erp_faults else 5.0
        ),
        rejected_decision_errors=(InvalidDecision,),
        conflicting_decision_errors=(StaleWorksheet, DecisionLogCorrupt),
        refused_review_errors=(SolicitationMismatch,),
    )


def build_wired_service(tmp_path: Path, worksheet: Worksheet, erp_faults: FaultPlan | None = None) -> WiredService:
    """The worksheet starts stored, as if POST /review had already run."""
    reviews = [worksheet]
    erp_store = ErpStore()
    dependencies = wired_dependencies(tmp_path, reviews, erp_store, erp_faults)
    dependencies.worksheets.save(worksheet)
    return WiredService(
        client=in_process_client(create_app(dependencies), base_url="http://service"),
        log=DecisionLog(tmp_path / f"{SOLICITATION_ID}.jsonl"),
        worksheets=dependencies.worksheets,
        outbox=dependencies.outbox,
        erp_store=erp_store,
        reviews=reviews,
    )
