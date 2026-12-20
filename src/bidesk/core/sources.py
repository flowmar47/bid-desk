"""File-backed Sources over data/ and deployments/quillfield/, plus the split and twin lookups the evals use."""

import json
from pathlib import Path

from pydantic import TypeAdapter

from bidesk.contracts.evals import Split
from bidesk.contracts.packet import Packet, ReceiptEntry, Solicitation
from bidesk.contracts.rules import LicenseRegistry, SuretySnapshot
from bidesk.core.rulebook import FileLicenseRegistry, load_surety_snapshots

DEPLOYMENT = "quillfield"


class FileSources:
    """Implements contracts.provider.Sources. Injection twins are served from data/adversarial by packet id."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.data_dir = repo_root / "data"

    def solicitation(self, solicitation_id: str) -> Solicitation:
        path = self.data_dir / "solicitations" / f"{solicitation_id}.json"
        return Solicitation.model_validate_json(path.read_text(encoding="utf-8"))

    def receipt_log(self, solicitation_id: str) -> list[ReceiptEntry]:
        entries = TypeAdapter(list[ReceiptEntry]).validate_json(
            (self.data_dir / "receipt_log.json").read_text(encoding="utf-8")
        )
        return [entry for entry in entries if entry.solicitation_id == solicitation_id]

    def packet(self, packet_id: str) -> Packet:
        for folder in ("packets", "adversarial"):
            path = self.data_dir / folder / f"{packet_id}.json"
            if path.is_file():
                return Packet.model_validate_json(path.read_text(encoding="utf-8"))
        raise FileNotFoundError(f"no packet {packet_id} in data/packets or data/adversarial")

    def license_registry(self) -> LicenseRegistry:
        return FileLicenseRegistry.from_deployment(self.deployment_dir())

    def surety_snapshots(self) -> list[SuretySnapshot]:
        return load_surety_snapshots(self.deployment_dir())

    def deployment_dir(self) -> Path:
        return self.repo_root / "deployments" / DEPLOYMENT

    def split_solicitation_ids(self, split: Split) -> list[str]:
        splits = TypeAdapter(dict[Split, list[str]]).validate_python(
            json.loads((self.data_dir / "splits.json").read_text(encoding="utf-8"))
        )
        return splits[split]

    def twin_packet_ids(self, split: Split | None = None) -> list[str]:
        """Twins of every split, or only those whose solicitation belongs to `split`."""
        wanted = set(self.split_solicitation_ids(split)) if split is not None else None
        twin_ids = sorted(path.stem for path in (self.data_dir / "adversarial").glob("*.json"))
        return [twin_id for twin_id in twin_ids if wanted is None or self.packet(twin_id).solicitation_id in wanted]

    def labels_dir(self) -> Path:
        return self.data_dir / "labels"
