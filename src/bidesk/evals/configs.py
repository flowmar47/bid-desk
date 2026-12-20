"""Eval configurations (one per report row, from evals/configs.yaml) and the packets each one covers."""

import re
from pathlib import Path
from typing import Literal, Protocol, Self

import yaml
from pydantic import model_validator

from bidesk.contracts.base import Contract
from bidesk.contracts.evals import Split
from bidesk.contracts.provider import Effort, EscalationConfig, RunConfig, Sources
from bidesk.core.prompts import PROMPT_VERSIONS
from bidesk.core.rules.receipt import classify_receipts
from bidesk.core.sources import FileSources

CONFIGS_PATH = Path("evals") / "configs.yaml"
RECORDINGS_PATH = Path("evals") / "recordings"
DEV_ITERATION_PATTERN = re.compile(r"dev-iter-(\d+)")

ProviderKind = Literal["regex-baseline", "oracle", "claude-cli"]


def dev_iteration_number(config_id: str) -> int | None:
    match = DEV_ITERATION_PATTERN.fullmatch(config_id)
    return int(match.group(1)) if match else None


class EvalSources(Sources, Protocol):
    """The repository data the harness reads: the pipeline's Sources plus splits, twins and labels."""

    def split_solicitation_ids(self, split: Split) -> list[str]: ...

    def twin_packet_ids(self, split: Split | None = None) -> list[str]: ...

    def labels_dir(self) -> Path: ...


class EvalConfig(Contract):
    config_id: str
    description: str
    provider: ProviderKind
    model_alias: str
    prompt_version: str
    verifier_enabled: bool = True
    recording_config_id: str | None = None
    repeat: int = 0
    effort: Effort | None = None
    escalation: EscalationConfig | None = None
    max_budget_usd_per_call: float = 0.75
    splits: list[Split]
    include_twins: bool = False
    packet_ids: list[str] | None = None
    enabled: bool = True

    def run_config(self) -> RunConfig:
        return RunConfig(
            config_id=self.config_id,
            provider=self.provider,
            model_alias=self.model_alias,
            prompt_version=self.prompt_version,
            verifier_enabled=self.verifier_enabled,
            escalation=self.escalation,
            max_budget_usd_per_call=self.max_budget_usd_per_call,
            recording_config_id=self.recording_config_id,
            repeat=self.repeat,
            effort=self.effort,
        )

    def replays_only(self) -> bool:
        """Routing and ablation rows re-read another config's recordings; a stability repeat is a new call."""
        return self.recording_config_id is not None and self.repeat == 0


class EvalConfigFile(Contract):
    recommended_config_id: str
    configs: list[EvalConfig]

    @model_validator(mode="after")
    def check_references(self) -> Self:
        by_id = {entry.config_id: entry for entry in self.configs}
        if len(by_id) != len(self.configs):
            raise ValueError("config ids must be unique")
        if self.recommended_config_id not in by_id:
            raise ValueError(f"recommended_config_id {self.recommended_config_id} is not a configured config")
        for entry in self.configs:
            if dev_iteration_number(entry.config_id) is not None and entry.splits != ["dev"]:
                raise ValueError(f"{entry.config_id}: dev iterations run on the dev split only")
            if entry.prompt_version not in PROMPT_VERSIONS:
                raise ValueError(f"{entry.config_id}: prompt version {entry.prompt_version} is not in core/prompts")
            if entry.repeat and entry.recording_config_id is None:
                raise ValueError(f"{entry.config_id}: a repeat names the config whose recordings it extends")
            targets = [(entry.recording_config_id, entry.model_alias, entry.prompt_version, entry.effort)]
            if (escalation := entry.escalation) is not None:
                targets.append(
                    (escalation.config_id, escalation.model_alias, escalation.prompt_version, escalation.effort)
                )
            for target_id, model_alias, prompt_version, effort in targets:
                if target_id is None:
                    continue
                target = by_id.get(target_id)
                # A replayed request carries this row's alias and prompt, so a mismatch could never find a recording.
                if target is None or target.provider != "claude-cli" or target.recording_config_id is not None:
                    raise ValueError(f"{entry.config_id}: {target_id} must be a configured claude-cli config")
                if (target.model_alias, target.prompt_version, target.effort) != (model_alias, prompt_version, effort):
                    raise ValueError(f"{entry.config_id}: alias, prompt version and effort must match {target_id}")
        return self

    def find(self, config_id: str) -> EvalConfig | None:
        """Case-insensitive, so `make record CONFIG=c2` finds C2."""
        return next((entry for entry in self.configs if entry.config_id.lower() == config_id.lower()), None)

    def enabled(self) -> list[EvalConfig]:
        return [entry for entry in self.configs if entry.enabled]


def open_sources(repo_root: Path) -> EvalSources:
    return FileSources(repo_root)


def load_eval_configs(repo_root: Path) -> EvalConfigFile:
    document = yaml.safe_load((repo_root / CONFIGS_PATH).read_text(encoding="utf-8"))
    return EvalConfigFile.model_validate(document)


def operative_packet_ids(sources: EvalSources, split: Split) -> list[str]:
    """LATE and SUPERSEDED submissions never reach a model, so they are never recorded or replayed."""
    operative: list[str] = []
    for solicitation_id in sources.split_solicitation_ids(split):
        statuses = classify_receipts(sources.solicitation(solicitation_id), sources.receipt_log(solicitation_id))
        operative += [packet_id for packet_id, status in statuses.items() if status == "OPERATIVE"]
    return sorted(operative)


def covered_packet_ids(entry: EvalConfig, sources: EvalSources, splits: list[Split]) -> list[str]:
    """Every packet the config sends to its provider in these splits, sorted by packet id."""
    operative = {packet_id for split in splits for packet_id in operative_packet_ids(sources, split)}
    twins = {packet_id for split in splits for packet_id in sources.twin_packet_ids(split)}
    if entry.packet_ids is not None:
        return sorted(set(entry.packet_ids) & (operative | twins))
    return sorted(operative | twins if entry.include_twins else operative)
