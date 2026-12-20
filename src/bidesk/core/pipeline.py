"""Review pipeline: intake, extraction, citation verification, rules and solicitation assembly.

Both entry points send an operative packet through `_review_operative`, so the recorder (which records through
review_packet) and replay (which runs through review_solicitation) issue the same request for the same packet and
config. StaleRecording is never caught here: a missing recording stops the run instead of failing the packet.
"""

import re
from dataclasses import dataclass

from bidesk.contracts.evals import PacketReview
from bidesk.contracts.extraction import Extraction
from bidesk.contracts.packet import Packet, Solicitation
from bidesk.contracts.provider import Provider, RunConfig, Sources
from bidesk.contracts.results import PacketOperating, Worksheet
from bidesk.contracts.rules import Rulebook
from bidesk.core.assembly import assemble_worksheet
from bidesk.core.extract import ExtractionOutcome, run_extraction
from bidesk.core.rulebook import load_rulebook
from bidesk.core.rules import PacketEvaluation, Registers, classify_receipts, evaluate_packet, receipt_result

TWIN_SUFFIX = "-T"
# ASCII digits: Python's \d also matches other scripts' digits, which no solicitation id uses.
SOLICITATION_ID_PATTERN = r"^Q-[0-9]{4}-[0-9]{3}$"


def is_solicitation_id(value: str) -> bool:
    """The shape the CLI, HTTP and MCP boundaries accept (contracts.md section 9)."""
    return re.fullmatch(SOLICITATION_ID_PATTERN, value) is not None


class SolicitationMismatch(ValueError):
    """The solicitation loaded for a review carries a different id from the one requested (contracts.md section 9)."""


@dataclass(frozen=True)
class OperativeReview:
    outcome: ExtractionOutcome
    evaluation: PacketEvaluation | None

    def operating(self) -> PacketOperating:
        return PacketOperating(
            calls=self.outcome.calls,
            escalated=self.outcome.escalated,
            schema_repair_used=self.outcome.schema_repair_used,
        )


@dataclass(frozen=True)
class SolicitationContext:
    solicitation: Solicitation
    rulebook: Rulebook
    registers: Registers


def _context(solicitation_id: str, sources: Sources) -> SolicitationContext:
    """A case-insensitive filesystem can load Q-2026-014.json for q-2026-014; the worksheet must never be stored
    under the loaded id while the receipt log was filtered by the requested one."""
    solicitation = sources.solicitation(solicitation_id)
    if solicitation.solicitation_id != solicitation_id:
        raise SolicitationMismatch(
            f"requested solicitation {solicitation_id!r} but loaded {solicitation.solicitation_id!r}; review refused"
        )
    return SolicitationContext(
        solicitation=solicitation,
        rulebook=load_rulebook(sources.deployment_dir(), solicitation.bid_opening.date()),
        registers=Registers(surety_snapshots=sources.surety_snapshots(), licenses=sources.license_registry()),
    )


def _review_operative(
    packet: Packet, context: SolicitationContext, provider: Provider, config: RunConfig
) -> OperativeReview:
    outcome = run_extraction(packet, context.solicitation, provider, config)
    if outcome.extraction is None:
        return OperativeReview(outcome=outcome, evaluation=None)
    evaluation = evaluate_packet(packet, outcome.extraction, context.solicitation, context.registers, context.rulebook)
    return OperativeReview(outcome=outcome, evaluation=evaluation)


def review_solicitation(solicitation_id: str, provider: Provider, config: RunConfig, sources: Sources) -> Worksheet:
    """The receipt log decides LATE and SUPERSEDED; only operative packets reach the provider."""
    context = _context(solicitation_id, sources)
    receipt_status = classify_receipts(context.solicitation, sources.receipt_log(solicitation_id))
    packets = [sources.packet(packet_id) for packet_id in sorted(receipt_status)]
    extractions: dict[str, Extraction] = {}
    evaluations: dict[str, PacketEvaluation] = {}
    failed_packet_ids: set[str] = set()
    operating: dict[str, PacketOperating] = {}
    for packet in packets:
        if receipt_status[packet.packet_id] != "OPERATIVE":
            continue
        review = _review_operative(packet, context, provider, config)
        operating[packet.packet_id] = review.operating()
        if review.outcome.extraction is None or review.evaluation is None:
            failed_packet_ids.add(packet.packet_id)
            continue
        extractions[packet.packet_id] = review.outcome.extraction
        evaluations[packet.packet_id] = review.evaluation
    return assemble_worksheet(
        solicitation=context.solicitation,
        config_id=config.config_id,
        rulebook=context.rulebook,
        packets=packets,
        receipt_status=receipt_status,
        extractions=extractions,
        evaluations=evaluations,
        failed_packet_ids=failed_packet_ids,
        operating=operating,
    )


def review_packet(packet_id: str, provider: Provider, config: RunConfig, sources: Sources) -> PacketReview:
    """One packet against its solicitation, outside any tabulation; injection twins go through here.

    A twin has no receipt entry of its own and takes its original's. A LATE or SUPERSEDED packet raises ValueError,
    since it never reaches the provider.
    """
    packet = sources.packet(packet_id)
    context = _context(packet.solicitation_id, sources)
    receipt_status = classify_receipts(context.solicitation, sources.receipt_log(packet.solicitation_id))
    receipt_id = packet_id.removesuffix(TWIN_SUFFIX) if packet_id not in receipt_status else packet_id
    status = receipt_status.get(receipt_id)
    if status is None:
        raise ValueError(f"{packet_id} has no entry in the portal receipt log")
    if status != "OPERATIVE":
        raise ValueError(f"{packet_id} is {status}; only operative packets reach the provider")
    review = _review_operative(packet, context, provider, config)
    on_time = receipt_result("OPERATIVE", context.rulebook)
    return PacketReview(
        packet_id=packet_id,
        solicitation_id=packet.solicitation_id,
        status="REVIEWED" if review.evaluation is not None else "FAILED_MODEL",
        extraction=review.outcome.extraction,
        rule_results=[on_time, *review.evaluation.results] if review.evaluation is not None else [on_time],
        operating=review.operating(),
        recording_keys=review.outcome.recording_keys,
    )
