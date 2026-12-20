"""Provider interface, run configuration, data sources and the on-disk recording format."""

from pathlib import Path
from typing import Literal, Protocol

from pydantic import AwareDatetime, JsonValue

from bidesk.contracts.base import Contract, canonical_json, sha256_hex
from bidesk.contracts.packet import Packet, ReceiptEntry, Solicitation
from bidesk.contracts.results import Usage
from bidesk.contracts.rules import LicenseRegistry, SuretySnapshot

Effort = Literal["low", "medium", "high", "xhigh", "max"]
ProviderName = Literal["claude-cli", "anthropic-sdk", "replay", "regex-baseline", "oracle", "fake"]
RECORDED_RAW_KEYS = (
    "type",
    "subtype",
    "is_error",
    "num_turns",
    "stop_reason",
    "terminal_reason",
    "duration_ms",
    "duration_api_ms",
    "ttft_ms",
    "total_cost_usd",
    "usage",
    "modelUsage",
    "structured_output",
    "result",
    "api_error_status",
)


class ExtractionRequest(Contract):
    config_id: str
    provider: ProviderName
    model_alias: str
    prompt_version: str
    system_prompt: str
    user_prompt: str
    json_schema: dict[str, JsonValue] | None
    packet_id: str
    packet_sha256: str
    repeat: int = 0
    effort: Effort | None = None

    def key(self) -> str:
        """Resolved model ids are recorded, not keyed: they are unknown until the call returns."""
        return sha256_hex(
            canonical_json(
                {
                    "config_id": self.config_id,
                    "model_alias": self.model_alias,
                    "prompt_version": self.prompt_version,
                    "system_prompt": sha256_hex(self.system_prompt),
                    "user_prompt": sha256_hex(self.user_prompt),
                    "json_schema": sha256_hex(canonical_json(self.json_schema)),
                    "packet_sha256": self.packet_sha256,
                    "repeat": self.repeat,
                    "effort": self.effort,
                }
            )
        )


class ProviderResult(Contract):
    structured: dict[str, JsonValue] | None
    raw: dict[str, JsonValue]
    resolved_model_ids: list[str]
    usage: Usage | None
    cost_usd: float | None
    cost_basis: str | None
    duration_api_ms: int | None
    wall_ms: int
    cli_version: str | None
    error: str | None
    # The CLI's num_turns: 2 is one generation; more means the CLI re-generated inside one call (structured-output retry).
    cli_turns: int | None = None


class Provider(Protocol):
    name: ProviderName

    def extract(self, request: ExtractionRequest) -> ProviderResult: ...


class EscalationConfig(Contract):
    config_id: str
    model_alias: str
    prompt_version: str
    effort: Effort | None = None


class RunConfig(Contract):
    config_id: str
    provider: ProviderName
    model_alias: str
    prompt_version: str
    verifier_enabled: bool = True
    escalation: EscalationConfig | None = None
    max_budget_usd_per_call: float = 0.75
    recording_config_id: str | None = None
    repeat: int = 0
    # Generation effort, pinned per config and part of the recording key; None leaves the provider default.
    effort: Effort | None = None

    def recordings_config_id(self) -> str:
        """Simulated configs (routing, ablations) replay another config's recordings under their own report label."""
        return self.recording_config_id or self.config_id


class Recording(Contract):
    key: str
    config_id: str
    model_alias: str
    prompt_version: str
    system_prompt_sha256: str
    user_prompt_sha256: str
    json_schema_sha256: str
    packet_id: str
    packet_sha256: str
    repeat: int
    recorded_at: AwareDatetime
    result: ProviderResult


def recording_path(recordings_root: Path, config_id: str, key: str) -> Path:
    return recordings_root / config_id / f"{key}.json"


class ProviderUnavailable(Exception):
    """The call never reached a model: missing binary, expired login, refused budget cap. Never recorded, so a
    later run makes the call again; only model outcomes (answers, schema failures, timeouts) are recorded."""


class StaleRecording(Exception):
    pass


class Sources(Protocol):
    def solicitation(self, solicitation_id: str) -> Solicitation: ...

    def receipt_log(self, solicitation_id: str) -> list[ReceiptEntry]: ...

    def packet(self, packet_id: str) -> Packet: ...

    def license_registry(self) -> LicenseRegistry: ...

    def surety_snapshots(self) -> list[SuretySnapshot]: ...

    def deployment_dir(self) -> Path: ...
