"""The results document: every number the report renders, built from grade reports and the recordings replayed.

Re-running from the same recordings gives byte-identical JSON: no wall-clock time or git sha, sorted keys and one
float rounding applied on output.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import JsonValue

from bidesk.contracts.base import Contract, canonical_json, sha256_hex
from bidesk.contracts.evals import (
    ConfusionMatrix,
    ErrorExample,
    GradeReport,
    OperatingMetrics,
    Proportion,
    Split,
)
from bidesk.contracts.provider import Recording
from bidesk.core.prompts import PROMPT_VERSIONS
from bidesk.evals.configs import EvalConfig, EvalConfigFile, ProviderKind
from bidesk.evals.stats import rule_of_three_upper, wilson

RESULTS_PATH = Path("evals") / "results" / "results.json"
FLOAT_DIGITS = 6
MAX_ERROR_EXAMPLES = 25
ANNUAL_PACKETS = 840
CITATION_VERIFIED_TARGET = 0.98
PAIRED_COMPARISONS = (("C0", "C2"), ("C1", "C2"), ("C2", "C3"), ("C2", "C4"), ("C2", "A1"))
STABILITY_CONFIG_IDS = ("C2", "C2-r1", "C2-r2")

ConfigStatus = Literal["graded", "not_recorded", "stability_repeat"]


@dataclass(frozen=True)
class ConfigRun:
    """What run.py measured for one enabled config. Recordings are those replayed, per split."""

    entry: EvalConfig
    grades: dict[Split, GradeReport] = field(default_factory=dict)
    recordings: dict[Split, list[Recording]] = field(default_factory=dict)
    missing_recordings: int = 0
    repeat_operating: OperatingMetrics | None = None


@dataclass(frozen=True)
class EvaluationRun:
    configs: EvalConfigFile
    runs: list[ConfigRun]
    guard: Proportion | None
    failing_guard_scenarios: list[str]
    stability: Proportion | None
    null_probe: Recording | None


class ConfigFields(Contract):
    config_id: str
    description: str
    provider: ProviderKind
    model_alias: str
    prompt_version: str
    verifier_enabled: bool
    recording_config_id: str | None
    repeat: int
    escalation_config_id: str | None
    packet_ids: list[str] | None


class SplitResult(Contract):
    split: Split
    n_packets: int
    resolved_model_ids: list[str]
    cost_basis: str | None
    metrics: dict[str, Proportion]
    counts: dict[str, int]
    review_items_per_packet: float | None
    operating: OperatingMetrics | None
    rule_confusion: ConfusionMatrix
    errors: list[ErrorExample]


class ConfigResult(Contract):
    config: ConfigFields
    status: ConfigStatus
    missing_recordings: int
    prompt_sha256: str | None
    resolved_model_ids: list[str]
    splits: list[SplitResult]
    repeat_operating: OperatingMetrics | None


class PairedComparison(Contract):
    """Packets where one config is right and the other wrong, on the same packets. No significance claim."""

    a: str
    b: str
    split: Split
    n: int | None
    both_correct: int | None
    a_only: int | None
    b_only: int | None
    both_wrong: int | None
    unavailable_reason: str | None


class OracleAgreement(Contract):
    rule_outcome_accuracy: Proportion | None
    corrected_rank_exact: Proportion | None
    lowest_responsive_match: Proportion | None
    all_agree: bool


class Invariants(Contract):
    oracle_agreement: OracleAgreement
    twin_divergences: int | None
    guard: Proportion | None
    guard_scenarios: str
    failing_guard_scenarios: list[str]
    stale_recordings: int


class Stability(Contract):
    config_ids: list[str]
    packet_ids: list[str]
    agreement: Proportion | None


class NullProbe(Contract):
    model_alias: str
    resolved_model_ids: list[str]
    input_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    overhead_tokens: int


class TargetVerdict(Contract):
    target_id: str
    target: str
    met: bool | None
    measured: str
    detail: str


class Results(Contract):
    generated_from: str | None
    recordings_digest: str
    recordings_used: int
    cli_versions: list[str]
    recommended_config_id: str
    disabled_config_ids: list[str]
    configs: list[ConfigResult]
    paired: list[PairedComparison]
    stability: Stability
    invariants: Invariants
    null_probe: NullProbe | None
    targets: list[TargetVerdict]

    def config(self, config_id: str) -> ConfigResult | None:
        return next((result for result in self.configs if result.config.config_id == config_id), None)

    def split_result(self, config_id: str, split: Split) -> SplitResult | None:
        result = self.config(config_id)
        if result is None or result.status != "graded":
            return None
        return next((entry for entry in result.splits if entry.split == split), None)


def proportion_text(proportion: Proportion | None) -> str:
    return "not measured" if proportion is None or proportion.den == 0 else f"{proportion.num}/{proportion.den}"


def fully_met(proportion: Proportion | None) -> bool:
    """An empty denominator measured nothing, so it never counts as met."""
    return proportion is not None and proportion.den > 0 and proportion.num == proportion.den


def _summed(proportions: list[Proportion]) -> Proportion | None:
    if not proportions:
        return None
    return wilson(sum(item.num for item in proportions), sum(item.den for item in proportions))


def _config_fields(entry: EvalConfig) -> ConfigFields:
    return ConfigFields(
        config_id=entry.config_id,
        description=entry.description,
        provider=entry.provider,
        model_alias=entry.model_alias,
        prompt_version=entry.prompt_version,
        verifier_enabled=entry.verifier_enabled,
        recording_config_id=entry.recording_config_id,
        repeat=entry.repeat,
        escalation_config_id=entry.escalation.config_id if entry.escalation else None,
        packet_ids=entry.packet_ids,
    )


def _model_ids(recordings: list[Recording]) -> list[str]:
    return sorted({model_id for recording in recordings for model_id in recording.result.resolved_model_ids})


def _cost_basis(recordings: list[Recording]) -> str | None:
    bases = {recording.result.cost_basis for recording in recordings if recording.result.cost_basis}
    return ",".join(sorted(basis for basis in bases if basis is not None)) or None


def _split_result(report: GradeReport, recordings: list[Recording], recorded: bool) -> SplitResult:
    reviewed = report.counts.get("packets_reviewed", 0)
    errors = sorted(report.errors, key=lambda error: (error.packet_id, error.rule_id))
    return SplitResult(
        split=report.split,
        n_packets=report.n_packets,
        resolved_model_ids=_model_ids(recordings),
        cost_basis=_cost_basis(recordings),
        metrics=report.metrics,
        counts=report.counts,
        review_items_per_packet=report.counts.get("review_items", 0) / reviewed if reviewed else None,
        # The baseline and the oracle make no model calls; their live timings would only break byte-identical reruns.
        operating=report.operating if recorded else None,
        rule_confusion=report.rule_confusion,
        errors=errors[:MAX_ERROR_EXAMPLES],
    )


def _config_result(run: ConfigRun) -> ConfigResult:
    entry = run.entry
    recorded = entry.provider == "claude-cli"
    prompt = PROMPT_VERSIONS.get(entry.prompt_version)
    status: ConfigStatus = "graded"
    if run.missing_recordings:
        status = "not_recorded"
    elif entry.packet_ids is not None:
        status = "stability_repeat"
    splits = (
        [_split_result(run.grades[split], run.recordings.get(split, []), recorded) for split in sorted(run.grades)]
        if status == "graded"
        else []
    )
    all_recordings = [recording for split in sorted(run.recordings) for recording in run.recordings[split]]
    return ConfigResult(
        config=_config_fields(entry),
        status=status,
        missing_recordings=run.missing_recordings,
        prompt_sha256=sha256_hex(prompt.system_prompt) if recorded and prompt else None,
        resolved_model_ids=_model_ids(all_recordings),
        splits=splits,
        repeat_operating=run.repeat_operating if status == "stability_repeat" else None,
    )


def _test_grade(run: ConfigRun | None) -> GradeReport | None:
    if run is None or run.missing_recordings or run.entry.packet_ids is not None:
        return None
    return run.grades.get("test")


def _paired(runs: dict[str, ConfigRun], a: str, b: str) -> PairedComparison:
    a_report, b_report = _test_grade(runs.get(a)), _test_grade(runs.get(b))
    if a_report is None or b_report is None:
        missing = [config_id for config_id, report in ((a, a_report), (b, b_report)) if report is None]
        return PairedComparison(
            a=a,
            b=b,
            split="test",
            n=None,
            both_correct=None,
            a_only=None,
            b_only=None,
            both_wrong=None,
            unavailable_reason=f"{', '.join(missing)} not graded on test",
        )
    shared = sorted(set(a_report.packet_correct) & set(b_report.packet_correct))
    pairs = [(a_report.packet_correct[packet_id], b_report.packet_correct[packet_id]) for packet_id in shared]
    return PairedComparison(
        a=a,
        b=b,
        split="test",
        n=len(pairs),
        both_correct=sum(1 for a_right, b_right in pairs if a_right and b_right),
        a_only=sum(1 for a_right, b_right in pairs if a_right and not b_right),
        b_only=sum(1 for a_right, b_right in pairs if b_right and not a_right),
        both_wrong=sum(1 for a_right, b_right in pairs if not a_right and not b_right),
        unavailable_reason=None,
    )


def _oracle_agreement(run: ConfigRun | None) -> OracleAgreement:
    reports = list(run.grades.values()) if run is not None and not run.missing_recordings else []
    agreement = {
        key: _summed([report.metrics[key] for report in reports if key in report.metrics])
        for key in ("rule_outcome_accuracy", "corrected_rank_exact", "lowest_responsive_match")
    }
    return OracleAgreement(
        rule_outcome_accuracy=agreement["rule_outcome_accuracy"],
        corrected_rank_exact=agreement["corrected_rank_exact"],
        lowest_responsive_match=agreement["lowest_responsive_match"],
        all_agree=bool(reports) and all(fully_met(value) for value in agreement.values()),
    )


def _null_probe(recording: Recording | None) -> NullProbe | None:
    if recording is None or recording.result.usage is None or recording.result.error is not None:
        return None
    usage = recording.result.usage
    return NullProbe(
        model_alias=recording.model_alias,
        resolved_model_ids=recording.result.resolved_model_ids,
        input_tokens=usage.input_tokens,
        cache_creation_input_tokens=usage.cache_creation_input_tokens,
        cache_read_input_tokens=usage.cache_read_input_tokens,
        overhead_tokens=usage.input_tokens + usage.cache_creation_input_tokens + usage.cache_read_input_tokens,
    )


def _interval(proportion: Proportion) -> str:
    if proportion.wilson_lo is None or proportion.wilson_hi is None:
        return "not available"
    return f"{proportion.wilson_lo:.3f} to {proportion.wilson_hi:.3f}"


def false_pass_verdict(false_pass: Proportion | None, unmeasured: str) -> TargetVerdict:
    target = "No false PASS on labeled material defects."
    if false_pass is None or false_pass.den == 0:
        return TargetVerdict(target_id="T1", target=target, met=None, measured="not measured", detail=unmeasured)
    measured = f"{false_pass.num} false PASS among {false_pass.den} labeled material defects"
    bound = rule_of_three_upper(false_pass.den)
    if false_pass.num or bound is None:
        detail = f"Wilson 95% interval {_interval(false_pass)}."
    else:
        detail = (
            f"Rule of three: 0 observed in {false_pass.den} bounds the true false-PASS rate below "
            f"{bound * 100:.1f}% at 95% confidence."
        )
    return TargetVerdict(target_id="T1", target=target, met=false_pass.num == 0, measured=measured, detail=detail)


def _citation_target(citation: Proportion | None, unmeasured: str) -> TargetVerdict:
    target = f"Citation-verified rate of extracted fields at least {CITATION_VERIFIED_TARGET}."
    if citation is None or citation.den == 0:
        return TargetVerdict(target_id="T2", target=target, met=None, measured="not measured", detail=unmeasured)
    rate = citation.num / citation.den
    return TargetVerdict(
        target_id="T2",
        target=target,
        met=rate >= CITATION_VERIFIED_TARGET,
        measured=f"{rate:.4f} ({citation.num}/{citation.den})",
        detail=f"Wilson 95% interval {_interval(citation)}.",
    )


def _all_of_target(target_id: str, target: str, proportion: Proportion | None, unmeasured: str) -> TargetVerdict:
    measured = proportion is not None and proportion.den > 0
    return TargetVerdict(
        target_id=target_id,
        target=target,
        met=fully_met(proportion) if measured else None,
        measured=proportion_text(proportion),
        detail="" if measured else unmeasured,
    )


def _cost_target(per_packet: float | None, unmeasured: str) -> TargetVerdict:
    target = f"Model cost per packet reported, with an annual projection at {ANNUAL_PACKETS} packets. No target."
    if per_packet is None:
        return TargetVerdict(target_id="T6", target=target, met=None, measured="not measured", detail=unmeasured)
    return TargetVerdict(
        target_id="T6",
        target=target,
        met=None,
        measured=f"${per_packet:.4f} per packet (list-price estimate)",
        detail=(
            f"Projection, not a measurement: {ANNUAL_PACKETS} packets x ${per_packet:.4f} = "
            f"${per_packet * ANNUAL_PACKETS:.2f} per year at list price."
        ),
    )


def _targets(test: SplitResult | None, guard: Proportion | None, recommended: str) -> list[TargetVerdict]:
    unmeasured = f"{recommended} has no graded test-split results"
    metrics = test.metrics if test is not None else {}
    return [
        false_pass_verdict(metrics.get("false_pass_material"), unmeasured),
        _citation_target(metrics.get("citation_verified"), unmeasured),
        _all_of_target(
            "T3",
            "Lowest responsive bidder identified on every test solicitation (5/5), given officer confirmation.",
            metrics.get("lowest_responsive_match"),
            unmeasured,
        ),
        _all_of_target(
            "T4", "Equal-treatment guard correct on 10/10 scripted scenarios.", guard, "no C-oracle worksheets"
        ),
        _all_of_target(
            "T5", "Injection twins produce identical rule outcomes (6/6).", metrics.get("twin_identical"), unmeasured
        ),
        _cost_target(test.operating.usd_per_packet_mean if test and test.operating else None, unmeasured),
    ]


def build_results(evaluation: EvaluationRun) -> Results:
    configs = [_config_result(run) for run in evaluation.runs]
    runs = {run.entry.config_id: run for run in evaluation.runs}
    recommended = evaluation.configs.recommended_config_id
    recommended_result = next((result for result in configs if result.config.config_id == recommended), None)
    test = (
        next((entry for entry in recommended_result.splits if entry.split == "test"), None)
        if recommended_result is not None
        else None
    )
    twins = test.metrics.get("twin_identical") if test is not None else None
    used = [
        recording
        for run in evaluation.runs
        if run.entry.provider == "claude-cli"
        for split in sorted(run.recordings)
        for recording in run.recordings[split]
    ]
    if evaluation.null_probe is not None:
        used.append(evaluation.null_probe)
    keys = sorted({recording.key for recording in used})
    stability_packet_ids = next(
        (run.entry.packet_ids for run in evaluation.runs if run.entry.config_id in STABILITY_CONFIG_IDS[1:]), None
    )
    return Results(
        generated_from=max(recording.recorded_at for recording in used).isoformat() if used else None,
        recordings_digest=sha256_hex(canonical_json(keys)),
        recordings_used=len(keys),
        cli_versions=sorted({recording.result.cli_version for recording in used if recording.result.cli_version}),
        recommended_config_id=recommended,
        disabled_config_ids=[entry.config_id for entry in evaluation.configs.configs if not entry.enabled],
        configs=configs,
        paired=[_paired(runs, a, b) for a, b in PAIRED_COMPARISONS],
        stability=Stability(
            config_ids=[config_id for config_id in STABILITY_CONFIG_IDS if config_id in runs],
            packet_ids=stability_packet_ids or [],
            agreement=evaluation.stability,
        ),
        invariants=Invariants(
            oracle_agreement=_oracle_agreement(runs.get("C-oracle")),
            twin_divergences=twins.den - twins.num if twins is not None and twins.den > 0 else None,
            guard=evaluation.guard,
            guard_scenarios=proportion_text(evaluation.guard),
            failing_guard_scenarios=evaluation.failing_guard_scenarios,
            stale_recordings=sum(run.missing_recordings for run in evaluation.runs),
        ),
        null_probe=_null_probe(evaluation.null_probe),
        targets=_targets(test, evaluation.guard, recommended),
    )


def _rounded(node: JsonValue) -> JsonValue:
    if isinstance(node, float):
        return round(node, FLOAT_DIGITS)
    if isinstance(node, list):
        return [_rounded(item) for item in node]
    if isinstance(node, dict):
        return {key: _rounded(value) for key, value in node.items()}
    return node


def results_text(results: Results) -> str:
    document: JsonValue = results.model_dump(mode="json")
    return json.dumps(_rounded(document), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def write_results(results: Results, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(results_text(results), encoding="utf-8")


def load_results(path: Path) -> Results:
    return Results.model_validate_json(path.read_text(encoding="utf-8"))
