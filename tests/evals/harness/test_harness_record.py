import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from bidesk.contracts.evals import PacketReview
from bidesk.contracts.provider import (
    ExtractionRequest,
    Provider,
    ProviderUnavailable,
    Recording,
    RunConfig,
    Sources,
)
from bidesk.core.pipeline import review_packet
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers import FakeProvider, RecordingStore
from bidesk.core.providers.claude_cli import CompletedCommand
from bidesk.evals import record as record_module
from bidesk.evals.configs import RECORDINGS_PATH
from bidesk.evals.record import BudgetedRecordingProvider, CallRefused, MixedRecordings, null_probe_command
from bidesk.evals.results import RESULTS_PATH, load_results
from bidesk.evals.run import run_eval
from tests.core_extraction.extraction_builders import body_json, make_packet, make_result, make_solicitation
from tests.evals.harness.harness_builders import (
    BASELINE_ROW,
    FIXTURE_CLI_VERSION,
    FIXTURE_MODEL_ID,
    FakeCliRunner,
    cli_json,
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


class TimingOutCliRunner(FakeCliRunner):
    """A call that reached the model and timed out: a model outcome with unknown cost."""

    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls += 1
        raise subprocess.TimeoutExpired(command, timeout_seconds)


class LoggedOutCliRunner(FakeCliRunner):
    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls += 1
        return CompletedCommand(1, "", "Not logged in")


class OtherModelCliRunner(FakeCliRunner):
    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls += 1
        return CompletedCommand(0, cli_json().replace(FIXTURE_MODEL_ID, "fixture-model-other"), "")


class RateLimitedCliRunner(FakeCliRunner):
    """Every call is throttled: the CLI reports HTTP 429 at about no cost, as after its own retries or at once."""

    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls += 1
        return CompletedCommand(1, cli_json(cost_usd=0.0, error=True, api_error_status=429), "")


class RefusedAsSuccessCliRunner(FakeCliRunner):
    """Every call comes back as a success whose reply is a usage-limit notice: no model named, nothing billed."""

    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls += 1
        frame = json.loads(cli_json(cost_usd=0.0))
        frame.update(modelUsage={}, structured_output=None, result="You have reached a usage limit")
        frame["usage"] = dict.fromkeys(frame["usage"], 0)
        return CompletedCommand(0, json.dumps(frame), "")


def updated_after_first_read() -> Callable[[], str]:
    """A version reader for a binary another session updates after the run's first call."""
    reads: list[str] = []

    def read_version() -> str:
        reads.append("read")
        return FIXTURE_CLI_VERSION if len(reads) == 1 else "0.0.1 (updated fixture cli)"

    return read_version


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


def test_a_recorded_model_failure_is_a_result_and_is_never_called_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    failing = TimingOutCliRunner()
    use_fake_cli(monkeypatch, failing)
    assert record(root, limit=2) == 0
    assert failing.calls == 2
    assert [recording.result.error for recording in stored(root)] == ["timed out after 600s"] * 2
    assert "$1.5000 of $10.00 budget (2 call(s) of unknown cost counted at the $0.75 per-call cap)" in (
        capsys.readouterr().out
    )

    succeeding = FakeCliRunner()
    use_fake_cli(monkeypatch, succeeding)
    assert record(root, limit=2) == 0
    assert succeeding.calls == 0
    assert all(recording.result.error for recording in stored(root))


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
    assert record(root, limit=1) == 0

    assert null_probe_command(repo_root=root) == 0
    output = capsys.readouterr().out
    assert f"CLI {FIXTURE_CLI_VERSION}): input 40, cache creation 2500, cache read 900 tokens" in output
    run_eval(repo_root=root, gate=False, freeze_baseline=False)

    probe = load_results(root / RESULTS_PATH).null_probe
    assert probe is not None
    assert (probe.model_alias, probe.overhead_tokens) == ("haiku", 3440)


def test_calls_of_unknown_cost_are_charged_the_per_call_cap_against_the_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = TimingOutCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root, limit=6, budget_usd=1.0, concurrency=1) == 1
    assert runner.calls == 2


def test_a_rate_limit_is_not_recorded_and_stops_the_run_with_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = RateLimitedCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root, limit=4, concurrency=1) == 3

    assert runner.calls == 1
    assert not (root / RECORDINGS_PATH / "C2").exists()
    output = capsys.readouterr().out
    assert "new calls 1, reused 0, failed 0; list-price estimate $0.0000" in output
    assert "stopped: rate limited (HTTP 429): throttling measures the account, not the model" in output


@pytest.mark.parametrize("concurrency", [1, 3])
def test_a_refusal_reported_as_success_is_not_recorded_or_repaired_and_stops_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], concurrency: int
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = RefusedAsSuccessCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root, limit=6, concurrency=concurrency) == 3

    assert runner.calls <= concurrency
    assert not (root / RECORDINGS_PATH / "C2").exists()
    assert "claude reported success without a model's usage" in capsys.readouterr().out


def test_concurrent_rate_limited_calls_are_none_of_them_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    use_fake_cli(monkeypatch, RateLimitedCliRunner())

    assert record(root, limit=6, concurrency=3) == 3
    assert not (root / RECORDINGS_PATH / "C2").exists()


def test_a_cli_updated_mid_run_is_caught_by_the_identity_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner, version_reader=updated_after_first_read())

    assert record(root, limit=3, concurrency=1) == 4

    assert runner.calls == 2
    assert [recording.result.cli_version for recording in stored(root)] == [FIXTURE_CLI_VERSION]
    assert "on CLI 0.0.1 (updated fixture cli), but the saved recordings name" in capsys.readouterr().out


def test_an_unreadable_cli_version_stops_the_run_before_any_call_with_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner, version_reader=lambda: None)

    assert record(root, limit=3, concurrency=1) == 3

    assert runner.calls == 0
    assert not (root / RECORDINGS_PATH / "C2").exists()
    assert "stopped: could not read the claude CLI version" in capsys.readouterr().out


def test_a_call_that_never_reached_the_model_stops_the_run_unrecorded_with_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = LoggedOutCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert record(root, limit=4, concurrency=1) == 3

    assert runner.calls == 1
    assert not (root / RECORDINGS_PATH / "C2").exists()
    output = capsys.readouterr().out
    assert "new calls 1, reused 0, failed 0; list-price estimate $0.7500" in output
    assert "stopped: claude exited 1 without a result: Not logged in; nothing was recorded" in output


def test_an_unexpected_error_prints_the_summary_stops_new_calls_and_exits_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner)
    reviewed: list[str] = []

    def review_then_break(packet_id: str, provider: Provider, config: RunConfig, sources: Sources) -> PacketReview:
        reviewed.append(packet_id)
        if len(reviewed) == 1:
            raise ValueError("odd model output")
        return review_packet(packet_id, provider, config, sources)

    monkeypatch.setattr(record_module, "review_packet", review_then_break)

    assert record(root, limit=3, concurrency=1) == 4

    assert runner.calls == 0
    output = capsys.readouterr().out
    assert "new calls 0, reused 0, failed 0; list-price estimate $0.0000" in output
    assert "stopped by an error: ValueError: odd model output; 3 packet(s) not finished" in output


def test_a_result_from_a_different_model_is_not_saved_into_the_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [DEV_C2], recommended="C2")
    use_fake_cli(monkeypatch, FakeCliRunner())
    assert record(root, limit=1) == 0
    saved = len(stored(root))

    other = OtherModelCliRunner()
    use_fake_cli(monkeypatch, other)
    assert record(root, limit=3, concurrency=1) == 4

    assert other.calls == 1
    assert len(stored(root)) == saved
    assert "resolved [fixture-model-other]" in capsys.readouterr().out


def budgeted(inner: Provider, root: Path) -> BudgetedRecordingProvider:
    return BudgetedRecordingProvider(inner, RecordingStore(root), budget_usd=10.0, max_budget_usd_per_call=0.75)


def request_for(packet_id: str) -> ExtractionRequest:
    return build_extraction_request(
        make_packet(packet_id),
        make_solicitation(),
        config_id="C2",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version="v2",
    )


def test_a_different_cli_version_is_refused_and_stops_the_run_while_a_timeout_on_the_same_cli_saves(
    tmp_path: Path,
) -> None:
    timeout = make_result(None, error="timed out after 600s").model_copy(update={"resolved_model_ids": []})
    inner = FakeProvider(
        {
            "PKT-A": make_result(body_json()),
            "PKT-B": timeout,
            "PKT-C": make_result(body_json()).model_copy(update={"cli_version": "0.0.1 (newer fixture cli)"}),
            "PKT-D": make_result(body_json()),
        }
    )
    provider = budgeted(inner, tmp_path)
    provider.extract(request_for("PKT-A"))
    provider.extract(request_for("PKT-B"))
    with pytest.raises(MixedRecordings, match=r"on CLI 0\.0\.1 \(newer fixture cli\)"):
        provider.extract(request_for("PKT-C"))
    with pytest.raises(CallRefused):
        provider.extract(request_for("PKT-D"))
    assert sorted(recording.packet_id for recording in RecordingStore(tmp_path).iter_config("C2")) == [
        "PKT-A",
        "PKT-B",
    ]
    assert len(inner.requests) == 3


def test_a_result_without_a_cli_version_is_never_accepted_as_an_identity(tmp_path: Path) -> None:
    inner = FakeProvider(
        {
            "PKT-A": make_result(body_json()).model_copy(update={"cli_version": None}),
            "PKT-B": make_result(body_json()),
        }
    )
    provider = budgeted(inner, tmp_path)
    with pytest.raises(ProviderUnavailable, match="no CLI version"):
        provider.extract(request_for("PKT-A"))
    with pytest.raises(CallRefused):
        provider.extract(request_for("PKT-B"))
    assert list(RecordingStore(tmp_path).iter_config("C2")) == []


def test_a_failed_null_probe_never_replaces_the_last_good_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, DEV_C2], recommended="C2")
    use_fake_cli(monkeypatch, FakeCliRunner())
    assert record(root, limit=1) == 0
    assert null_probe_command(repo_root=root) == 0
    [probe_path] = (root / RECORDINGS_PATH / "null-probe").glob("*.json")
    good_probe = probe_path.read_text(encoding="utf-8")

    use_fake_cli(monkeypatch, TimingOutCliRunner())
    assert null_probe_command(repo_root=root) == 1
    use_fake_cli(monkeypatch, LoggedOutCliRunner())
    assert null_probe_command(repo_root=root) == 3

    assert probe_path.read_text(encoding="utf-8") == good_probe


def test_the_null_probe_needs_recordings_to_match_and_makes_no_call_without_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, DEV_C2, C3, ROUTED_C4], recommended="C4")
    runner = FakeCliRunner()
    use_fake_cli(monkeypatch, runner)

    assert null_probe_command(repo_root=root) == 2

    assert runner.calls == 0
    assert "C2 has no recordings for the probe to match; record C2 first" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("runner", "version_reader", "mismatch"),
    [
        (FakeCliRunner(), lambda: "0.0.1 (other fixture cli)", "on ['0.0.1 (other fixture cli)']"),
        (OtherModelCliRunner(), lambda: FIXTURE_CLI_VERSION, "resolved ['fixture-model-other']"),
    ],
)
def test_a_null_probe_on_another_cli_or_model_than_the_recordings_is_not_saved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runner: FakeCliRunner,
    version_reader: Callable[[], str | None],
    mismatch: str,
) -> None:
    root = scratch_repo(tmp_path, [BASELINE_ROW, DEV_C2, C3, ROUTED_C4], recommended="C4")
    use_fake_cli(monkeypatch, FakeCliRunner())
    assert record(root, limit=1) == 0
    assert null_probe_command(repo_root=root) == 0
    [probe_path] = (root / RECORDINGS_PATH / "null-probe").glob("*.json")
    good_probe = probe_path.read_text(encoding="utf-8")

    use_fake_cli(monkeypatch, runner, version_reader=version_reader)
    assert null_probe_command(repo_root=root) == 1

    output = capsys.readouterr().out
    assert mismatch in output
    assert f"but C2's recordings name ['{FIXTURE_MODEL_ID}'] on ['{FIXTURE_CLI_VERSION}']; not saved" in output
    assert probe_path.read_text(encoding="utf-8") == good_probe
