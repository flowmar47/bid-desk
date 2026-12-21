"""Every report row recorded through the fake CLI, replayed and rendered: the path a real eval takes."""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from pydantic import JsonValue

from bidesk.evals.configs import open_sources, operative_packet_ids
from bidesk.evals.report import (
    EVAL_REPORT_PATH,
    ITERATION_LOG_PATH,
    README_PATH,
    RESULTS_MARKDOWN_PATH,
    format_scorecard,
    readme_block,
    render_report,
)
from bidesk.evals.results import RESULTS_PATH, Results, load_results
from bidesk.evals.run import run_eval
from tests.evals.harness.harness_builders import (
    BASELINE_ROW,
    FIXTURE_MODEL_ID,
    ORACLE_ROW,
    REPO_ROOT,
    FakeCliRunner,
    eval_entry,
    record,
    scratch_repo,
    use_fake_cli,
)

GENERATED_FILES = (RESULTS_MARKDOWN_PATH, EVAL_REPORT_PATH, ITERATION_LOG_PATH, README_PATH)
# Generated sentences report measurements only; none may claim use beyond the offline eval.
CLAIM_WORDS = ("deployed", "deployment", "users", "production", "impact")


@dataclass(frozen=True)
class ReplayedRepo:
    root: Path
    results: Results
    calls_recorded: int
    calls_after_eval: int


def report_rows() -> list[dict[str, JsonValue]]:
    stability_packets = operative_packet_ids(open_sources(REPO_ROOT), "test")[:3]
    test_only: dict[str, JsonValue] = {"splits": ["test"], "include_twins": True}
    escalation: dict[str, JsonValue] = {"config_id": "C3", "model_alias": "sonnet", "prompt_version": "v2"}
    return [
        BASELINE_ROW,
        ORACLE_ROW,
        eval_entry("C2", "claude-cli", **test_only),
        eval_entry("C3", "claude-cli", model_alias="sonnet", **test_only),
        eval_entry("C4", "claude-cli", recording_config_id="C2", escalation=escalation, **test_only),
        eval_entry("A1", "claude-cli", recording_config_id="C2", verifier_enabled=False, **test_only),
        *(
            eval_entry(
                f"C2-r{repeat}",
                "claude-cli",
                splits=["test"],
                recording_config_id="C2",
                repeat=repeat,
                packet_ids=list[JsonValue](stability_packets),
            )
            for repeat in (1, 2)
        ),
        eval_entry("dev-iter-10", "claude-cli", splits=["dev"]),
        eval_entry("dev-iter-2", "claude-cli", splits=["dev"]),
    ]


def refuse_process(*arguments: object, **options: object) -> None:
    raise AssertionError(f"harness tests must not start processes: {arguments}")


@pytest.fixture(scope="module")
def replayed(tmp_path_factory: pytest.TempPathFactory) -> ReplayedRepo:
    root = scratch_repo(tmp_path_factory.mktemp("replayed"), report_rows(), recommended="C2")
    runner = FakeCliRunner()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(subprocess, "run", refuse_process)
        use_fake_cli(monkeypatch, runner)
        for config_id in ("C2", "C3", "C2-r1", "C2-r2"):
            assert record(root, config_id, concurrency=4) == 0
        recorded = runner.calls
        run_eval(repo_root=root, gate=False, freeze_baseline=False)
        assert render_report(repo_root=root, check=False) == 0
    return ReplayedRepo(
        root=root, results=load_results(root / RESULTS_PATH), calls_recorded=recorded, calls_after_eval=runner.calls
    )


def test_routed_and_ablation_rows_replay_with_no_new_calls(replayed: ReplayedRepo) -> None:
    for config_id in ("C4", "A1"):
        config = replayed.results.config(config_id)
        assert config is not None
        assert (config.status, config.missing_recordings) == ("graded", 0)
    assert replayed.calls_after_eval == replayed.calls_recorded


def test_paired_tables_cover_every_comparison_on_test(replayed: ReplayedRepo) -> None:
    pairs = {(comparison.a, comparison.b): comparison for comparison in replayed.results.paired}
    for pair in (("C0", "C2"), ("C2", "C3"), ("C2", "C4"), ("C2", "A1")):
        packets = pairs[pair].n
        assert packets is not None and packets > 0
    assert pairs[("C1", "C2")].unavailable_reason == "C1 not graded on test"


def test_recommended_config_has_target_verdicts_and_operating_metrics(replayed: ReplayedRepo) -> None:
    test = replayed.results.split_result("C2", "test")
    assert test is not None and test.operating is not None
    assert test.resolved_model_ids == [FIXTURE_MODEL_ID]
    assert test.operating.calls > 0
    assert all(target.measured != "not measured" for target in replayed.results.targets)


def test_report_renders_and_checks_clean_from_results_alone(replayed: ReplayedRepo) -> None:
    assert render_report(repo_root=replayed.root, check=True) == 0
    rendered = {path: (replayed.root / path).read_text(encoding="utf-8") for path in GENERATED_FILES}

    assert rendered[EVAL_REPORT_PATH].startswith("> **FICTIONAL.**")
    assert "## Operating metrics, test split" in rendered[RESULTS_MARKDOWN_PATH]
    assert "| C2-r1 |" not in rendered[README_PATH]
    assert "| C-oracle |" not in rendered[README_PATH]
    for text in rendered.values():
        assert FIXTURE_MODEL_ID not in text
        assert not any(word in text.lower() for word in CLAIM_WORDS)


def test_readme_notes_say_a_replaying_row_equals_its_source_only_when_every_figure_matches(
    replayed: ReplayedRepo,
) -> None:
    """The fixture's C4 escalates every packet and its A1 differs from C2; copying C2's figures onto both, with
    no escalation, is the case the notes must call equal."""
    block = readme_block(replayed.results)

    assert "C4 escalated packets to C3: 42 on test." in block
    assert "every C4 figure" not in block
    assert "A1 replays C2 with the citation verifier off and differs from it" in block

    c2_test = replayed.results.split_result("C2", "test")
    assert c2_test is not None and c2_test.operating is not None
    not_escalated = c2_test.model_copy(
        update={"operating": c2_test.operating.model_copy(update={"escalated_packets": 0})}
    )
    equal = replayed.results.model_copy(
        update={
            "configs": [
                config.model_copy(update={"splits": [not_escalated]})
                if config.config.config_id in ("C4", "A1")
                else config
                for config in replayed.results.configs
            ]
        }
    )
    equal_block = readme_block(equal)

    assert "C4 escalated packets to C3: 0 on test, so every C4 figure is the C2 figure it replays." in equal_block
    assert (
        "A1 replays C2 with the citation verifier off and matches it on every metric and count on test" in equal_block
    )


def test_iteration_log_lists_dev_iterations_in_numeric_order(replayed: ReplayedRepo) -> None:
    log = (replayed.root / ITERATION_LOG_PATH).read_text(encoding="utf-8")

    assert "No dev iterations recorded yet." not in log
    assert log.index("| dev-iter-2 |") < log.index("| dev-iter-10 |")


def test_scorecard_shows_the_recorded_rows(replayed: ReplayedRepo) -> None:
    scorecard = format_scorecard(replayed.root / RESULTS_PATH)

    assert scorecard.startswith("Test-split scorecard")
    assert FIXTURE_MODEL_ID in scorecard
    assert any(line.startswith("C1 ") and line.endswith("not run") for line in scorecard.splitlines())
