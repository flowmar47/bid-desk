from pathlib import Path

import pytest

from bidesk.contracts.provider import Recording
from bidesk.evals.configs import RECORDINGS_PATH
from bidesk.evals.record import null_probe_command
from bidesk.evals.results import RESULTS_PATH, load_results
from bidesk.evals.run import run_eval
from tests.evals.harness.harness_builders import (
    BASELINE_ROW,
    FIXTURE_CLI_VERSION,
    FIXTURE_MODEL_ID,
    FakeCliRunner,
    eval_entry,
    record,
    scratch_repo,
    use_fake_cli,
)

DEV_C2 = eval_entry("C2", "claude-cli", splits=["dev"])
C3 = eval_entry("C3", "claude-cli", model_alias="sonnet", splits=["dev"])
ROUTED_C4 = eval_entry(
    "C4",
    "claude-cli",
    splits=["dev"],
    recording_config_id="C2",
    escalation={"config_id": "C3", "model_alias": "sonnet", "prompt_version": "v2"},
)


def stored(root: Path, config_id: str = "C2") -> list[Recording]:
    return [
        Recording.model_validate_json(path.read_text(encoding="utf-8"))
        for path in sorted((root / RECORDINGS_PATH / config_id).glob("*.json"))
    ]


def test_record_then_replay_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root) == 0
    assert run_eval(repo_root=root, gate=False, freeze_baseline=False) == 0

    results = load_results(root / RESULTS_PATH)
    c2 = results.config("C2")
    assert c2 is not None
    assert (c2.status, c2.missing_recordings) == ("graded", 0)
    assert c2.resolved_model_ids == [FIXTURE_MODEL_ID]
    assert results.recordings_used == runner.calls == len(stored(root))
    assert results.cli_versions == [FIXTURE_CLI_VERSION]
    assert results.invariants.stale_recordings == 0


def test_resume_skips_requests_already_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root, limit=3) == 0
    first_calls = runner.calls
    assert record(root, limit=5) == 0

    assert len(stored(root)) == runner.calls
    assert runner.calls > first_calls
    assert f"reused {first_calls}," in capsys.readouterr().out.splitlines()[-1]


def test_retry_failed_reruns_only_the_failed_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    failing = FakeCliRunner(error=True)
    use_fake_cli(monkeypatch, failing)
    assert record(root, limit=2) == 0
    assert failing.calls == 2
    assert all(recording.result.error for recording in stored(root))

    succeeding = FakeCliRunner()
    use_fake_cli(monkeypatch, succeeding)
    assert record(root, limit=3) == 0
    resumed_calls = succeeding.calls
    assert record(root, limit=3, retry_failed=True) == 0

    retried = succeeding.calls - resumed_calls
    assert retried == 2
    assert not any(recording.result.error for recording in stored(root))


def test_budget_abort_stops_new_calls_and_exits_non_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = FakeCliRunner(cost_usd=0.5)
    use_fake_cli(monkeypatch, runner)

    assert record(root, limit=6, budget_usd=1.0, concurrency=1) == 1

    assert runner.calls == 2
    assert len(stored(root)) == 2
    assert "budget reached" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("config_id", "message"),
    [("C4", "simulated from C2's recordings and makes no new calls"), ("C0", "makes no model calls")],
)
def test_simulated_and_model_free_configs_refuse_to_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    config_id: str,
    message: str,
) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, DEV_C2, C3, ROUTED_C4], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root, config_id) == 2

    assert message in capsys.readouterr().out
    assert runner.calls == 0
    assert not (root / RECORDINGS_PATH).exists()


def test_null_probe_is_saved_and_reported_as_overhead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, DEV_C2], recommended="C2")
    use_fake_cli(monkeypatch, FakeCliRunner())

    assert null_probe_command(repo_root=root) == 0
    assert "input 40, cache creation 2500, cache read 900 tokens" in capsys.readouterr().out
    run_eval(repo_root=root, gate=False, freeze_baseline=False)

    probe = load_results(root / RESULTS_PATH).null_probe
    assert probe is not None
    assert (probe.model_alias, probe.overhead_tokens) == ("haiku", 3440)
