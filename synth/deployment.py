"""Reads the hand-written rulebooks and writes the generated registers under deployments/quillfield/."""

import json
from datetime import date
from pathlib import Path

import yaml
from pydantic import TypeAdapter

from bidesk.contracts.rules import EffectiveDateEntry, LicenseRecord, Rulebook
from synth.world import SURETY_SNAPSHOTS, license_records

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
RULES_DIRECTORY = REPOSITORY_ROOT / "deployments" / "quillfield" / "rules"


def rulebook_in_effect(opening_date: date) -> Rulebook:
    entries = TypeAdapter(list[EffectiveDateEntry]).validate_python(
        yaml.safe_load((RULES_DIRECTORY / "effective_dates.yaml").read_text())
    )
    matching = [
        entry
        for entry in entries
        if entry.effective_from <= opening_date and (entry.effective_to is None or entry.effective_to >= opening_date)
    ]
    assert len(matching) == 1, f"expected exactly one rulebook in effect on {opening_date}"
    return Rulebook.model_validate(yaml.safe_load((RULES_DIRECTORY / matching[0].file).read_text()))


def surety_names_in_effect(opening_date: date) -> list[str]:
    in_effect = [snapshot for snapshot in SURETY_SNAPSHOTS if snapshot.effective_from <= opening_date]
    return max(in_effect, key=lambda snapshot: snapshot.effective_from).names


def license_registry() -> dict[str, LicenseRecord]:
    return {record.license_number: record for record in license_records()}


def write_registers(output_root: Path) -> list[Path]:
    registers = output_root / "deployments" / "quillfield" / "registers"
    registers.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    index_entries: list[dict[str, str]] = []
    for snapshot in SURETY_SNAPSHOTS:
        file_name = f"sureties_{snapshot.effective_from:%Y-%m}.csv"
        path = registers / file_name
        path.write_text("name\n" + "".join(f"{name}\n" for name in snapshot.names))
        index_entries.append({"file": file_name, "effective_from": snapshot.effective_from.isoformat()})
        written.append(path)
    index = registers / "sureties_index.yaml"
    index.write_text(
        "# FICTIONAL. City of Quillfield register of accepted sureties, by effective date.\n"
        + yaml.safe_dump(index_entries, sort_keys=False)
    )
    licenses = registers / "licenses.json"
    licenses.write_text(
        json.dumps(TypeAdapter(list[LicenseRecord]).dump_python(license_records(), mode="json"), indent=2) + "\n"
    )
    return [*written, index, licenses]
