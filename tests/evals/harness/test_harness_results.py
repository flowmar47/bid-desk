from pathlib import Path

import pytest

from bidesk.evals.baseline import BASELINE_PATH, Baseline, measured_gate_failures
from bidesk.evals.configs import load_eval_configs, open_sources, operative_packet_ids
from bidesk.evals.report import README_PATH, render_report
from bidesk.evals.results import RESULTS_PATH, false_pass_verdict, load_results
from bidesk.evals.run import run_eval
from bidesk.evals.stats import wilson
from tests.evals.harness.harness_builders import (
    BASELINE_ROW,
    ORACLE_ROW,
    REPO_ROOT,
    FakeCliRunner,
    eval_entry,
    record,
    scratch_repo,
    use_fake_cli,
)


def baseline_repo(root: Path) -> Path:
    """The no-model rows only: fast, and graded from the real data with no recordings."""
    return scratch_repo(root, [BASELINE_ROW, ORACLE_ROW], recommended="C0")


def test_results_are_byte_identical_when_rerun_from_the_same_recordings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, eval_entry("C2", "claude-cli", splits=["dev"])], recommended="C2")
    use_fake_cli(monkeypatch, FakeCliRunner())
    record(root)

    run_eval(repo_root=root, gate=False, freeze_baseline=False)
    first = (root / RESULTS_PATH).read_bytes()
    run_eval(repo_root=root, gate=False, freeze_baseline=False)

    assert (root / RESULTS_PATH).read_bytes() == first
    assert load_results(root / RESULTS_PATH).generated_from is not None


def test_a_missing_recording_marks_the_config_not_recorded_without_stopping_the_run(tmp_path: Path) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, eval_entry("C2", "claude-cli", splits=["dev"])], recommended="C2")

    assert run_eval(repo_root=root, gate=False, freeze_baseline=False) == 0

    results = load_results(root / RESULTS_PATH)
    c2, c0 = results.config("C2"), results.config("C0")
    assert c2 is not None and c0 is not None
    assert c2.status == "not_recorded"
    assert c2.missing_recordings == results.invariants.stale_recordings > 0
    assert c0.status == "graded"
    assert results.targets[0].measured == "not measured"


def test_report_check_detects_a_drifted_readme_block(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = baseline_repo(tmp_path)
    run_eval(repo_root=root, gate=False, freeze_baseline=False)
    assert render_report(repo_root=root, check=False) == 0
    assert render_report(repo_root=root, check=True) == 0
    capsys.readouterr()

    readme = root / README_PATH
    readme.write_text(readme.read_text(encoding="utf-8").replace("| C0 |", "| C0 (edited) |"), encoding="utf-8")

    assert render_report(repo_root=root, check=True) == 1
    assert "README.md differs" in capsys.readouterr().out


def test_report_check_fails_on_a_missing_marker_block(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = baseline_repo(tmp_path)
    run_eval(repo_root=root, gate=False, freeze_baseline=False)
    render_report(repo_root=root, check=False)
    (root / README_PATH).write_text("# Scratch\n\nNo results block here.\n", encoding="utf-8")
    capsys.readouterr()

    assert render_report(repo_root=root, check=True) == 1
    assert "has no <!-- results:begin -->" in capsys.readouterr().out


def test_gate_fails_when_the_baseline_was_never_frozen(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = baseline_repo(tmp_path)

    assert run_eval(repo_root=root, gate=True, freeze_baseline=False) == 1
    assert "gate failed: baseline not frozen" in capsys.readouterr().out


def test_gate_reports_a_regression_against_the_frozen_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = baseline_repo(tmp_path)
    run_eval(repo_root=root, gate=False, freeze_baseline=True)
    path = root / BASELINE_PATH
    frozen = Baseline.model_validate_json(path.read_text(encoding="utf-8"))
    results = load_results(root / RESULTS_PATH)
    assert measured_gate_failures(results, frozen) == []

    raised = frozen.model_copy(update={"material_recall": frozen.material_recall + 2})
    path.write_text(raised.model_dump_json(), encoding="utf-8")
    capsys.readouterr()

    assert run_eval(repo_root=root, gate=True, freeze_baseline=False) == 1
    assert (
        f"gate failed: material-defect recall {frozen.material_recall} is more than 1 defect below baseline "
        f"{raised.material_recall}" in capsys.readouterr().out
    )


def test_t1_verdict_states_the_rule_of_three_bound_when_no_false_pass_is_observed() -> None:
    verdict = false_pass_verdict(wilson(0, 43), "unused")

    assert verdict.met is True
    assert "Rule of three: 0 observed in 43" in verdict.detail
    assert "below 7.0% at 95% confidence" in verdict.detail


def test_t1_verdict_fails_with_a_wilson_interval_when_a_false_pass_is_observed() -> None:
    verdict = false_pass_verdict(wilson(1, 43), "unused")

    assert verdict.met is False
    assert verdict.detail.startswith("Wilson 95% interval")


def test_stability_rows_use_the_first_ten_operative_test_packets() -> None:
    configs = load_eval_configs(REPO_ROOT)
    expected = operative_packet_ids(open_sources(REPO_ROOT), "test")[:10]

    for config_id in ("C2-r1", "C2-r2"):
        entry = configs.find(config_id)
        assert entry is not None
        assert entry.packet_ids == expected


def test_stability_repeats_record_new_calls_under_c2_and_replay_in_agreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    packet_ids = operative_packet_ids(open_sources(REPO_ROOT), "test")[:3]
    repeats = [
        eval_entry(
            f"C2-r{repeat}",
            "claude-cli",
            splits=["test"],
            recording_config_id="C2",
            repeat=repeat,
            packet_ids=list(packet_ids),
        )
        for repeat in (1, 2)
    ]
    root = scratch_repo(tmp_path, [eval_entry("C2", "claude-cli", splits=["test"]), *repeats], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner)
    for config_id in ("C2", "C2-r1", "C2-r2"):
        assert record(root, config_id) == 0

    run_eval(repo_root=root, gate=False, freeze_baseline=False)

    results = load_results(root / RESULTS_PATH)
    repeat = results.config("C2-r1")
    assert repeat is not None and repeat.repeat_operating is not None
    assert (repeat.status, repeat.repeat_operating.calls) == ("stability_repeat", 3)
    assert not (root / "evals" / "recordings" / "C2-r1").exists()
    agreement = results.stability.agreement
    assert agreement is not None
    assert (agreement.num, agreement.den) == (3 * 14, 3 * 14)
