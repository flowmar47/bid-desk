import json

import anthropic
import httpx2
import pytest
from pydantic import JsonValue

from bidesk.contracts.provider import RECORDED_RAW_KEYS, ExtractionRequest, ProviderUnavailable
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers.anthropic_sdk import TOOL_INSTRUCTION, TOOL_NAME, AnthropicSDKProvider
from tests.core_extraction.extraction_builders import body_json, make_packet, make_solicitation

MODEL_IDS = {"haiku": "fixture-model-haiku", "sonnet": "fixture-model-sonnet"}
USAGE: dict[str, JsonValue] = {
    "input_tokens": 40,
    "output_tokens": 900,
    "cache_creation_input_tokens": 3100,
    "cache_read_input_tokens": 0,
}
FORCED: JsonValue = {"type": "tool", "name": TOOL_NAME}
AUTOMATIC: JsonValue = {"type": "auto", "disable_parallel_tool_use": True}


def request_for(prompt_version: str = "v2", model_alias: str = "haiku") -> ExtractionRequest:
    return build_extraction_request(
        make_packet(),
        make_solicitation(),
        config_id="C2",
        provider="anthropic-sdk",
        model_alias=model_alias,
        prompt_version=prompt_version,
    )


def message(content: list[JsonValue], stop_reason: str = "tool_use", model: str = "fixture-model-haiku") -> JsonValue:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": USAGE,
    }


def tool_use(payload: dict[str, JsonValue]) -> JsonValue:
    return {"type": "tool_use", "id": "toolu_test", "name": TOOL_NAME, "input": payload}


def api_error(status: int, error_type: str, text: str) -> httpx2.Response:
    return httpx2.Response(
        status, headers={"retry-after-ms": "1"}, json={"type": "error", "error": {"type": error_type, "message": text}}
    )


class StubAPI:
    """Answers queued responses in order and keeps every request body it received."""

    def __init__(self, responses: list[httpx2.Response]) -> None:
        self.responses = responses
        self.bodies: list[dict[str, JsonValue]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        return self.responses.pop(0)

    def provider(self, max_retries: int = 2) -> AnthropicSDKProvider:
        client = anthropic.Anthropic(
            api_key="test-key-not-real",
            base_url="http://stub.invalid",
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self)),
            max_retries=max_retries,
        )
        return AnthropicSDKProvider(client=client, model_ids=MODEL_IDS)


def test_v2_forces_the_extraction_tool_with_a_cached_system_prompt() -> None:
    stub = StubAPI([httpx2.Response(200, json=message([tool_use(body_json())]))])
    request = request_for()
    result = stub.provider().extract(request)
    body = stub.bodies[0]
    assert body["model"] == "fixture-model-haiku"
    assert body["tool_choice"] == FORCED
    assert "output_config" not in body
    assert body["tools"] == [
        {
            "name": TOOL_NAME,
            "description": "Record the complete transcription of the bid packet. Call it exactly once.",
            "input_schema": request.json_schema,
            "strict": True,
        }
    ]
    system = body["system"]
    assert isinstance(system, list)
    assert system[0] == {
        "type": "text",
        "text": request.system_prompt + TOOL_INSTRUCTION,
        "cache_control": {"type": "ephemeral"},
    }
    assert TOOL_NAME in TOOL_INSTRUCTION
    assert body["messages"] == [{"role": "user", "content": request.user_prompt}]
    assert result.structured == body_json()
    assert result.raw["structured_output"] == body_json()
    assert set(result.raw) <= set(RECORDED_RAW_KEYS)
    assert result.usage is not None
    assert result.usage.cache_creation_input_tokens == 3100
    assert result.resolved_model_ids == ["fixture-model-haiku"]
    assert result.duration_api_ms is None
    assert result.cost_usd is None
    assert result.error is None


def test_a_rejected_forced_tool_choice_is_retried_once_with_automatic_choice_and_remembered() -> None:
    rejected = api_error(400, "invalid_request_error", "tool_choice forcing a tool is not supported for this model")
    content: list[JsonValue] = [{"type": "thinking", "thinking": "", "signature": "sig"}, tool_use(body_json())]
    answer = message(content, model="fixture-model-sonnet")
    stub = StubAPI([rejected, httpx2.Response(200, json=answer), httpx2.Response(200, json=answer)])
    provider = stub.provider()
    result = provider.extract(request_for(model_alias="sonnet"))
    assert [body["model"] for body in stub.bodies] == ["fixture-model-sonnet", "fixture-model-sonnet"]
    assert [body["tool_choice"] for body in stub.bodies] == [FORCED, AUTOMATIC]
    assert result.structured == body_json()
    provider.extract(request_for(model_alias="sonnet"))
    assert stub.bodies[2]["tool_choice"] == AUTOMATIC


def test_any_other_bad_request_raises_provider_unavailable_without_a_retry() -> None:
    stub = StubAPI([api_error(400, "invalid_request_error", "prompt is too long")])
    with pytest.raises(ProviderUnavailable, match="anthropic API error 400"):
        stub.provider().extract(request_for())
    assert len(stub.bodies) == 1


def test_an_unmapped_alias_is_refused_before_any_request() -> None:
    stub = StubAPI([])
    with pytest.raises(ValueError, match="no API model id configured for alias 'opus'"):
        stub.provider().extract(request_for(model_alias="opus"))
    assert stub.bodies == []


def test_effort_goes_in_output_config() -> None:
    stub = StubAPI([httpx2.Response(200, json=message([tool_use(body_json())]))])
    stub.provider().extract(request_for().model_copy(update={"effort": "high"}))
    assert stub.bodies[0]["output_config"] == {"effort": "high"}


def test_v1_sends_no_tools_and_returns_text_under_result() -> None:
    text = 'Here it is: {"total_words": {"value": "One", "page": 1}}'
    stub = StubAPI([httpx2.Response(200, json=message([{"type": "text", "text": text}], stop_reason="end_turn"))])
    result = stub.provider().extract(request_for("v1"))
    assert "tools" not in stub.bodies[0]
    assert "tool_choice" not in stub.bodies[0]
    assert result.structured is None
    assert result.raw["result"] == text
    assert result.error is None


def test_missing_tool_call_is_left_for_the_repair_retry() -> None:
    stub = StubAPI([httpx2.Response(200, json=message([{"type": "text", "text": "done"}], stop_reason="end_turn"))])
    result = stub.provider().extract(request_for())
    assert result.structured is None
    assert result.error is None


def test_rate_limit_is_retried_honouring_retry_after() -> None:
    stub = StubAPI(
        [api_error(429, "rate_limit_error", "slow"), httpx2.Response(200, json=message([tool_use(body_json())]))]
    )
    result = stub.provider(max_retries=2).extract(request_for())
    assert len(stub.bodies) == 2
    assert result.error is None


def test_model_outcomes_become_errors_with_fixed_text() -> None:
    limited = StubAPI([api_error(429, "rate_limit_error", "slow down, account fixture") for _ in range(2)])
    failed = limited.provider(max_retries=1).extract(request_for())
    assert failed.error == "rate limited (HTTP 429)"
    assert failed.raw == {"is_error": True, "api_error_status": 429}
    refused = StubAPI([httpx2.Response(200, json=message([], stop_reason="refusal"))]).provider().extract(request_for())
    assert refused.error == "model refused the request (stop_reason refusal)"


def provider_over(transport: httpx2.MockTransport) -> AnthropicSDKProvider:
    client = anthropic.Anthropic(
        api_key="test-key-not-real",
        base_url="http://stub.invalid",
        http_client=anthropic.DefaultHttpxClient(transport=transport),
        max_retries=0,
    )
    return AnthropicSDKProvider(client=client, model_ids=MODEL_IDS)


def test_a_timeout_is_a_model_outcome_and_a_connection_failure_is_unavailable() -> None:
    def timing_out(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    def refusing(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    assert provider_over(httpx2.MockTransport(timing_out)).extract(request_for()).error == "timed out"
    with pytest.raises(ProviderUnavailable, match="could not connect to the anthropic API"):
        provider_over(httpx2.MockTransport(refusing)).extract(request_for())


def test_exhausted_server_errors_raise_provider_unavailable() -> None:
    stub = StubAPI([api_error(529, "overloaded_error", "busy") for _ in range(2)])
    with pytest.raises(ProviderUnavailable, match="anthropic API error 529"):
        stub.provider(max_retries=1).extract(request_for())


def test_missing_credentials_raise_provider_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("HOME", "/nonexistent-bidesk-test-home")
    stub = StubAPI([httpx2.Response(200, json=message([tool_use(body_json())]))])
    client = anthropic.Anthropic(
        base_url="http://stub.invalid",
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(stub)),
        max_retries=0,
    )
    with pytest.raises(ProviderUnavailable, match="could not send the request"):
        AnthropicSDKProvider(client=client, model_ids=MODEL_IDS).extract(request_for())
    assert stub.bodies == []
