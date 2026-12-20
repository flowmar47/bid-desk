"""The production path: the Anthropic Messages API through the official SDK.

This provider has NOT been run live: no API key was available while it was built. It is contract-tested only, against
stub transports that return Messages-API-shaped responses (tests/core_extraction). Request and response shapes were
taken from the installed anthropic 2.23 package.
"""

import time
from collections.abc import Mapping

import anthropic
from anthropic import Omit, omit
from anthropic.types import (
    Message,
    MessageParam,
    OutputConfigParam,
    TextBlockParam,
    ToolChoiceParam,
    ToolParam,
)
from pydantic import JsonValue

from bidesk.contracts.provider import ExtractionRequest, ProviderName, ProviderResult, ProviderUnavailable
from bidesk.contracts.results import Usage
from bidesk.core.providers.json_objects import JSON_OBJECT

TOOL_NAME = "record_extraction"
TOOL_DESCRIPTION = "Record the complete transcription of the bid packet. Call it exactly once."
TOOL_INSTRUCTION = f"\n\nDeliver the extraction by calling the {TOOL_NAME} tool exactly once, with every field."
FORCED_TOOL_CHOICE: ToolChoiceParam = {"type": "tool", "name": TOOL_NAME}
AUTOMATIC_TOOL_CHOICE: ToolChoiceParam = {"type": "auto", "disable_parallel_tool_use": True}

# Non-streaming requests above roughly 21k max_tokens are refused by the SDK before sending.
DEFAULT_MAX_TOKENS = 16000


def rejects_forced_tool_choice(error: anthropic.BadRequestError) -> bool:
    # shortcut: a 400 counts as a forced-tool-choice rejection when its message names tool_choice. The wording is
    # unverified (never run live); if the API words it otherwise, the 400 raises ProviderUnavailable instead.
    return "tool_choice" in error.message


class AnthropicSDKProvider:
    """One Messages API call per request. Not run live (no API key was available); see the module docstring.

    - model_ids maps each config's tier alias to an API model id. It is required runtime configuration, so no model
      id lives in source; an unmapped alias raises ValueError before any request is sent.
    - v2 (json_schema set): one tool, record_extraction, whose input_schema is the request's schema. tool_choice
      forces it; a model that rejects a forced tool_choice with a 400 is retried once with automatic choice (parallel
      calls disabled; the system prompt names the tool either way) and gets automatic choice from then on. The tool
      input is returned as `structured` and under raw["structured_output"].
    - v1 (json_schema None): a plain text response under raw["result"], parsed leniently by the pipeline.
    - The system prompt is one text block marked for ephemeral prompt caching. A request effort goes in
      output_config.
    - Retries: the SDK's own bounded retries (max_retries) with backoff; they honour retry-after-ms and
      retry-after and cover 408, 409, 429 and 5xx.
    - Usage comes from the response. cost_usd and cost_basis are None: no price table is kept here.
      duration_api_ms is None and wall_ms is client wall time including retries.
    - Model outcomes are returned with a fixed error text: a timeout, a rate limit left after retries, a refusal and
      a max_tokens stop. A response without a tool call returns structured=None and no error, so the pipeline's one
      repair retry runs. Missing credentials, connection failures and every other API error raise
      ProviderUnavailable.
    """

    name: ProviderName = "anthropic-sdk"

    def __init__(
        self,
        *,
        model_ids: Mapping[str, str],
        client: anthropic.Anthropic | None = None,
        max_retries: int = 3,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        strict_tool_schema: bool = True,
    ) -> None:
        # shortcut: strict tool schemas are untested live against this schema's many nullable unions; if the API
        # rejects it, pass strict_tool_schema=False and rely on the code-side validation and repair retry.
        self.client = client if client is not None else anthropic.Anthropic(max_retries=max_retries)
        self.max_tokens = max_tokens
        self.model_ids = model_ids
        self.strict_tool_schema = strict_tool_schema
        self.automatic_tool_choice_models: set[str] = set()

    def model_id(self, request: ExtractionRequest) -> str:
        model_id = self.model_ids.get(request.model_alias)
        if model_id is None:
            raise ValueError(f"no API model id configured for alias {request.model_alias!r}")
        return model_id

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        model_id = self.model_id(request)
        started = time.monotonic()
        try:
            message = self._send(request, model_id)
        except anthropic.APITimeoutError:
            return self._failure(started, "timed out", None)
        except anthropic.RateLimitError as error:
            return self._failure(started, f"rate limited (HTTP {error.status_code})", error.status_code)
        except anthropic.APIStatusError as error:
            raise ProviderUnavailable(f"anthropic API error {error.status_code}") from error
        except anthropic.APIConnectionError as error:
            raise ProviderUnavailable("could not connect to the anthropic API") from error
        except TypeError as error:
            # The SDK raises TypeError when it cannot resolve any credentials.
            raise ProviderUnavailable(f"anthropic client could not send the request: {error}") from error
        return self._result(message, round((time.monotonic() - started) * 1000))

    def _send(self, request: ExtractionRequest, model_id: str) -> Message:
        system_text = request.system_prompt if request.json_schema is None else request.system_prompt + TOOL_INSTRUCTION
        system: list[TextBlockParam] = [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}]
        messages: list[MessageParam] = [{"role": "user", "content": request.user_prompt}]
        output_config: OutputConfigParam | Omit = omit if request.effort is None else {"effort": request.effort}
        if request.json_schema is None:
            return self.client.messages.create(
                model=model_id,
                max_tokens=self.max_tokens,
                system=system,
                messages=messages,
                output_config=output_config,
            )
        input_schema: dict[str, object] = dict(request.json_schema)
        tool: ToolParam = {
            "name": TOOL_NAME,
            "description": TOOL_DESCRIPTION,
            "input_schema": input_schema,
            "strict": self.strict_tool_schema,
        }

        def create(tool_choice: ToolChoiceParam) -> Message:
            return self.client.messages.create(
                model=model_id,
                max_tokens=self.max_tokens,
                system=system,
                messages=messages,
                tools=[tool],
                tool_choice=tool_choice,
                output_config=output_config,
            )

        if model_id not in self.automatic_tool_choice_models:
            try:
                return create(FORCED_TOOL_CHOICE)
            except anthropic.BadRequestError as error:
                if not rejects_forced_tool_choice(error):
                    raise
                self.automatic_tool_choice_models.add(model_id)
        return create(AUTOMATIC_TOOL_CHOICE)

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
