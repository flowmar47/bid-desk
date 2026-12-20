"""One packet through the model: request, validate, at most one repair, citation verification, optional escalation."""

from typing import Literal

from pydantic import ValidationError

from bidesk.contracts.base import Contract, canonical_json
from bidesk.contracts.extraction import Extraction, ExtractionBody
from bidesk.contracts.packet import Packet, Solicitation
from bidesk.contracts.provider import Effort, ExtractionRequest, Provider, ProviderResult, RunConfig
from bidesk.contracts.results import CallRecord
from bidesk.core.citations import has_unverified_evidence, verify_citations
from bidesk.core.prompts import build_extraction_request, build_repair_request
from bidesk.core.providers.free_form import FreeFormParseError, parse_free_form_extraction

FAILED_MODEL_REASON = "not reviewed by model; manual review required"


class ExtractionOutcome(Contract):
    extraction: Extraction | None
    status: Literal["OK", "FAILED_MODEL"]
    failure_reason: str | None
    # Why the model result was unusable (provider error or the final validation errors), for the run record only.
    failure_detail: str | None = None
    calls: list[CallRecord]
    recording_keys: list[str]
    escalated: bool
    schema_repair_used: bool


def describe_validation_errors(error: ValidationError) -> str:
    """Deterministic text (no pydantic version URLs, no echoed input) so replay rebuilds the same repair key."""
    return "\n".join(
        f"- {'.'.join(str(part) for part in item['loc']) or '(root)'}: {item['msg']}"
        for item in error.errors(include_url=False, include_input=False)
    )


def parse_body(request: ExtractionRequest, result: ProviderResult, packet: Packet) -> ExtractionBody | str:
    """The validated body, or the reason it was rejected.

    Structured output is validated strictly whenever present. Free-form text is parsed leniently only for a request
    without a schema (prompt v1); for a schema request, missing structured output is a schema failure.
    """
    if result.structured is not None:
        try:
            return ExtractionBody.model_validate(result.structured)
        except ValidationError as error:
            return describe_validation_errors(error)
    if request.json_schema is not None:
        return "- (root): no structured output matching the extraction schema"
    free_form = result.raw.get("result")
    if not isinstance(free_form, str) or not free_form.strip():
        return "- (root): no structured output and no free-form text in the model output"
    try:
        return parse_free_form_extraction(free_form, packet)
    except FreeFormParseError as error:
        return f"- (root): {error}"


def rejected_output(result: ProviderResult) -> str:
    if result.structured is not None:
        return canonical_json(result.structured).decode()
    free_form = result.raw.get("result")
    return free_form if isinstance(free_form, str) and free_form.strip() else "(no output)"


def call_record(report_config_id: str, request: ExtractionRequest, result: ProviderResult) -> CallRecord:
    """Filed under the report config; the recording key still names the recording that was used."""
    return CallRecord(
        config_id=report_config_id,
        recording_key=request.key(),
        resolved_model_ids=result.resolved_model_ids,
        duration_api_ms=result.duration_api_ms,
        wall_ms=result.wall_ms,
        cost_usd=result.cost_usd,
        usage=result.usage,
        error=result.error,
        cli_turns=result.cli_turns,
    )


def attempt(
    packet: Packet,
    solicitation: Solicitation,
    provider: Provider,
    *,
    report_config_id: str,
    request_config_id: str,
    model_alias: str,
    prompt_version: str,
    verifier_enabled: bool,
    repeat: int,
    effort: Effort | None,
) -> ExtractionOutcome:
    """The effort is set on the request after it is built, so the repair request, a copy of it, carries it too."""
    request = build_extraction_request(
        packet,
        solicitation,
        config_id=request_config_id,
        provider=provider.name,
        model_alias=model_alias,
        prompt_version=prompt_version,
        repeat=repeat,
    ).model_copy(update={"effort": effort})
    requests = [request]
    results = [provider.extract(request)]
    body = parse_body(request, results[0], packet) if results[0].error is None else results[0].error
    if results[0].error is None and isinstance(body, str):
        repair = build_repair_request(request, rejected_output(results[0]), body)
        requests.append(repair)
        results.append(provider.extract(repair))
        body = parse_body(repair, results[1], packet) if results[1].error is None else results[1].error

    calls = [call_record(report_config_id, sent, result) for sent, result in zip(requests, results, strict=True)]
    keys = [sent.key() for sent in requests]
    if isinstance(body, str):
        return ExtractionOutcome(
            extraction=None,
            status="FAILED_MODEL",
            failure_reason=FAILED_MODEL_REASON,
            failure_detail=body,
            calls=calls,
            recording_keys=keys,
            escalated=False,
            schema_repair_used=len(requests) > 1,
        )
    extraction = Extraction.model_validate({**body.model_dump(), "packet_id": packet.packet_id})
    return ExtractionOutcome(
        extraction=verify_citations(extraction, packet, enabled=verifier_enabled),
        status="OK",
        failure_reason=None,
        calls=calls,
        recording_keys=keys,
        escalated=False,
        schema_repair_used=len(requests) > 1,
    )


def run_extraction(
    packet: Packet, solicitation: Solicitation, provider: Provider, config: RunConfig
) -> ExtractionOutcome:
    """Escalation, when configured, reruns the packet on the same provider under the escalation config whenever the
    primary result failed or carries an UNVERIFIED field or unverified qualification. Every call made is recorded, so
    replaying C2 and C3 recordings simulates routed C4 with no new calls.

    Requests carry the recordings config (config.recordings_config_id() for the primary attempt, the escalation's
    own config for the escalation), that config's effort and config.repeat; every call is still reported under
    config.config_id.

    A missing or stale recording under ReplayProvider raises StaleRecording, and a call that never reached a model
    raises ProviderUnavailable; neither is turned into FAILED_MODEL.
    """
    primary = attempt(
        packet,
        solicitation,
        provider,
        report_config_id=config.config_id,
        request_config_id=config.recordings_config_id(),
        model_alias=config.model_alias,
        prompt_version=config.prompt_version,
        verifier_enabled=config.verifier_enabled,
        repeat=config.repeat,
        effort=config.effort,
    )
    escalation = config.escalation
    primary_needs_review = primary.extraction is None or (
        config.verifier_enabled and has_unverified_evidence(primary.extraction, packet)
    )
    if escalation is None or not primary_needs_review:
        return primary
    escalated = attempt(
        packet,
        solicitation,
        provider,
        report_config_id=config.config_id,
        request_config_id=escalation.config_id,
        model_alias=escalation.model_alias,
        prompt_version=escalation.prompt_version,
        verifier_enabled=config.verifier_enabled,
        repeat=config.repeat,
        effort=escalation.effort,
    )
    return escalated.model_copy(
        update={
            "calls": primary.calls + escalated.calls,
            "recording_keys": primary.recording_keys + escalated.recording_keys,
            "escalated": True,
            "schema_repair_used": primary.schema_repair_used or escalated.schema_repair_used,
        }
    )
