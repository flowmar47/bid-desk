"""The recording path: one headless `claude -p` call per request.

The child runs in a fresh empty directory with tools, MCP, slash commands and settings files disabled, and with an
allowlisted environment: no endpoint, effort, session, subagent or telemetry variable is inherited from the parent.
The account logged in under HOME is still the one that answers.
"""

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
from bidesk.contracts.provider import (
    RECORDED_RAW_KEYS,
    ExtractionRequest,
    ProviderName,
    ProviderResult,
    ProviderUnavailable,
)
from bidesk.contracts.results import Usage
from bidesk.core.providers.json_objects import JSON_OBJECT

DEFAULT_TIMEOUT_SECONDS = 600.0
INHERITED_VARIABLES = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM")
# shortcut: remote feature flags and the CLI's other nonessential traffic are not pinned, so a flag can change CLI
# behaviour between runs on one version without the identity check seeing it; the committed dev and test recordings were
# all made under this allowlist. Pin them only together with re-recording every config.
PINNED_VARIABLES = {"DO_NOT_TRACK": "1", "DISABLE_TELEMETRY": "1", "DISABLE_AUTOUPDATER": "1"}
RATE_LIMITED_STATUS = 429
# shortcut: this subtype for the CLI giving up on structured output is unverified (no live run produced one); if
# the CLI names it otherwise, a schema give-up raises ProviderUnavailable and stops the run with exit 3 instead of
# being recorded as a model failure. No recorded call, the test split included, has produced one; confirm it from
# the first live give-up and update this constant and its test if it differs.
SCHEMA_GIVE_UP_SUBTYPE = "error_max_structured_output_retries"
# Nested objects are allowlisted too: unknown account or routing fields would otherwise be stored whole.
RECORDED_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
RECORDED_OUTPUT_DETAIL_KEYS = ("thinking_tokens",)
RECORDED_MODEL_USAGE_KEYS = (
    "inputTokens",
    "outputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
    "thinkingTokens",
    "costUSD",
    "costBasis",
)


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


def child_environment(base: Mapping[str, str]) -> dict[str, str]:
    return {**{name: base[name] for name in INHERITED_VARIABLES if name in base}, **PINNED_VARIABLES}


def read_installed_version(executable: str, environment: dict[str, str]) -> str | None:
    try:
        completed = subprocess.run(
            [executable, "--version"], env=environment, capture_output=True, text=True, timeout=30, check=False
        )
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


def _integer(node: JsonValue) -> int | None:
    return node if isinstance(node, int) and not isinstance(node, bool) else None


def _usage(node: JsonValue) -> Usage | None:
    if not isinstance(node, dict):
        return None
    return Usage(
        input_tokens=_integer(node.get("input_tokens")) or 0,
        output_tokens=_integer(node.get("output_tokens")) or 0,
        cache_creation_input_tokens=_integer(node.get("cache_creation_input_tokens")) or 0,
        cache_read_input_tokens=_integer(node.get("cache_read_input_tokens")) or 0,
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


def _scalars(node: JsonValue, keys: tuple[str, ...]) -> dict[str, JsonValue]:
    if not isinstance(node, dict):
        return {}
    return {key: node[key] for key in keys if isinstance(node.get(key), int | float | str)}


def _recorded_usage(node: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(node, dict):
        return {}
    usage = _scalars(node, RECORDED_USAGE_KEYS)
    details = _scalars(node.get("output_tokens_details"), RECORDED_OUTPUT_DETAIL_KEYS)
    return {**usage, "output_tokens_details": details} if details else usage


def _recorded_model_usage(node: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(node, dict):
        return {}
    return {model_id: _scalars(entry, RECORDED_MODEL_USAGE_KEYS) for model_id, entry in node.items()}


def recorded_raw(raw_object: dict[str, JsonValue], *, failed: bool) -> dict[str, JsonValue]:
    """Only RECORDED_RAW_KEYS, with usage and modelUsage allowlisted again. A failed call keeps no result text: that
    is where API error messages, request ids and account details would sit."""
    raw = {key: raw_object[key] for key in RECORDED_RAW_KEYS if key in raw_object and not (failed and key == "result")}
    if "usage" in raw:
        raw["usage"] = _recorded_usage(raw["usage"])
    if "modelUsage" in raw:
        raw["modelUsage"] = _recorded_model_usage(raw["modelUsage"])
    return raw


def model_failure(subtype: JsonValue, api_error_status: JsonValue) -> str | None:
    """The fixed error text for a failed call that is a model outcome (contracts section 6), else None."""
    if api_error_status == RATE_LIMITED_STATUS:
        return f"rate limited (HTTP {RATE_LIMITED_STATUS})"
    if subtype == SCHEMA_GIVE_UP_SUBTYPE:
        return f"schema failure: the CLI stopped retrying structured output ({SCHEMA_GIVE_UP_SUBTYPE})"
    return None


class ClaudeCLIProvider:
    """Runs `claude -p` in a fresh empty directory with tools, MCP, slash commands and settings files disabled.

    The user prompt goes on stdin. Only RECORDED_RAW_KEYS survive into the result: the CLI's raw object also carries
    session ids and credential metadata that must never be stored. Model outcomes (an answer, a timeout, a rate
    limit, a structured-output give-up) are returned, failures with a fixed error text; a recording run still stops
    on a rate limit without saving it. Anything else, including an unreadable CLI version, a missing binary, a failed
    login, the per-call budget cap, an exit without a result object and a success that names no model or bills no
    output tokens, raises ProviderUnavailable and is never recorded.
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
        self.environment = child_environment(base_environment if base_environment is not None else os.environ)
        self.version_reader = version_reader or (lambda: read_installed_version(executable, self.environment))
        self.timeout_seconds = timeout_seconds

    def _installed_version(self) -> str:
        # Read before every call, not once per run: another claude process on the machine can update the installed
        # binary mid-run, and the recorder's identity check sees that only if each result names the binary that
        # answered it. shortcut: an update in the milliseconds between this read and the child's start goes unseen;
        # read the version again after the call if a run must prove it.
        version = self.version_reader()
        if version is None:
            raise ProviderUnavailable(f"could not read the {self.executable} CLI version, which every recording names")
        return version

    def command(self, request: ExtractionRequest) -> list[str]:
        command = [self.executable, "-p", "--model", request.model_alias]
        if request.effort is not None:
            command += ["--effort", request.effort]
        command += [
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
        cli_version = self._installed_version()
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="bidesk-claude-") as empty_directory:
            try:
                completed = self.runner(
                    self.command(request),
                    stdin=request.user_prompt,
                    env=self.environment,
                    cwd=Path(empty_directory),
                    timeout_seconds=self.timeout_seconds,
                )
            except subprocess.TimeoutExpired:
                return self._timed_out(round((time.monotonic() - started) * 1000), cli_version)
            except OSError as error:
                raise ProviderUnavailable(f"could not start {self.executable}: {error.strerror or error}") from error
        return self.parse(completed, round((time.monotonic() - started) * 1000), cli_version)

    def _timed_out(self, wall_ms: int, cli_version: str) -> ProviderResult:
        return ProviderResult(
            structured=None,
            raw={},
            resolved_model_ids=[],
            usage=None,
            cost_usd=None,
            cost_basis=None,
            duration_api_ms=None,
            wall_ms=wall_ms,
            cli_version=cli_version,
            error=f"timed out after {self.timeout_seconds:g}s",
        )

    def _unavailable(self, completed: CompletedCommand, subtype: JsonValue, api_error_status: JsonValue) -> str:
        if isinstance(subtype, str) and "budget" in subtype:
            return f"per-call budget cap of ${self.max_budget_usd_per_call:g} stopped the call ({subtype})"
        return (
            f"claude reported an error that is not a model outcome (exit {completed.returncode}, subtype {subtype}, "
            f"api_error_status {api_error_status})"
        )

    def parse(self, completed: CompletedCommand, wall_ms: int, cli_version: str) -> ProviderResult:
        raw_object = result_object(completed.stdout)
        if raw_object is None:
            # No result object means no model outcome was reported. A crash after generation looks the same, so it
            # stops the run for a person to look at rather than being recorded as a model failure.
            last_line = (completed.stderr.strip().splitlines() or ["no output"])[-1][-200:]
            raise ProviderUnavailable(f"claude exited {completed.returncode} without a result: {last_line}")
        subtype = raw_object.get("subtype")
        api_error_status = raw_object.get("api_error_status")
        failed = raw_object.get("is_error") is True or subtype != "success" or completed.returncode != 0
        error = model_failure(subtype, api_error_status) if failed else None
        if failed and error is None:
            raise ProviderUnavailable(self._unavailable(completed, subtype, api_error_status))
        raw = recorded_raw(raw_object, failed=failed)
        model_usage = raw.get("modelUsage")
        resolved_model_ids = list(model_usage) if isinstance(model_usage, dict) else []
        usage = _usage(raw.get("usage"))
        if not failed and (not resolved_model_ids or usage is None or usage.output_tokens <= 0):
            # A refusal the CLI reports as success (a usage limit shown as the reply, say) names no model or bills no
            # output. Read as an answer it would become a schema failure and a paid repair call on every packet.
            raise ProviderUnavailable("claude reported success without a model's usage; no model answered")
        total_cost = raw.get("total_cost_usd")
        return ProviderResult(
            structured=_structured(raw.get("structured_output")),
            raw=raw,
            resolved_model_ids=resolved_model_ids,
            usage=usage,
            cost_usd=float(total_cost)
            if isinstance(total_cost, int | float) and not isinstance(total_cost, bool)
            else None,
            cost_basis=_cost_basis(model_usage),
            duration_api_ms=_integer(raw.get("duration_api_ms")),
            wall_ms=wall_ms,
            cli_version=cli_version,
            error=error,
            cli_turns=_integer(raw.get("num_turns")),
        )
