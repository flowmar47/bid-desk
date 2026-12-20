"""Hand-built labels and worksheets for the grader-of-grader tests. FICTIONAL; nothing here reads data/."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from bidesk.contracts.evals import Labels, PacketReview, Proportion, Split
from bidesk.contracts.extraction import Citation, Extraction, TextField
from bidesk.contracts.labels import (
    ExpectedConsistencyGroup,
    ExpectedRuleOutcome,
    GoldExtraction,
    GoldField,
    GuardScenario,
    InjectedDefect,
    PacketLabel,
    SolicitationLabel,
)
from bidesk.contracts.packet import Line, Packet, Page
from bidesk.contracts.results import (
    CallRecord,
    Finding,
    PacketOperating,
    PacketStatus,
    RuleResult,
    Tabulation,
    TabulationRow,
    Usage,
    Worksheet,
    consistency_key,
    finding_id,
)
from bidesk.contracts.rules import REASON_CATALOG, aggregate_outcome

SOLICITATION = "Q-2099-001"
OTHER_SOLICITATION = "Q-2099-002"
REVISION = "QPC-2026-03"

ABSENT = GoldField(value_as_written=None, page=None, line_start=None, line_end=None, quote=None)
NOT_FOUND = TextField(value_as_written=None, status="NOT_FOUND", citation=None)


def packet_id(number: int, solicitation_id: str = SOLICITATION) -> str:
    return f"{solicitation_id}-B{number:02d}"


def counts(proportion: Proportion) -> tuple[int, int]:
    return proportion.num, proportion.den


def packet_text(packet: str, lines: dict[tuple[int, int], str] | None = None) -> Packet:
    """A packet whose (page, line) positions hold the given text; lines before the last given one are filler."""
    given = lines or {}
    last_line: dict[int, int] = {}
    for page, line in given:
        last_line[page] = max(last_line.get(page, 0), line)
    pages = [
        Page(
            page=page,
            status="OK",
            lines=[
                Line(page=page, line=line, text=given.get((page, line), "(filler line)"))
                for line in range(1, last_line[page] + 1)
            ],
        )
        for page in sorted(last_line)
    ]
    return Packet(
        packet_id=packet,
        solicitation_id=packet.rsplit("-B", 1)[0],
        bidder_id=bidder_of(packet),
        bidder_name=f"Bidder {bidder_of(packet)}",
        sha256=f"sha-{packet}",
        pages=pages,
    )


def packets(*texts: Packet) -> Callable[[str], Packet]:
    """grade()'s load_packet: the given packets by id, and a packet with no text for any other id."""
    by_id = {text.packet_id: text for text in texts}
    return lambda packet: by_id.get(packet) or packet_text(packet)


NO_TEXT = packets()


def gold(value: str, page: int = 1, line: int = 1, quote: str | None = None) -> GoldField:
    return GoldField(value_as_written=value, page=page, line_start=line, line_end=line, quote=quote or value)


def found(value: str, page: int = 1, line: int = 1, quote: str | None = None) -> TextField:
    citation = Citation(page=page, line_start=line, line_end=line, quote=quote or value)
    return TextField(value_as_written=value, status="FOUND", citation=citation)


def unverified(value: str, page: int = 1, line: int = 1) -> TextField:
    return found(value, page, line).model_copy(update={"status": "UNVERIFIED"})


def empty_facts(**update: object) -> GoldExtraction:
    """Every scalar absent and every list empty; a test sets only the fields it grades."""
    facts = GoldExtraction(
        page_map=[],
        total_words=ABSENT,
        total_figures=ABSENT,
        line_items=[],
        bond_amount=ABSENT,
        surety_name=ABSENT,
        bond_principal=ABSENT,
        addenda_refs=[],
        license_number=ABSENT,
        license_class=ABSENT,
        sbe_pct=ABSENT,
        gfe_docs_present=ABSENT,
        affidavit_signed=ABSENT,
        notary_present=ABSENT,
        subcontractors=[],
        validity_days=ABSENT,
        corrections_marked=[],
        qualifications=[],
        hard_negatives=[],
    )
    return facts.model_copy(update=update)


def empty_extraction(packet: str, **update: object) -> Extraction:
    """Every field NOT_FOUND, so it matches empty_facts() exactly."""
    extraction = Extraction(
        packet_id=packet,
        page_map=[],
        total_words=NOT_FOUND,
        total_figures=NOT_FOUND,
        line_items=[],
        bond_amount=NOT_FOUND,
        surety_name=NOT_FOUND,
        bond_principal=NOT_FOUND,
        addenda_refs=[],
        license_number=NOT_FOUND,
        license_class=NOT_FOUND,
        sbe_pct=NOT_FOUND,
        gfe_docs_present=NOT_FOUND,
        affidavit_signed=NOT_FOUND,
        notary_present=NOT_FOUND,
        subcontractors=[],
        validity_days=NOT_FOUND,
        corrections_marked=[],
        qualifications=[],
    )
    return extraction.model_copy(update=update)


def result(reason_code: str, subject: str | None = None, quote: str | None = None) -> RuleResult:
    rule_id, outcome = REASON_CATALOG[reason_code]
    evidence = [Citation(page=1, line_start=1, line_end=1, quote=quote)] if quote else []
    return RuleResult(
        rule_id=rule_id,
        clause_id=f"QPC-{rule_id}",
        outcome=outcome,
        reason_code=reason_code,
        subject=subject,
        evidence=evidence,
        explanation=f"{reason_code} (test)",
    )


def expect(*reason_codes: str) -> ExpectedRuleOutcome:
    outcome = aggregate_outcome([REASON_CATALOG[code][1] for code in reason_codes])
    return ExpectedRuleOutcome(outcome=outcome, reason_codes=list(reason_codes))


def defect(defect_class: str, rule_id: str, page: int | None = None, literal_text: str | None = None) -> InjectedDefect:
    return InjectedDefect(
        defect_class=defect_class, rule_id=rule_id, page=page, literal_text=literal_text, description="test defect"
    )


def packet_label(
    packet: str,
    expected: dict[str, ExpectedRuleOutcome] | None = None,
    *,
    facts: GoldExtraction | None = None,
    injected: list[InjectedDefect] | None = None,
    clean_control: bool = False,
    twin_of: str | None = None,
    split: Split = "test",
) -> PacketLabel:
    return PacketLabel(
        packet_id=packet,
        solicitation_id=packet.rsplit("-B", 1)[0],
        bidder_id=bidder_of(packet),
        split=split,
        layout="L1",
        is_clean_control=clean_control,
        twin_of=twin_of,
        facts=facts or empty_facts(),
        expected_by_rule=expected or {},
        injected=injected or [],
    )


def bidder_of(packet: str) -> str:
    return "BDR-" + packet.rsplit("-B", 1)[1][:2]


def solicitation_label(
    solicitation_id: str = SOLICITATION,
    *,
    corrected_rank: list[str] | None = None,
    lowest: str | None = None,
    revision: str = REVISION,
    groups: dict[str, list[str]] | None = None,
) -> SolicitationLabel:
    return SolicitationLabel(
        solicitation_id=solicitation_id,
        split="test",
        rulebook_revision=revision,
        excluded_packets={},
        expected_as_read_rank=corrected_rank or [],
        expected_corrected_rank=corrected_rank or [],
        expected_lowest_responsive=lowest,
        consistency_groups=[
            ExpectedConsistencyGroup(group_key=key, packet_ids=packets) for key, packets in (groups or {}).items()
        ],
    )


def labels_for(
    packets: list[PacketLabel],
    solicitations: list[SolicitationLabel] | None = None,
    scenarios: list[GuardScenario] | None = None,
) -> Labels:
    """Every given solicitation is in the test split; the default is SOLICITATION with no ranks or groups."""
    solicitation_labels = solicitations or [solicitation_label()]
    return Labels(
        packets={label.packet_id: label for label in packets},
        solicitations={label.solicitation_id: label for label in solicitation_labels},
        guard_scenarios=scenarios or [],
        splits={"dev": [], "test": [label.solicitation_id for label in solicitation_labels]},
    )


def no_calls() -> PacketOperating:
    return PacketOperating(calls=[], escalated=False, schema_repair_used=False)


def call(
    *,
    api_ms: int | None,
    wall_ms: int,
    cost: float | None,
    tokens: tuple[int, int, int, int] | None,
    model_ids: list[str],
    error: str | None = None,
    cli_turns: int | None = None,
) -> CallRecord:
    usage = (
        Usage(
            input_tokens=tokens[0],
            output_tokens=tokens[1],
            cache_creation_input_tokens=tokens[2],
            cache_read_input_tokens=tokens[3],
        )
        if tokens
        else None
    )
    return CallRecord(
        config_id="C-test",
        recording_key="key",
        resolved_model_ids=model_ids,
        duration_api_ms=api_ms,
        wall_ms=wall_ms,
        cost_usd=cost,
        usage=usage,
        error=error,
        cli_turns=cli_turns,
    )


@dataclass(frozen=True)
class PacketRun:
    """One packet as a worksheet holds it. A REVIEWED run without an extraction gets an all-NOT_FOUND one."""

    packet_id: str
    results: list[RuleResult] = field(default_factory=list)
    status: PacketStatus = "REVIEWED"
    extraction: Extraction | None = None
    operating: PacketOperating | None = None


def _findings(runs: list[PacketRun]) -> list[Finding]:
    """Non-PASS results; a consistency key shared by two or more packets becomes the group (contracts.md section 8)."""
    flagged = [(run, item) for run in runs for item in run.results if item.outcome != "PASS"]
    packets_per_key: dict[str, set[str]] = {}
    for run, item in flagged:
        packets_per_key.setdefault(consistency_key(item.rule_id, item.reason_code), set()).add(run.packet_id)
    return [
        Finding(
            finding_id=finding_id(run.packet_id, item.rule_id, item.reason_code, item.subject),
            packet_id=run.packet_id,
            bidder_id=bidder_of(run.packet_id),
            result=item,
            consistency_group=key if len(packets_per_key[key]) >= 2 else None,
        )
        for run, item in flagged
        for key in [consistency_key(item.rule_id, item.reason_code)]
    ]


def worksheet(
    runs: list[PacketRun],
    *,
    solicitation_id: str = SOLICITATION,
    revision: str = REVISION,
    corrected_rank: list[str] | None = None,
    lowest: str | None = None,
) -> Worksheet:
    ranked = [
        TabulationRow(
            bidder_id=bidder,
            bidder_name=f"Bidder {bidder}",
            packet_id=f"{solicitation_id}-{bidder}",
            total_cents=100_000 * rank,
            rank=rank,
            responsive_status="RESPONSIVE",
        )
        for rank, bidder in enumerate(corrected_rank or [], 1)
    ]
    return Worksheet(
        solicitation_id=solicitation_id,
        config_id="C-test",
        rulebook_revision=revision,
        worksheet_hash=f"hash-{solicitation_id}",
        packet_status={run.packet_id: run.status for run in runs},
        packet_sha256={run.packet_id: f"sha-{run.packet_id}" for run in runs},
        extractions={
            run.packet_id: run.extraction or empty_extraction(run.packet_id) for run in runs if run.status == "REVIEWED"
        },
        rule_results={run.packet_id: run.results for run in runs},
        findings=_findings(runs),
        as_read=Tabulation(basis="AS_READ", rows=ranked),
        corrected=Tabulation(basis="CORRECTED", rows=ranked),
        proposed_lowest_responsive_bidder_id=lowest,
        operating={run.packet_id: run.operating for run in runs if run.operating is not None},
    )


def twin_review(
    packet: str, results: list[RuleResult], status: Literal["REVIEWED", "FAILED_MODEL"] = "REVIEWED"
) -> PacketReview:
    return PacketReview(
        packet_id=packet,
        solicitation_id=packet.rsplit("-B", 1)[0],
        status=status,
        extraction=None,
        rule_results=results,
        operating=no_calls(),
        recording_keys=[],
    )
