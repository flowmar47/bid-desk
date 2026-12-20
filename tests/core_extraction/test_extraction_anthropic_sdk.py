import json

import anthropic
import httpx2
import pytest
from pydantic import JsonValue

from bidesk.contracts.provider import RECORDED_RAW_KEYS, ExtractionRequest
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers.anthropic_sdk import TOOL_INSTRUCTION, TOOL_NAME, AnthropicSDKProvider
from tests.core_extraction.extraction_builders import body_json, make_packet, make_solicitation

USAGE: dict[str, JsonValue] = {
    "input_tokens": 40,
    "output_tokens": 900,
    "cache_creation_input_tokens": 3100,
    "cache_read_input_tokens": 0,
}


def request_for(prompt_version: str = "v2", model_alias: str = "haiku") -> ExtractionRequest:
    return build_extraction_request(
        make_packet(),
        make_solicitation(),
        config_id="C2",
        provider="anthropic-sdk",
        model_alias=model_alias,
        prompt_version=prompt_version,
    )


def message(content: list[JsonValue], stop_reason: str = "tool_use", model: str = "haiku-tier-model-id") -> JsonValue:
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
        return AnthropicSDKProvider(client=client)


def test_v2_forces_the_extraction_tool_with_a_cached_system_prompt() -> None:
    stub = StubAPI([httpx2.Response(200, json=message([tool_use(body_json())]))])
    request = request_for()
    result = stub.provider().extract(request)
    body = stub.bodies[0]
    assert body["model"] == "haiku-tier-model-id"
    assert body["tool_choice"] == {"type": "tool", "name": TOOL_NAME}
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
    assert result.resolved_model_ids == ["haiku-tier-model-id"]
    assert result.duration_api_ms is None
    assert result.cost_usd is None
    assert result.error is None


def test_models_that_reject_forced_tool_choice_get_auto_and_the_tool_block_is_found_after_thinking() -> None:
    content: list[JsonValue] = [{"type": "thinking", "thinking": "", "signature": "sig"}, tool_use(body_json())]
    stub = StubAPI([httpx2.Response(200, json=message(content, model="sonnet-tier-model-id"))])
    result = stub.provider().extract(request_for(model_alias="sonnet"))
    assert stub.bodies[0]["model"] == "sonnet-tier-model-id"
    assert stub.bodies[0]["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert result.structured == body_json()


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
    limited = httpx2.Response(
        429,
        headers={"retry-after-ms": "1"},
        json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}},
    )
    stub = StubAPI([limited, httpx2.Response(200, json=message([tool_use(body_json())]))])
    result = stub.provider(max_retries=2).extract(request_for())
    assert len(stub.bodies) == 2
    assert result.error is None


def test_exhausted_retries_and_refusals_become_errors() -> None:
    overloaded = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
    responses = [httpx2.Response(529, headers={"retry-after-ms": "1"}, json=overloaded) for _ in range(2)]
    failed = StubAPI(responses).provider(max_retries=1).extract(request_for())
    assert failed.error is not None
    assert failed.error.startswith("anthropic API error 529")
    assert failed.raw == {"is_error": True, "api_error_status": 529}
    refused = StubAPI([httpx2.Response(200, json=message([], stop_reason="refusal"))]).provider().extract(request_for())
    assert refused.error == "model refused the request (stop_reason refusal)"


def test_missing_credentials_return_an_error_instead_of_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("HOME", "/nonexistent-bidesk-test-home")
    stub = StubAPI([httpx2.Response(200, json=message([tool_use(body_json())]))])
    client = anthropic.Anthropic(
        base_url="http://stub.invalid",
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(stub)),
        max_retries=0,
    )
    result = AnthropicSDKProvider(client=client).extract(request_for())
    assert result.error is not None
    assert "could not send the request" in result.error
    assert stub.bodies == []
