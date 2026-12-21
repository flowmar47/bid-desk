import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import JsonValue

from bidesk.cli import build_parser
from bidesk.contracts.evals import Split
from bidesk.contracts.provider import ProviderResult, Recording
from bidesk.evals.baseline import BASELINE_PATH, Baseline, measured_gate_failures
from bidesk.evals.configs import EvalConfig, EvalConfigFile, load_eval_configs, open_sources, operative_packet_ids
from bidesk.evals.graders import grade
from bidesk.evals.report import README_PATH, iteration_log, render_report, results_markdown
from bidesk.evals.results import (
    ERROR_EXAMPLES_PER_CLASS,
    RESULTS_PATH,
    ConfigRun,
    EvaluationRun,
    Results,
    build_results,
    false_pass_verdict,
    load_results,
)
from bidesk.evals.run import run_eval
from bidesk.evals.stats import wilson
from tests.evals.graders.grader_builders import (
    NO_TEXT,
    PacketRun,
    defect,
    expect,
    labels_for,
    packet_id,
    packet_label,
    result,
    worksheet,
)
from tests.evals.harness.harness_builders import (
    BASELINE_ROW,
    FIXTURE_CLI_VERSION,
    FIXTURE_MODEL_ID,
    ORACLE_ROW,
    REPO_ROOT,
    FakeCliRunner,
    eval_entry,
    record,
    scratch_repo,
    use_fake_cli,
    write_configs,
)

HELPER_MODEL_ID = "fixture-model-helper"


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


def recording_paths(root: Path, config_id: str) -> list[Path]:
    return sorted((root / "evals" / "recordings" / config_id).glob("*.json"))


def edit_recording(path: Path, **result_update: JsonValue) -> None:
    """Rewrites one stored recording's result in place, keeping its request key: a re-recorded or edited response."""
    document = json.loads(path.read_text(encoding="utf-8"))
    document["result"].update(result_update)
    path.write_text(json.dumps(document), encoding="utf-8")


def edit_first_recording(root: Path, config_id: str, **result_update: JsonValue) -> None:
    edit_recording(recording_paths(root, config_id)[0], **result_update)


def recorded_dev_repo(root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = scratch_repo(root, [BASELINE_ROW, eval_entry("C2", "claude-cli", splits=["dev"])], recommended="C2")
    use_fake_cli(monkeypatch, FakeCliRunner())
    record(repo)
    return repo


def evaluate(root: Path) -> tuple[int, Results]:
    status = run_eval(repo_root=root, gate=False, freeze_baseline=False)
    return status, load_results(root / RESULTS_PATH)


@pytest.mark.parametrize("edited", ["solicitation", "receipt_log"])
def test_a_solicitation_or_receipt_edit_moves_the_rule_inputs_digest_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edited: str
) -> None:
    root = recorded_dev_repo(tmp_path, monkeypatch)
    # The scratch repo links the real data read-only, so this test edits its own copy.
    (root / "data").unlink()
    shutil.copytree(REPO_ROOT / "data", root / "data")
    _, before = evaluate(root)

    solicitations = sorted((root / "data" / "solicitations").glob("*.json"))
    path = solicitations[0] if edited == "solicitation" else root / "data" / "receipt_log.json"
    # Whitespace only: the rules read the same values, so only the fingerprint of the bytes can tell.
    path.write_bytes(path.read_bytes() + b"\n")
    _, after = evaluate(root)

    assert after.rulebook_digest != before.rulebook_digest
    assert (after.labels_digest, after.recordings_digest) == (before.labels_digest, before.recordings_digest)


def test_the_recordings_digest_changes_when_a_response_changes_under_the_same_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = recorded_dev_repo(tmp_path, monkeypatch)
    _, before = evaluate(root)

    edit_first_recording(root, "C2", cost_usd=0.5)
    _, after = evaluate(root)

    assert after.recordings_used == before.recordings_used
    assert after.recordings_digest != before.recordings_digest
    assert (after.labels_digest, after.rulebook_digest) == (before.labels_digest, before.rulebook_digest)


def test_eval_fails_when_one_recordings_directory_mixes_cli_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = recorded_dev_repo(tmp_path, monkeypatch)
    edit_first_recording(root, "C2", cli_version="0.0.1 (other fixture cli)")
    capsys.readouterr()

    status, results = evaluate(root)

    assert status == 1
    assert results.mixed_recording_directories() == ["C2"]
    assert "recordings directory C2 mixes resolved models or CLI versions" in capsys.readouterr().out


def test_a_missing_recording_shared_by_two_configs_counts_once_as_stale(tmp_path: Path) -> None:
    ablation = eval_entry("A1", "claude-cli", splits=["dev"], recording_config_id="C2", verifier_enabled=False)
    root = scratch_repo(
        tmp_path, [BASELINE_ROW, eval_entry("C2", "claude-cli", splits=["dev"]), ablation], recommended="C2"
    )

    _, results = evaluate(root)

    c2, a1 = results.config("C2"), results.config("A1")
    assert c2 is not None and a1 is not None
    assert a1.missing_recordings == c2.missing_recordings == results.invariants.stale_recordings > 0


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
    # A baseline frozen from other test-split recordings, labels or rule files fails, naming the input, until it is
    # re-frozen on purpose.
    for field, name in (
        ("test_recordings_digest", "C0 test-split recordings"),
        ("labels_digest", "labels"),
        ("rulebook_digest", "rule, register, policy, solicitation and receipt files"),
    ):
        elsewhere = frozen.model_copy(update={field: "0" * 64})
        assert [failure.split(" (")[0] for failure in measured_gate_failures(results, elsewhere)] == [
            f"{name} changed since the baseline was frozen"
        ]
    # One more FAILED_MODEL packet than the baseline fails, even though every quality metric is unchanged.
    document = json.loads(results.model_dump_json())
    test_split = next(entry for entry in document["configs"] if entry["config"]["config_id"] == "C0")["splits"]
    next(entry for entry in test_split if entry["split"] == "test")["counts"]["failed_model_packets"] += 1
    more_failed = Results.model_validate(document)
    assert measured_gate_failures(more_failed, frozen) == [
        f"FAILED_MODEL packets {frozen.failed_packets + 1} > baseline {frozen.failed_packets}"
    ]


def test_t1_verdict_states_the_rule_of_three_bound_when_no_false_pass_is_observed() -> None:
    verdict = false_pass_verdict(wilson(0, 43), "unused", failed_packets=2, material_on_failed_packets=3)

    assert verdict.met is True
    assert verdict.measured == ("0 false PASS among 43 graded material defects (3 on FAILED_MODEL packets not graded)")
    assert "Rule of three: 0 observed in 43" in verdict.detail
    assert "below 7.0% at 95% confidence" in verdict.detail
    assert "2 FAILED_MODEL packets were excluded from grading." in verdict.detail


def test_t1_verdict_fails_with_a_wilson_interval_when_a_false_pass_is_observed() -> None:
    verdict = false_pass_verdict(wilson(1, 43), "unused", failed_packets=0, material_on_failed_packets=0)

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
    assert (agreement.packets_identical, agreement.packets_compared, agreement.excluded_packet_ids) == (3, 3, [])
    assert agreement.status_flip_packet_ids == []
    assert agreement.rule_pairs_identical == agreement.rule_pairs_compared


def hand_graded_results(
    classes: list[str], recordings: dict[Split, list[Recording]] | None = None, null_probe: Recording | None = None
) -> Results:
    """C2 graded on a hand-built split of one solicitation: one false PASS per packet, of the given defect class."""
    packet_ids = [packet_id(number) for number in range(1, len(classes) + 1)]
    labels = labels_for(
        [
            packet_label(packet, {"R02": expect("SECURITY_INSUFFICIENT")}, injected=[defect(defect_class, "R02")])
            for packet, defect_class in zip(packet_ids, classes, strict=True)
        ]
    )
    sheet = worksheet([PacketRun(packet, [result("SECURITY_SUFFICIENT")]) for packet in packet_ids])
    entry = EvalConfig(
        config_id="C2",
        description="hand",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version="v2",
        splits=["test"],
    )
    report = grade("C2", "test", [sheet], [], labels, NO_TEXT)
    return build_results(
        EvaluationRun(
            configs=EvalConfigFile(recommended_config_id="C2", configs=[entry]),
            runs=[ConfigRun(entry=entry, grades={"test": report}, recordings=recordings or {})],
            guard=None,
            failing_guard_scenarios=[],
            stability=None,
            null_probe=null_probe,
            labels_digest="labels",
            rulebook_digest="rulebook",
        )
    )


def test_error_analysis_counts_every_error_by_class_and_samples_each_class() -> None:
    results = hand_graded_results(["late_class"] * 8 + ["other_class"] * 4)

    test = results.split_result("C2", "test")
    assert test is not None
    assert (test.error_total, test.error_counts_by_class) == (12, {"late_class": 8, "other_class": 4})
    assert len(test.errors) == ERROR_EXAMPLES_PER_CLASS + 4
    markdown = results_markdown(results)
    assert f"### late_class (8 counted, {8 - ERROR_EXAMPLES_PER_CLASS} left out of the list)" in markdown
    assert "### other_class (4 counted, 0 left out of the list)" in markdown


def test_an_all_of_target_measured_over_fewer_items_than_agreed_is_not_met() -> None:
    results = hand_graded_results(["late_class"])

    lowest = next(target for target in results.targets if target.target_id == "T3")
    assert (lowest.met, lowest.measured) == (False, "1/1")
    assert lowest.detail == "Measured over 1, not the agreed 5."


@pytest.mark.parametrize(
    "update",
    [{"resolved_model_ids": [FIXTURE_MODEL_ID, HELPER_MODEL_ID]}, {"cli_version": None}],
    ids=["another model-id set", "unreadable cli version"],
)
def test_a_directory_with_another_model_id_set_or_an_unreadable_cli_version_is_mixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, update: dict[str, JsonValue]
) -> None:
    root = recorded_dev_repo(tmp_path, monkeypatch)
    edit_first_recording(root, "C2", **update)

    status, results = evaluate(root)

    assert (status, results.mixed_recording_directories()) == (1, ["C2"])


def test_a_directory_whose_recordings_all_name_the_same_model_id_pair_is_not_mixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = recorded_dev_repo(tmp_path, monkeypatch)
    for path in recording_paths(root, "C2"):
        edit_recording(path, resolved_model_ids=[HELPER_MODEL_ID, FIXTURE_MODEL_ID])
    # A result naming no model, as a timeout does, is ignored for the model-id check.
    edit_first_recording(root, "C2", resolved_model_ids=[])

    status, results = evaluate(root)

    assert (status, results.mixed_recording_directories()) == (0, [])
    assert results.recording_directories[0].cli_versions == [FIXTURE_CLI_VERSION]


def fictional_recording(packet: str, config_id: str, cost_usd: float = 0.01) -> Recording:
    return Recording(
        key=f"key-{config_id}-{packet}",
        config_id=config_id,
        model_alias="haiku",
        prompt_version="v2",
        system_prompt_sha256="system",
        user_prompt_sha256=f"user-{packet}",
        json_schema_sha256="schema",
        packet_id=packet,
        packet_sha256=f"sha-{packet}",
        repeat=0,
        recorded_at=datetime(2099, 1, 1, tzinfo=UTC),
        result=ProviderResult(
            structured=None,
            raw={},
            resolved_model_ids=[FIXTURE_MODEL_ID],
            usage=None,
            cost_usd=cost_usd,
            cost_basis=None,
            duration_api_ms=None,
            wall_ms=0,
            cli_version=FIXTURE_CLI_VERSION,
            error=None,
        ),
    )


def test_the_gated_recordings_digest_covers_only_what_the_config_replayed_on_the_test_split() -> None:
    test_call = fictional_recording(packet_id(1), "C2")
    dev_call = fictional_recording(packet_id(2), "C2")

    def digests(test: Recording, dev: Recording, probe: Recording | None) -> tuple[str, str]:
        results = hand_graded_results(["late_class"], {"test": [test], "dev": [dev]}, probe)
        split = results.split_result("C2", "test")
        assert split is not None
        return split.recordings_digest, results.recordings_digest

    frozen_test, frozen_all = digests(test_call, dev_call, None)
    # A re-recorded dev call and a new null probe move the whole-eval digest but not the test split's.
    later_test, later_all = digests(
        test_call, fictional_recording(packet_id(2), "C2", 0.5), fictional_recording("probe", "null-probe")
    )
    assert (later_test, later_all != frozen_all) == (frozen_test, True)
    # A re-recorded test call moves it.
    assert digests(fictional_recording(packet_id(1), "C2", 0.5), dev_call, None)[0] != frozen_test


def dev_baseline_repo(root: Path) -> Path:
    return scratch_repo(root, [eval_entry("C0", "regex-baseline", splits=["dev"])], recommended="C0")


def test_eval_check_writes_nothing_and_fails_when_the_committed_results_are_out_of_date(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = dev_baseline_repo(tmp_path)
    run_eval(repo_root=root, gate=False, freeze_baseline=False)
    committed = (root / RESULTS_PATH).read_bytes()
    capsys.readouterr()

    assert run_eval(repo_root=root, gate=False, freeze_baseline=False, check=True) == 0
    assert f"{RESULTS_PATH} matches" in capsys.readouterr().out

    # configs.yaml edited and committed without re-running eval: the published fields no longer match the config.
    write_configs(root, [eval_entry("C0", "regex-baseline", splits=["dev"], description="edited")], "C0")
    assert run_eval(repo_root=root, gate=False, freeze_baseline=False, check=True) == 1
    assert f"{RESULTS_PATH} differs" in capsys.readouterr().out
    assert (root / RESULTS_PATH).read_bytes() == committed

    # The gate reads the rebuilt results, and still nothing is written.
    assert run_eval(repo_root=root, gate=True, freeze_baseline=False, check=True) == 1
    assert "gate failed: baseline not frozen" in capsys.readouterr().out
    assert (root / RESULTS_PATH).read_bytes() == committed
    assert not (root / BASELINE_PATH).exists()

    (root / RESULTS_PATH).unlink()
    assert run_eval(repo_root=root, gate=False, freeze_baseline=False, check=True) == 1
    assert f"{RESULTS_PATH} differs" in capsys.readouterr().out
    assert not (root / RESULTS_PATH).exists()


def test_eval_refuses_check_together_with_freeze_baseline() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["eval", "--check", "--freeze-baseline"])


def table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def test_iteration_log_shows_effort_dev_api_time_and_rule_outcome_accuracy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iteration = eval_entry("dev-iter-3", "claude-cli", splits=["dev"], effort="low")
    root = scratch_repo(tmp_path, [iteration], recommended="dev-iter-3")
    use_fake_cli(monkeypatch, FakeCliRunner())
    assert record(root, "dev-iter-3") == 0
    _, results = evaluate(root)

    lines = iteration_log(results).splitlines()

    header = table_cells(next(line for line in lines if line.startswith("| Iteration |")))
    row = dict(zip(header, table_cells(next(line for line in lines if line.startswith("| dev-iter-3 |"))), strict=True))
    assert row["Effort"] == "low"
    assert re.fullmatch(r"\d+\.\d% \(\d+/[1-9]\d*\)", row["Rule outcome accuracy"])
    # The fake CLI reports 1,500 ms of API time for its one call per packet.
    assert re.fullmatch(r"1,500 / 1,500 \(n=[1-9]\d*; 0 calls without API ms\)", row["Dev API ms p50 / p95"])
