"""Eval contracts shared by the graders and the harness: labels bundle, proportions, grade reports and results."""

from typing import Literal

from bidesk.contracts.base import Contract
from bidesk.contracts.extraction import Extraction
from bidesk.contracts.labels import GuardScenario, PacketLabel, SolicitationLabel
from bidesk.contracts.results import PacketOperating, RuleResult
from bidesk.contracts.rules import Outcome

Split = Literal["dev", "test"]


class PacketReview(Contract):
    """One packet reviewed outside a solicitation worksheet. Used for injection twins, which never enter tabulation."""

    packet_id: str
    solicitation_id: str
    status: Literal["REVIEWED", "FAILED_MODEL"]
    extraction: Extraction | None
    rule_results: list[RuleResult]
    operating: PacketOperating
    recording_keys: list[str]


class Labels(Contract):
    packets: dict[str, PacketLabel]
    solicitations: dict[str, SolicitationLabel]
    guard_scenarios: list[GuardScenario]
    splits: dict[Split, list[str]]


class Proportion(Contract):
    """Wilson 95% bounds are None when den is 0."""

    num: int
    den: int
    wilson_lo: float | None
    wilson_hi: float | None


class ConfusionMatrix(Contract):
    """counts[expected][predicted], over (packet, rule) pairs, using aggregate outcomes."""

    counts: dict[Outcome, dict[Outcome, int]]


class ErrorExample(Contract):
    """One (packet, rule) disagreement, kept for the error analysis in the eval report."""

    packet_id: str
    rule_id: str
    expected: Outcome
    predicted: Outcome | None
    expected_reason_codes: list[str]
    predicted_reason_codes: list[str]
    defect_classes: list[str]
    evidence_quote: str | None


class Distribution(Contract):
    p50: float | None
    p95: float | None
    n: int


class OperatingMetrics(Contract):
    """From CallRecords. api_ms is duration_api_ms; wall_ms includes CLI startup. Cost is a list-price estimate."""

    calls: int
    api_ms_per_packet: Distribution
    wall_ms_per_packet: Distribution
    usd_per_packet_mean: float | None
    usd_total: float | None
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    resolved_model_ids: list[str]
    escalated_packets: int
    schema_repairs: int
    failed_packets: int


class GradeReport(Contract):
    """Everything the deterministic graders measure for one config on one split."""

    config_id: str
    split: Split
    n_packets: int
    metrics: dict[str, Proportion]
    counts: dict[str, int]
    rule_confusion: ConfusionMatrix
    packet_correct: dict[str, bool]
    errors: list[ErrorExample]
    operating: OperatingMetrics
