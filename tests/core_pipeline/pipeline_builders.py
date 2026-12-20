"""Shared fixtures for the pipeline tests: the repo's own data, oracle-backed fake results and run configs."""

from pathlib import Path

from pydantic import JsonValue

from bidesk.contracts.labels import PacketLabel
from bidesk.contracts.provider import EscalationConfig, ProviderResult, RunConfig
from bidesk.core.providers import FakeProvider
from bidesk.core.providers.oracle import gold_to_body
from bidesk.core.sources import FileSources

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCES = FileSources(REPO_ROOT)
DEMO_SOLICITATION = "Q-2026-014"

ORACLE = RunConfig(config_id="C-oracle", provider="oracle", model_alias="none", prompt_version="v2")
C2 = RunConfig(config_id="C2", provider="claude-cli", model_alias="haiku", prompt_version="v2")
C3 = RunConfig(config_id="C3", provider="claude-cli", model_alias="sonnet", prompt_version="v2")
C4 = RunConfig(
    config_id="C4",
    provider="claude-cli",
    model_alias="haiku",
    prompt_version="v2",
    recording_config_id="C2",
    escalation=EscalationConfig(config_id="C3", model_alias="sonnet", prompt_version="v2"),
)
A1 = RunConfig(
    config_id="A1",
    provider="claude-cli",
    model_alias="haiku",
    prompt_version="v2",
    recording_config_id="C2",
    verifier_enabled=False,
)


def packet_label(packet_id: str) -> PacketLabel:
    path = SOURCES.labels_dir() / "packets" / f"{packet_id}.json"
    return PacketLabel.model_validate_json(path.read_text(encoding="utf-8"))


def result(structured: dict[str, JsonValue] | None = None, error: str | None = None) -> ProviderResult:
    return ProviderResult(
        structured=structured,
        raw={},
        resolved_model_ids=["fake"],
        usage=None,
        cost_usd=0.0,
        cost_basis=None,
        duration_api_ms=None,
        wall_ms=0,
        cli_version=None,
        error=error,
    )


def oracle_result(packet_id: str) -> ProviderResult:
    return result(gold_to_body(packet_label(packet_id).facts).model_dump(mode="json"))


def receipt_packet_ids(solicitation_id: str) -> list[str]:
    return sorted(entry.packet_id for entry in SOURCES.receipt_log(solicitation_id))


def oracle_fake(solicitation_id: str, overrides: dict[str, ProviderResult] | None = None) -> FakeProvider:
    """Gold bodies for every packet in the receipt log (and its twins), with per-packet overrides."""
    packet_ids = receipt_packet_ids(solicitation_id) + [
        twin_id for twin_id in SOURCES.twin_packet_ids() if twin_id.startswith(solicitation_id)
    ]
    responses = {packet_id: oracle_result(packet_id) for packet_id in packet_ids}
    return FakeProvider({**responses, **(overrides or {})})
