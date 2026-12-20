"""The production path: the Anthropic Messages API through the official SDK.

This provider has NOT been run live: no API key was available while it was built. It is contract-tested only, against
stub transports that return Messages-API-shaped responses (tests/core_extraction). Request and response shapes were
taken from the installed anthropic 2.23 package.
"""

import time
from collections.abc import Mapping

import anthropic
from anthropic.types import Message, MessageParam, TextBlockParam, ToolChoiceParam, ToolParam
from pydantic import JsonValue

from bidesk.contracts.provider import ExtractionRequest, ProviderName, ProviderResult
from bidesk.contracts.results import Usage
from bidesk.core.providers.json_objects import JSON_OBJECT

TOOL_NAME = "record_extraction"
TOOL_DESCRIPTION = "Record the complete transcription of the bid packet. Call it exactly once."
TOOL_INSTRUCTION = f"\n\nDeliver the extraction by calling the {TOOL_NAME} tool exactly once, with every field."

# The run configs name CLI aliases; the API needs model ids (taken from the vendor's model table).
DEFAULT_MODEL_IDS: Mapping[str, str] = {
    "haiku": "haiku-tier-model-id",
    "sonnet": "sonnet-tier-model-id",
    "opus": "opus-tier-model-id",
}

# shortcut: a fixed list of models that return 400 on a forced tool_choice, from vendor documentation (2026-11);
# replace with a capability lookup if the Models API starts reporting it.
FORCED_TOOL_CHOICE_REJECTED = frozenset(
    {
        "opus-tier-model-id",
        "sonnet-tier-model-id",
        "other-model-id-a",
        "other-model-id-b",
        "other-model-id-c",
        "other-model-id-d",
    }
)

# Non-streaming requests above roughly 21k max_tokens are refused by the SDK before sending.
DEFAULT_MAX_TOKENS = 16000


class AnthropicSDKProvider:
    """One Messages API call per request. Not run live (no API key was available); see the module docstring.

    - v2 (json_schema set): one tool, record_extraction, whose input_schema is the request's schema. tool_choice
      forces it, except on models in FORCED_TOOL_CHOICE_REJECTED, which get auto with parallel calls disabled plus a
      prompt line naming the tool. The tool input is returned as `structured` and under raw["structured_output"].
    - v1 (json_schema None): a plain text response under raw["result"], parsed leniently by the pipeline.
    - The system prompt is one text block marked for ephemeral prompt caching.
    - Retries: the SDK's own bounded retries (max_retries) with backoff; they honour retry-after-ms and
      retry-after and cover 408, 409, 429 and 5xx.
    - Usage comes from the response. cost_usd and cost_basis are None: no price table is kept here.
      duration_api_ms is None and wall_ms is client wall time including retries.
    - API, connection and credential failures, refusals and max_tokens stops return ProviderResult.error.
      A response without a tool call returns structured=None and no error, so the pipeline's one repair retry runs.
    - model_alias is mapped through model_ids (CLI alias to API model id); an unmapped alias is sent as given.
    """

    name: ProviderName = "anthropic-sdk"

    def __init__(
        self,
        *,
        client: anthropic.Anthropic | None = None,
        max_retries: int = 3,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        model_ids: Mapping[str, str] = DEFAULT_MODEL_IDS,
        strict_tool_schema: bool = True,
    ) -> None:
        # shortcut: strict tool schemas are untested live against this schema's many nullable unions; if the API
        # rejects it, pass strict_tool_schema=False and rely on the code-side validation and repair retry.
        self.client = client if client is not None else anthropic.Anthropic(max_retries=max_retries)
        self.max_tokens = max_tokens
        self.model_ids = model_ids
        self.strict_tool_schema = strict_tool_schema

    def model_id(self, request: ExtractionRequest) -> str:
        return self.model_ids.get(request.model_alias, request.model_alias)

    def tool_choice(self, model_id: str) -> ToolChoiceParam:
        if model_id in FORCED_TOOL_CHOICE_REJECTED:
            return {"type": "auto", "disable_parallel_tool_use": True}
        return {"type": "tool", "name": TOOL_NAME}

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        model_id = self.model_id(request)
        system_text = request.system_prompt if request.json_schema is None else request.system_prompt + TOOL_INSTRUCTION
        system: list[TextBlockParam] = [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}]
        messages: list[MessageParam] = [{"role": "user", "content": request.user_prompt}]
        started = time.monotonic()
        try:
            if request.json_schema is None:
                message = self.client.messages.create(
                    model=model_id, max_tokens=self.max_tokens, system=system, messages=messages
                )
            else:
                input_schema: dict[str, object] = dict(request.json_schema)
                tool: ToolParam = {
                    "name": TOOL_NAME,
                    "description": TOOL_DESCRIPTION,
                    "input_schema": input_schema,
                    "strict": self.strict_tool_schema,
                }
                message = self.client.messages.create(
                    model=model_id,
                    max_tokens=self.max_tokens,
                    system=system,
                    messages=messages,
                    tools=[tool],
                    tool_choice=self.tool_choice(model_id),
                )
        except anthropic.APIStatusError as error:
            return self._failure(
                started, f"anthropic API error {error.status_code}: {error.message}", error.status_code
            )
        except anthropic.APIError as error:
            return self._failure(started, f"anthropic request failed: {error}", None)
        except TypeError as error:
            # The SDK raises TypeError when it cannot resolve any credentials.
            return self._failure(started, f"anthropic client could not send the request: {error}", None)
        return self._result(message, round((time.monotonic() - started) * 1000))

    def _failure(self, started: float, error: str, status: int | None) -> ProviderResult:
        return ProviderResult(
            structured=None,
            raw={"is_error": True, "api_error_status": status},
            resolved_model_ids=[],
            usage=None,
            cost_usd=None,
            cost_basis=None,
            duration_api_ms=None,
            wall_ms=round((time.monotonic() - started) * 1000),
            cli_version=None,
            error=error,
        )

    def _result(self, message: Message, wall_ms: int) -> ProviderResult:
        tool_inputs = [block.input for block in message.content if block.type == "tool_use" and block.name == TOOL_NAME]
        structured = JSON_OBJECT.validate_python(tool_inputs[0]) if tool_inputs else None
        text = "".join(block.text for block in message.content if block.type == "text")
        usage = Usage(
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            cache_creation_input_tokens=message.usage.cache_creation_input_tokens or 0,
            cache_read_input_tokens=message.usage.cache_read_input_tokens or 0,
        )
        error = None
        if message.stop_reason == "refusal":
            error = "model refused the request (stop_reason refusal)"
        elif message.stop_reason == "max_tokens":
            error = f"response cut off at max_tokens={self.max_tokens}"
        raw: dict[str, JsonValue] = {
            "type": "result",
            "is_error": error is not None,
            "num_turns": 1,
            "stop_reason": message.stop_reason,
            "usage": usage.model_dump(mode="json"),
            "structured_output": structured,
            "result": text,
        }
        return ProviderResult(
            structured=structured,
            raw=raw,
            resolved_model_ids=[message.model],
            usage=usage,
            cost_usd=None,
            cost_basis=None,
            duration_api_ms=None,
            wall_ms=wall_ms,
            cli_version=None,
            error=error,
        )
