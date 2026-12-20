"""The recording path: one headless `claude -p` call per request, isolated from any project or user configuration."""

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import JsonValue, ValidationError

from bidesk.contracts.base import canonical_json
from bidesk.contracts.provider import RECORDED_RAW_KEYS, ExtractionRequest, ProviderName, ProviderResult
from bidesk.contracts.results import Usage
from bidesk.core.providers.json_objects import JSON_OBJECT

DEFAULT_TIMEOUT_SECONDS = 600.0
TELEMETRY_OPT_OUT = {"DO_NOT_TRACK": "1", "DISABLE_TELEMETRY": "1"}


@dataclass(frozen=True)
class CompletedCommand:
    returncode: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand: ...


def run_subprocess(
    command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
) -> CompletedCommand:
    completed = subprocess.run(
        command, input=stdin, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout_seconds, check=False
    )
    return CompletedCommand(completed.returncode, completed.stdout, completed.stderr)


def read_installed_version(executable: str = "claude") -> str | None:
    try:
        completed = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def result_object(stdout: str) -> dict[str, JsonValue] | None:
    """The CLI's result object. Tolerates warning lines before the JSON and a stream-json event list."""
    decoder = json.JSONDecoder()
    line_starts = [0] + [index + 1 for index, character in enumerate(stdout) if character == "\n"]
    for start in line_starts:
        if stdout[start : start + 1] not in ("{", "["):
            continue
        try:
            document, _ = decoder.raw_decode(stdout, start)
        except json.JSONDecodeError:
            continue
        candidates = document if isinstance(document, list) else [document]
        results = [item for item in candidates if isinstance(item, dict) and item.get("type") == "result"]
        if results:
            return JSON_OBJECT.validate_python(results[-1])
        if isinstance(document, dict):
            return JSON_OBJECT.validate_python(document)
    return None


def _whole_number(node: JsonValue) -> int:
    return node if isinstance(node, int) and not isinstance(node, bool) else 0


def _usage(node: JsonValue) -> Usage | None:
    if not isinstance(node, dict):
        return None
    return Usage(
        input_tokens=_whole_number(node.get("input_tokens")),
        output_tokens=_whole_number(node.get("output_tokens")),
        cache_creation_input_tokens=_whole_number(node.get("cache_creation_input_tokens")),
        cache_read_input_tokens=_whole_number(node.get("cache_read_input_tokens")),
    )


def _structured(node: JsonValue) -> dict[str, JsonValue] | None:
    if isinstance(node, str):
        try:
            node = JSON_OBJECT.validate_json(node)
        except ValidationError:
            return None
    return node if isinstance(node, dict) else None


def _cost_basis(model_usage: JsonValue) -> str | None:
    if not isinstance(model_usage, dict):
        return None
    bases = {entry.get("costBasis") for entry in model_usage.values() if isinstance(entry, dict)}
    return ",".join(sorted(basis for basis in bases if isinstance(basis, str))) or None


class ClaudeCLIProvider:
    """Runs `claude -p` in a fresh empty directory with tools, MCP, slash commands and settings disabled.

    The user prompt goes on stdin. Only RECORDED_RAW_KEYS survive into the result: the CLI's raw object also carries
    session ids and credential metadata that must never be stored. Model and process failures come back as
    ProviderResult.error; this provider does not raise on them.
    """

    name: ProviderName = "claude-cli"

    def __init__(
        self,
        *,
        max_budget_usd_per_call: float,
        executable: str = "claude",
        runner: CommandRunner = run_subprocess,
        version_reader: Callable[[], str | None] | None = None,
        base_environment: Mapping[str, str] | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.max_budget_usd_per_call = max_budget_usd_per_call
        self.executable = executable
        self.runner = runner
        self.version_reader = version_reader or (lambda: read_installed_version(executable))
        self.base_environment = base_environment if base_environment is not None else os.environ
        self.timeout_seconds = timeout_seconds
        self._cli_version: str | None = None
        self._version_read = False

    @property
    def cli_version(self) -> str | None:
        if not self._version_read:
            self._cli_version = self.version_reader()
            self._version_read = True
        return self._cli_version

    def command(self, request: ExtractionRequest) -> list[str]:
        command = [
            self.executable,
            "-p",
            "--model",
            request.model_alias,
            "--output-format",
            "json",
            "--tools",
            "",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--setting-sources",
            "",
            "--system-prompt",
            request.system_prompt,
        ]
        if request.json_schema is not None:
            command += ["--json-schema", canonical_json(request.json_schema).decode()]
        return [*command, "--max-budget-usd", f"{self.max_budget_usd_per_call:g}"]

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        environment = {**self.base_environment, **TELEMETRY_OPT_OUT}
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="bidesk-claude-") as empty_directory:
            try:
                completed = self.runner(
                    self.command(request),
                    stdin=request.user_prompt,
                    env=environment,
                    cwd=Path(empty_directory),
                    timeout_seconds=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired:
                completed = CompletedCommand(-1, "", f"timed out after {self.timeout_seconds:g}s")
            except OSError as error:
                completed = CompletedCommand(-1, "", f"could not start {self.executable}: {error}")
        wall_ms = round((time.monotonic() - started) * 1000)
        return self.parse(completed, wall_ms)

    def parse(self, completed: CompletedCommand, wall_ms: int) -> ProviderResult:
        raw_object = result_object(completed.stdout)
        if raw_object is None:
            detail = completed.stderr.strip()[-500:] or "no JSON result on stdout"
            return ProviderResult(
                structured=None,
                raw={},
                resolved_model_ids=[],
                usage=None,
                cost_usd=None,
                cost_basis=None,
                duration_api_ms=None,
                wall_ms=wall_ms,
                cli_version=self.cli_version,
                error=f"claude exited {completed.returncode}: {detail}",
            )
        raw = {key: raw_object[key] for key in RECORDED_RAW_KEYS if key in raw_object}
        subtype = raw.get("subtype")
        error: str | None = None
        if isinstance(subtype, str) and "budget" in subtype:
            error = f"per-call budget cap of ${self.max_budget_usd_per_call:g} reached ({subtype})"
        elif raw.get("is_error") is True or (subtype is not None and subtype != "success"):
            error = f"claude reported an error (subtype {subtype}, api_error_status {raw.get('api_error_status')})"
        elif completed.returncode != 0:
            error = f"claude exited {completed.returncode}"
        model_usage = raw.get("modelUsage")
        total_cost = raw.get("total_cost_usd")
        duration_api_ms = raw.get("duration_api_ms")
        return ProviderResult(
            structured=_structured(raw.get("structured_output")),
            raw=raw,
            resolved_model_ids=list(model_usage) if isinstance(model_usage, dict) else [],
            usage=_usage(raw.get("usage")),
            cost_usd=float(total_cost)
            if isinstance(total_cost, int | float) and not isinstance(total_cost, bool)
            else None,
            cost_basis=_cost_basis(model_usage),
            duration_api_ms=duration_api_ms
            if isinstance(duration_api_ms, int) and not isinstance(duration_api_ms, bool)
            else None,
            wall_ms=wall_ms,
            cli_version=self.cli_version,
            error=error,
        )
