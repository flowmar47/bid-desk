import json
import re
import subprocess
from pathlib import Path

import pytest
from pydantic import JsonValue

from bidesk.contracts.base import canonical_json
from bidesk.contracts.provider import RECORDED_RAW_KEYS, ExtractionRequest, ProviderUnavailable
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers import RecordingStore
from bidesk.core.providers.claude_cli import (
    ClaudeCLIProvider,
    CompletedCommand,
    read_installed_version,
    result_object,
)
from tests.core_extraction.extraction_builders import body_json, make_packet, make_solicitation

FIXTURE_MODEL_ID = "fixture-model-haiku"
FIXTURE_CLI_VERSION = "0.0.0 (fixture cli)"
POLLUTED_ENVIRONMENT = {
    "PATH": "/usr/bin",
    "HOME": "/home/test",
    "LANG": "C.UTF-8",
    "ANTHROPIC_BASE_URL": "http://gateway.invalid",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "fixture-model-remapped",
    "CLAUDE_EFFORT": "max",
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "CLAUDE_CODE_SUBAGENT_MODEL": "fixture-model-subagent",
    "CLAUDE_CODE_SESSION_ID": "session-from-parent",
    "MAX_THINKING_TOKENS": "64000",
    "DISABLE_AUTOUPDATER": "0",
    "DO_NOT_TRACK": "0",
}
# Values that must never reach a recording: a local path, a request id, an email and a uuid.
LEAKY_TEXT = (
    "OAuth error at /Users/fixture-person/.claude/credentials for fixture.person@example.invalid "
    "(request_id req_011FIXTURE, session 11111111-2222-3333-4444-555555555555)"
)


LIMIT_TEXT = "You have reached a usage limit for this fixture account"
NO_TOKENS: dict[str, JsonValue] = {
    "input_tokens": 0,
    "output_tokens": 0,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 0,
}


def v2_request(prompt_version: str = "v2") -> ExtractionRequest:
    return build_extraction_request(
        make_packet(),
        make_solicitation(),
        config_id="C2",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version=prompt_version,
    )


def cli_raw(**overrides: JsonValue) -> dict[str, JsonValue]:
    raw: dict[str, JsonValue] = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "num_turns": 2,
        "stop_reason": "end_turn",
        "duration_ms": 4100,
        "duration_api_ms": 3900,
        "total_cost_usd": 0.0123,
        "usage": {
            "input_tokens": 12,
            "output_tokens": 800,
            "cache_creation_input_tokens": 3000,
            "cache_read_input_tokens": 0,
            "output_tokens_details": {"thinking_tokens": 300},
            "service_tier": "standard",
            "inference_geo": "fixture-geo",
            "fallback_credit": None,
            "iterations": [{"note": "fixture-iteration"}],
        },
        "modelUsage": {
            FIXTURE_MODEL_ID: {
                "inputTokens": 12,
                "costUSD": 0.0123,
                "costBasis": "list",
                "provider": "fixture-provider",
                "contextWindow": 1000000,
            }
        },
        "structured_output": body_json(),
        "result": "",
        "session_id": "11111111-2222-3333-4444-555555555555",
        "uuid": "66666666-7777-8888-9999-000000000000",
        "credential_expires_at": "2027-01-01T00:00:00Z",
        "permission_denials": [],
    }
    raw.update(overrides)
    return raw


class FakeRunner:
    def __init__(self, completed: CompletedCommand) -> None:
        self.completed = completed
        self.calls: list[tuple[list[str], str, dict[str, str], Path, list[Path]]] = []

    def __call__(
        self, command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        self.calls.append((command, stdin, env, cwd, list(cwd.iterdir())))
        return self.completed


def provider_for(runner: FakeRunner) -> ClaudeCLIProvider:
    return ClaudeCLIProvider(
        max_budget_usd_per_call=0.75,
        runner=runner,
        version_reader=lambda: FIXTURE_CLI_VERSION,
        base_environment=POLLUTED_ENVIRONMENT,
    )


def answering(**overrides: JsonValue) -> FakeRunner:
    return FakeRunner(CompletedCommand(0, json.dumps(cli_raw(**overrides)), ""))


def test_command_line_isolates_the_cli_and_passes_the_user_prompt_on_stdin() -> None:
    runner = answering()
    request = v2_request()
    provider_for(runner).extract(request)
    command, stdin, _, cwd, contents = runner.calls[0]
    assert command == [
        "claude", "-p", "--model", "haiku", "--output-format", "json", "--tools", "", "--no-session-persistence",
        "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "", "--system-prompt",
        request.system_prompt, "--json-schema", canonical_json(request.json_schema).decode(),
        "--max-budget-usd", "0.75",
    ]  # fmt: skip
    assert stdin == request.user_prompt
    assert contents == []
    assert not cwd.exists()


def test_the_child_gets_only_the_allowlisted_environment_and_the_pinned_opt_outs() -> None:
    runner = answering()
    provider_for(runner).extract(v2_request())
    assert runner.calls[0][2] == {
        "PATH": "/usr/bin",
        "HOME": "/home/test",
        "LANG": "C.UTF-8",
        "DO_NOT_TRACK": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_AUTOUPDATER": "1",
    }


def test_the_version_check_runs_with_the_child_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, str]] = []

    def fake_run(command: list[str], *, env: dict[str, str], **options: object) -> subprocess.CompletedProcess[str]:
        seen.append(env)
        return subprocess.CompletedProcess(command, 0, stdout=f"{FIXTURE_CLI_VERSION}\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    provider = ClaudeCLIProvider(
        max_budget_usd_per_call=0.75, runner=answering(), base_environment=POLLUTED_ENVIRONMENT
    )
    assert provider.extract(v2_request()).cli_version == FIXTURE_CLI_VERSION
    assert seen == [provider.environment]
    assert read_installed_version("claude", {"PATH": "/usr/bin"}) == FIXTURE_CLI_VERSION


def test_effort_is_passed_on_the_command_line_only_when_set() -> None:
    runner = answering()
    provider_for(runner).extract(v2_request().model_copy(update={"effort": "low"}))
    command = runner.calls[0][0]
    assert command[command.index("--effort") + 1] == "low"
    provider_for(runner).extract(v2_request())
    assert "--effort" not in runner.calls[1][0]


def test_free_form_request_omits_the_schema_flag() -> None:
    runner = answering(structured_output=None, result="{}")
    provider_for(runner).extract(v2_request("v1"))
    assert "--json-schema" not in runner.calls[0][0]


def test_raw_keeps_only_allowlisted_keys_and_maps_usage_cost_models_and_turns() -> None:
    result = provider_for(answering()).extract(v2_request())
    assert set(result.raw) <= set(RECORDED_RAW_KEYS)
    for secret in ("session_id", "uuid", "credential_expires_at", "permission_denials"):
        assert secret not in result.raw
        assert secret not in result.model_dump_json()
    assert result.raw["usage"] == {
        "input_tokens": 12,
        "output_tokens": 800,
        "cache_creation_input_tokens": 3000,
        "cache_read_input_tokens": 0,
        "output_tokens_details": {"thinking_tokens": 300},
    }
    assert result.raw["modelUsage"] == {FIXTURE_MODEL_ID: {"inputTokens": 12, "costUSD": 0.0123, "costBasis": "list"}}
    assert result.structured == body_json()
    assert result.resolved_model_ids == [FIXTURE_MODEL_ID]
    assert result.cost_usd == 0.0123
    assert result.cost_basis == "list"
    assert result.duration_api_ms == 3900
    assert result.usage is not None
    assert result.usage.cache_creation_input_tokens == 3000
    assert result.cli_version == FIXTURE_CLI_VERSION
    assert result.cli_turns == 2
    assert result.error is None


def test_a_regeneration_inside_the_cli_shows_as_more_turns() -> None:
    assert provider_for(answering(num_turns=3)).extract(v2_request()).cli_turns == 3


def test_the_cli_version_is_read_before_every_call_so_an_update_mid_run_shows() -> None:
    versions = iter([FIXTURE_CLI_VERSION, "0.0.1 (updated fixture cli)"])
    provider = ClaudeCLIProvider(
        max_budget_usd_per_call=0.75, runner=answering(), version_reader=lambda: next(versions)
    )
    first = provider.extract(v2_request())
    second = provider.extract(v2_request())
    assert (first.cli_version, second.cli_version) == (FIXTURE_CLI_VERSION, "0.0.1 (updated fixture cli)")


def test_an_unreadable_cli_version_raises_provider_unavailable_before_the_call() -> None:
    runner = answering()
    provider = ClaudeCLIProvider(max_budget_usd_per_call=0.75, runner=runner, version_reader=lambda: None)
    with pytest.raises(ProviderUnavailable, match="could not read the claude CLI version"):
        provider.extract(v2_request())
    assert runner.calls == []


def test_warning_lines_and_stream_event_lists_are_tolerated() -> None:
    assert result_object("Warning: no stdin data received\n" + json.dumps(cli_raw())) is not None
    events = [{"type": "system", "session_id": "x"}, cli_raw()]
    parsed = result_object(json.dumps(events))
    assert parsed is not None
    assert parsed["subtype"] == "success"


@pytest.mark.parametrize(
    ("completed", "message"),
    [
        (CompletedCommand(1, "", "Not logged in"), "claude exited 1 without a result: Not logged in"),
        (CompletedCommand(1, "error: unknown option '--effort'\n", ""), "claude exited 1 without a result: no output"),
        (
            CompletedCommand(1, json.dumps(cli_raw(is_error=True, api_error_status=401, result=LEAKY_TEXT)), ""),
            "not a model outcome (exit 1, subtype success, api_error_status 401)",
        ),
        (
            CompletedCommand(1, json.dumps(cli_raw(subtype="error_during_execution", is_error=True)), ""),
            "not a model outcome (exit 1, subtype error_during_execution, api_error_status None)",
        ),
        (
            CompletedCommand(1, json.dumps(cli_raw(subtype="error_max_budget_usd", is_error=True)), ""),
            "per-call budget cap of $0.75 stopped the call (error_max_budget_usd)",
        ),
        (
            CompletedCommand(0, json.dumps(cli_raw(modelUsage={}, structured_output=None, result=LIMIT_TEXT)), ""),
            "claude reported success without a model's usage",
        ),
        (
            CompletedCommand(0, json.dumps(cli_raw(usage=NO_TOKENS, structured_output=None, result=LIMIT_TEXT)), ""),
            "claude reported success without a model's usage",
        ),
        (
            CompletedCommand(0, json.dumps(cli_raw(usage=None, api_error_status=429, result=LIMIT_TEXT)), ""),
            "claude reported success without a model's usage",
        ),
        (
            CompletedCommand(0, json.dumps(cli_raw(is_error=True, api_error_status=529)), ""),
            "not a model outcome (exit 0, subtype success, api_error_status 529)",
        ),
    ],
)
def test_calls_that_never_produced_a_model_outcome_raise_provider_unavailable(
    completed: CompletedCommand, message: str
) -> None:
    with pytest.raises(ProviderUnavailable, match=re.escape(message)):
        provider_for(FakeRunner(completed)).extract(v2_request())


def test_a_missing_executable_raises_provider_unavailable() -> None:
    def missing(
        command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        raise FileNotFoundError(2, "No such file or directory")

    provider = ClaudeCLIProvider(
        max_budget_usd_per_call=0.75, runner=missing, version_reader=lambda: FIXTURE_CLI_VERSION
    )
    with pytest.raises(ProviderUnavailable, match="could not start claude: No such file or directory"):
        provider.extract(v2_request())


def test_a_timeout_is_a_model_outcome_with_a_fixed_error_and_unknown_cost() -> None:
    def timing_out(
        command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        raise subprocess.TimeoutExpired(command, timeout_seconds, stderr=f"stuck in {cwd}")

    provider = ClaudeCLIProvider(
        max_budget_usd_per_call=0.75, runner=timing_out, version_reader=lambda: FIXTURE_CLI_VERSION
    )
    result = provider.extract(v2_request())
    assert result.error == "timed out after 600s"
    assert (result.cost_usd, result.structured, result.raw, result.cli_turns) == (None, None, {}, None)
    assert result.cli_version == FIXTURE_CLI_VERSION


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"is_error": True, "api_error_status": 429, "result": LEAKY_TEXT}, "rate limited (HTTP 429)"),
        (
            {"is_error": True, "subtype": "error_max_structured_output_retries", "result": LEAKY_TEXT},
            "schema failure: the CLI stopped retrying structured output (error_max_structured_output_retries)",
        ),
    ],
)
def test_a_model_failure_is_returned_with_a_fixed_error_and_nothing_identifying(
    tmp_path: Path, overrides: dict[str, JsonValue], error: str
) -> None:
    runner = FakeRunner(CompletedCommand(1, json.dumps(cli_raw(structured_output=None, **overrides)), ""))
    request = v2_request()
    result = provider_for(runner).extract(request)
    assert result.error == error
    assert "result" not in result.raw
    saved = RecordingStore(tmp_path).save(request, result).read_text(encoding="utf-8")
    for leaked in (
        "/Users/",
        "req_011",
        "example.invalid",
        "11111111-2222",
        "66666666-7777",
        "fixture-geo",
        "fallback_credit",
        "fixture-iteration",
        "fixture-provider",
        "bidesk-claude-",
    ):
        assert leaked not in saved
