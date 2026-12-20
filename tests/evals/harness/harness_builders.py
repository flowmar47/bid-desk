"""Scratch repositories over the real data, eval config files and a fake claude CLI with canned JSON output."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from pydantic import JsonValue

from bidesk.contracts.provider import Provider
from bidesk.core.providers.claude_cli import ClaudeCLIProvider, CompletedCommand
from bidesk.evals import record as record_module
from bidesk.evals.record import record_command
from bidesk.evals.report import BLOCK_BEGIN, BLOCK_END
from tests.core_extraction.extraction_builders import body_json

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE_MODEL_ID = "fixture-model-small"
FIXTURE_CLI_VERSION = "0.0.0 (fixture cli)"


def eval_entry(config_id: str, provider: str, **fields: JsonValue) -> dict[str, JsonValue]:
    entry: dict[str, JsonValue] = {
        "config_id": config_id,
        "description": f"{config_id} test row",
        "provider": provider,
        "model_alias": "haiku" if provider == "claude-cli" else "none",
        "prompt_version": "v2",
        "splits": ["dev", "test"],
    }
    entry.update(fields)
    return entry


BASELINE_ROW = eval_entry("C0", "regex-baseline", include_twins=True)
ORACLE_ROW = eval_entry("C-oracle", "oracle", include_twins=True)


def scratch_repo(root: Path, configs: list[dict[str, JsonValue]], recommended: str) -> Path:
    """Links the real data and deployment read-only; everything the harness writes stays under `root`."""
    (root / "data").symlink_to(REPO_ROOT / "data")
    (root / "deployments").symlink_to(REPO_ROOT / "deployments")
    write_configs(root, configs, recommended)
    (root / "README.md").write_text(f"# Scratch\n\n{BLOCK_BEGIN}\n{BLOCK_END}\n", encoding="utf-8")
    return root


def write_configs(root: Path, configs: list[dict[str, JsonValue]], recommended: str) -> None:
    path = root / "evals" / "configs.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {"recommended_config_id": recommended, "configs": configs}
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def cli_json(*, cost_usd: float = 0.01, error: bool = False, api_error_status: int | None = None) -> str:
    raw: dict[str, JsonValue] = {
        "type": "result",
        "subtype": "error_during_execution" if error else "success",
        "is_error": error,
        "num_turns": 1,
        "duration_ms": 2000,
        "duration_api_ms": 1500,
        "total_cost_usd": cost_usd,
        "usage": {
            "input_tokens": 40,
            "output_tokens": 600,
            "cache_creation_input_tokens": 2500,
            "cache_read_input_tokens": 900,
        },
        "modelUsage": {FIXTURE_MODEL_ID: {"inputTokens": 40, "costUSD": cost_usd, "costBasis": "list"}},
        "structured_output": None if error else body_json(),
        "result": "",
    }
    if api_error_status is not None:
        raw["api_error_status"] = api_error_status
    return json.dumps(raw)


class FakeCliRunner:
    """Stands in for the claude CLI process and counts the calls that reached it."""

    def __init__(self, *, cost_usd: float = 0.01, error: bool = False) -> None:
        self.cost_usd = cost_usd
        self.error = error
        self.calls = 0

    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls += 1
        return CompletedCommand(0, cli_json(cost_usd=self.cost_usd, error=self.error), "")


def use_fake_cli(
    monkeypatch: pytest.MonkeyPatch,
    runner: FakeCliRunner,
    version_reader: Callable[[], str | None] = lambda: FIXTURE_CLI_VERSION,
) -> None:
    def fake_provider(max_budget_usd_per_call: float) -> Provider:
        return ClaudeCLIProvider(
            max_budget_usd_per_call=max_budget_usd_per_call,
            runner=runner,
            version_reader=version_reader,
            base_environment={"PATH": "/usr/bin", "HOME": "/nonexistent"},
        )

    monkeypatch.setattr(record_module, "make_cli_provider", fake_provider)


def record(
    root: Path,
    config_id: str = "C2",
    *,
    limit: int | None = None,
    budget_usd: float = 10.0,
    concurrency: int = 2,
) -> int:
    return record_command(
        repo_root=root,
        config_id=config_id,
        split=None,
        limit=limit,
        budget_usd=budget_usd,
        concurrency=concurrency,
    )
