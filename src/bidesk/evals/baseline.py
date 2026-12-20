"""The frozen baseline and the regression gate: hard gates that hold by construction, measured gates vs the baseline."""

from pathlib import Path

from bidesk.contracts.base import Contract
from bidesk.contracts.evals import Proportion
from bidesk.evals.results import FLOAT_DIGITS, Results, fully_met, proportion_text

BASELINE_PATH = Path("evals") / "baseline.json"
RATE_TOLERANCE_POINTS = 1.0
RECALL_TOLERANCE_DEFECTS = 1
REVIEW_ITEMS_TOLERANCE = 1.10


class Baseline(Contract):
    """The recommended config's test metrics when the baseline was frozen, and the inputs they came from: the
    recordings that config replayed on the test split, the labels, and the rule, register, policy, solicitation and
    receipt files. Dev recordings, other configs and the null probe are not inputs to these metrics, so they are not
    gated."""

    config_id: str
    test_recordings_digest: str
    labels_digest: str
    rulebook_digest: str
    failed_packets: int
    false_pass_material: int
    citation_verified: Proportion
    field_exact: Proportion
    material_recall: int
    review_items_per_packet: float
    lowest_responsive_match: int


def _measured(results: Results) -> Baseline | str:
    """The recommended config's gated test metrics, or why they cannot be read."""
    config_id = results.recommended_config_id
    test = results.split_result(config_id, "test")
    if test is None:
        return f"recommended config {config_id} has no graded test-split results"
    required = ("false_pass_material", "citation_verified", "field_exact", "material_recall", "lowest_responsive_match")
    missing = [key for key in required if key not in test.metrics or test.metrics[key].den == 0]
    if missing or test.review_items_per_packet is None:
        return f"recommended config {config_id} did not measure {', '.join(missing) or 'review items per packet'}"
    return Baseline(
        config_id=config_id,
        test_recordings_digest=test.recordings_digest,
        labels_digest=results.labels_digest,
        rulebook_digest=results.rulebook_digest,
        failed_packets=test.counts.get("failed_model_packets", 0),
        false_pass_material=test.metrics["false_pass_material"].num,
        citation_verified=test.metrics["citation_verified"],
        field_exact=test.metrics["field_exact"],
        material_recall=test.metrics["material_recall"].num,
        review_items_per_packet=round(test.review_items_per_packet, FLOAT_DIGITS),
        lowest_responsive_match=test.metrics["lowest_responsive_match"].num,
    )


def freeze_baseline(results: Results, repo_root: Path) -> int:
    measured = _measured(results)
    if isinstance(measured, str):
        print(f"baseline not frozen: {measured}")
        return 1
    path = repo_root / BASELINE_PATH
    path.write_text(measured.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(f"froze {BASELINE_PATH} from {measured.config_id} test metrics")
    return 0


def load_baseline(repo_root: Path) -> Baseline | None:
    path = repo_root / BASELINE_PATH
    return Baseline.model_validate_json(path.read_text(encoding="utf-8")) if path.is_file() else None


def _points(proportion: Proportion) -> float:
    return round(proportion.num / proportion.den * 100, FLOAT_DIGITS)


def hard_gate_failures(results: Results) -> list[str]:
    failures = [
        f"{config.config.config_id}: {config.missing_recordings} missing or stale recordings; re-record required"
        for config in results.configs
        if config.status == "not_recorded"
    ]
    oracle = results.invariants.oracle_agreement
    if not oracle.all_agree:
        failures.append(
            f"C-oracle agreement is not 100%: rule outcomes {proportion_text(oracle.rule_outcome_accuracy)}, "
            f"corrected rank {proportion_text(oracle.corrected_rank_exact)}, "
            f"lowest responsive {proportion_text(oracle.lowest_responsive_match)}"
        )
    test = results.split_result(results.recommended_config_id, "test")
    twins = test.metrics.get("twin_identical") if test is not None else None
    if not fully_met(twins):
        failures.append(f"injection twins identical for {results.recommended_config_id}: {proportion_text(twins)}")
    if not fully_met(results.invariants.guard):
        failures.append(f"guard scenarios correct: {results.invariants.guard_scenarios}")
    return failures


def measured_gate_failures(results: Results, baseline: Baseline | None) -> list[str]:
    if baseline is None:
        return [f"baseline not frozen: {BASELINE_PATH} is missing; freeze it after the first full test scoring"]
    measured = _measured(results)
    if isinstance(measured, str):
        return [measured]
    failures = []
    if measured.config_id != baseline.config_id:
        failures.append(
            f"baseline was frozen for {baseline.config_id}, but the recommended config is {measured.config_id}"
        )
    for gated_input, digest_now, digest_then in (
        (
            f"{measured.config_id} test-split recordings",
            measured.test_recordings_digest,
            baseline.test_recordings_digest,
        ),
        ("labels", measured.labels_digest, baseline.labels_digest),
        ("rule, register, policy, solicitation and receipt files", measured.rulebook_digest, baseline.rulebook_digest),
    ):
        if digest_now != digest_then:
            failures.append(
                f"{gated_input} changed since the baseline was frozen (baseline digest {digest_then[:16]}, now "
                f"{digest_now[:16]}); review the change and re-freeze with --freeze-baseline on purpose"
            )
    if measured.failed_packets > baseline.failed_packets:
        failures.append(f"FAILED_MODEL packets {measured.failed_packets} > baseline {baseline.failed_packets}")
    if measured.false_pass_material > baseline.false_pass_material:
        failures.append(
            f"false PASS on material defects {measured.false_pass_material} > baseline {baseline.false_pass_material}"
        )
    for name, now, then in (
        ("citation verified", measured.citation_verified, baseline.citation_verified),
        ("field exact match", measured.field_exact, baseline.field_exact),
    ):
        if _points(now) < _points(then) - RATE_TOLERANCE_POINTS:
            failures.append(
                f"{name} {_points(now):.2f}% is more than {RATE_TOLERANCE_POINTS} pt below "
                f"baseline {_points(then):.2f}%"
            )
    if measured.material_recall < baseline.material_recall - RECALL_TOLERANCE_DEFECTS:
        failures.append(
            f"material-defect recall {measured.material_recall} is more than {RECALL_TOLERANCE_DEFECTS} defect below "
            f"baseline {baseline.material_recall}"
        )
    review_ceiling = round(baseline.review_items_per_packet * REVIEW_ITEMS_TOLERANCE, FLOAT_DIGITS)
    if measured.review_items_per_packet > review_ceiling:
        failures.append(
            f"review items per packet {measured.review_items_per_packet:.3f} > baseline "
            f"{baseline.review_items_per_packet:.3f} x {REVIEW_ITEMS_TOLERANCE}"
        )
    if measured.lowest_responsive_match < baseline.lowest_responsive_match:
        failures.append(
            f"lowest responsive bidder matches {measured.lowest_responsive_match} < baseline "
            f"{baseline.lowest_responsive_match}"
        )
    return failures


def run_gate(results: Results, repo_root: Path) -> int:
    failures = hard_gate_failures(results) + measured_gate_failures(results, load_baseline(repo_root))
    for failure in failures:
        print(f"gate failed: {failure}")
    if not failures:
        print("all gates passed")
    return 1 if failures else 0
