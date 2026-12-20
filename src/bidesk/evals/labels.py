"""Ground truth from data/: packet and solicitation labels, guard scenarios and the dev/test split."""

from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from bidesk.contracts.base import canonical_json, sha256_hex
from bidesk.contracts.evals import Labels, Split
from bidesk.contracts.labels import GuardScenario, PacketLabel, SolicitationLabel

SPLITS = TypeAdapter(dict[Split, list[str]])


def _read_all[ModelT: BaseModel](directory: Path, model: type[ModelT]) -> list[ModelT]:
    return [model.model_validate_json(path.read_text(encoding="utf-8")) for path in sorted(directory.glob("*.json"))]


def load_labels(repo_root: Path) -> Labels:
    """Packet labels include the injection twins; guard scenarios come back in scenario-id order."""
    data_dir = repo_root / "data"
    packets = _read_all(data_dir / "labels" / "packets", PacketLabel)
    solicitations = _read_all(data_dir / "labels" / "solicitations", SolicitationLabel)
    scenarios = _read_all(data_dir / "guard_scenarios", GuardScenario)
    return Labels(
        packets={label.packet_id: label for label in packets},
        solicitations={label.solicitation_id: label for label in solicitations},
        guard_scenarios=sorted(scenarios, key=lambda scenario: scenario.scenario_id),
        splits=SPLITS.validate_json((data_dir / "splits.json").read_bytes()),
    )


def labels_digest(labels: Labels) -> str:
    """Fingerprint of every label, guard scenario and the split, so results name the ground truth they used."""
    return sha256_hex(canonical_json(labels.model_dump(mode="json")))
