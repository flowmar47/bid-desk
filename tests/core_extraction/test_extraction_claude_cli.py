import json
import subprocess
from pathlib import Path

from pydantic import JsonValue

from bidesk.contracts.base import canonical_json
from bidesk.contracts.provider import RECORDED_RAW_KEYS, ExtractionRequest
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers.claude_cli import ClaudeCLIProvider, CompletedCommand, result_object
from tests.core_extraction.extraction_builders import body_json, make_packet, make_solicitation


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
        "num_turns": 1,
        "stop_reason": "end_turn",
        "duration_ms": 4100,
        "duration_api_ms": 3900,
        "total_cost_usd": 0.0123,
        "usage": {
            "input_tokens": 12,
            "output_tokens": 800,
            "cache_creation_input_tokens": 3000,
            "cache_read_input_tokens": 0,
            "service_tier": "standard",
        },
        "modelUsage": {"haiku-tier-model-id": {"inputTokens": 12, "costUSD": 0.0123, "costBasis": "list"}},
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
        version_reader=lambda: "2.1.349 (Claude Code)",
        base_environment={"PATH": "/usr/bin", "HOME": "/home/test"},
    )


def test_command_line_isolates_the_cli_and_passes_the_user_prompt_on_stdin() -> None:
    runner = FakeRunner(CompletedCommand(0, json.dumps(cli_raw()), ""))
    request = v2_request()
    provider_for(runner).extract(request)
    command, stdin, env, cwd, contents = runner.calls[0]
    assert command == [
        "claude", "-p", "--model", "haiku", "--output-format", "json", "--tools", "", "--no-session-persistence",
        "--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "", "--system-prompt",
        request.system_prompt, "--json-schema", canonical_json(request.json_schema).decode(),
        "--max-budget-usd", "0.75",
    ]  # fmt: skip
    assert stdin == request.user_prompt
    assert env["DO_NOT_TRACK"] == "1"
    assert env["DISABLE_TELEMETRY"] == "1"
    assert env["PATH"] == "/usr/bin"
    assert contents == []
    assert not cwd.exists()


def test_free_form_request_omits_the_schema_flag() -> None:
    runner = FakeRunner(CompletedCommand(0, json.dumps(cli_raw(structured_output=None, result="{}")), ""))
    provider_for(runner).extract(v2_request("v1"))
    assert "--json-schema" not in runner.calls[0][0]


def test_raw_keeps_only_whitelisted_keys_and_maps_usage_cost_and_models() -> None:
    runner = FakeRunner(CompletedCommand(0, json.dumps(cli_raw()), ""))
    result = provider_for(runner).extract(v2_request())
    assert set(result.raw) <= set(RECORDED_RAW_KEYS)
    for secret in ("session_id", "uuid", "credential_expires_at", "permission_denials"):
        assert secret not in result.raw
        assert secret not in result.model_dump_json()
    assert result.structured == body_json()
    assert result.resolved_model_ids == ["haiku-tier-model-id"]
    assert result.cost_usd == 0.0123
    assert result.cost_basis == "list"
    assert result.duration_api_ms == 3900
    assert result.usage is not None
    assert result.usage.cache_creation_input_tokens == 3000
    assert result.cli_version == "2.1.349 (Claude Code)"
    assert result.error is None


def test_cli_version_is_read_once() -> None:
    reads: list[str] = []

    def read_version() -> str:
        reads.append("read")
        return "2.1.349"

    provider = ClaudeCLIProvider(
        max_budget_usd_per_call=0.75,
        runner=FakeRunner(CompletedCommand(0, json.dumps(cli_raw()), "")),
        version_reader=read_version,
    )
    provider.extract(v2_request())
    provider.extract(v2_request())
    assert reads == ["read"]


def test_warning_lines_and_stream_event_lists_are_tolerated() -> None:
    assert result_object("Warning: no stdin data received\n" + json.dumps(cli_raw())) is not None
    events = [{"type": "system", "session_id": "x"}, cli_raw()]
    parsed = result_object(json.dumps(events))
    assert parsed is not None
    assert parsed["subtype"] == "success"


def test_process_failure_without_json_is_an_error_not_an_exception() -> None:
    result = provider_for(FakeRunner(CompletedCommand(1, "", "Not logged in"))).extract(v2_request())
    assert result.error == "claude exited 1: Not logged in"
    assert result.structured is None
    assert result.raw == {}


def test_model_error_and_budget_cap_are_reported() -> None:
    errored = provider_for(
        FakeRunner(CompletedCommand(1, json.dumps(cli_raw(subtype="error_during_execution", is_error=True)), ""))
    ).extract(v2_request())
    assert errored.error is not None
    assert "error_during_execution" in errored.error
    capped = provider_for(
        FakeRunner(CompletedCommand(1, json.dumps(cli_raw(subtype="error_max_budget_usd", is_error=True)), ""))
    ).extract(v2_request())
    assert capped.error == "per-call budget cap of $0.75 reached (error_max_budget_usd)"


def test_timeout_and_missing_executable_do_not_raise() -> None:
    def timing_out(
        command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        raise subprocess.TimeoutExpired(command, timeout_seconds)

    def missing(
        command: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout_seconds: float
    ) -> CompletedCommand:
        raise FileNotFoundError("claude")

    for runner in (timing_out, missing):
        provider = ClaudeCLIProvider(max_budget_usd_per_call=0.75, runner=runner, version_reader=lambda: None)
        result = provider.extract(v2_request())
        assert result.error is not None
        assert result.error.startswith("claude exited -1")
