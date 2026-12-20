"""Deployment configuration: the rulebook in effect on an opening date, the surety register and the license file."""

import csv
import json
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, TypeAdapter

from bidesk.contracts.rules import (
    EffectiveDateEntry,
    LicenseRecord,
    LicenseStatus,
    NoRulebookInEffect,
    Rulebook,
    SuretySnapshot,
)


class NoSuretySnapshotInEffect(LookupError):
    pass


class _SuretyIndexEntry(BaseModel):
    file: str
    effective_from: date


def load_rulebook(deployment_dir: Path, opening_date: date) -> Rulebook:
    """Both bounds are inclusive. Anything other than exactly one entry in effect raises; there is no fallback."""
    rules_dir = deployment_dir / "rules"
    entries = TypeAdapter(list[EffectiveDateEntry]).validate_python(
        yaml.safe_load((rules_dir / "effective_dates.yaml").read_text())
    )
    in_effect = [
        entry
        for entry in entries
        if entry.effective_from <= opening_date and (entry.effective_to is None or entry.effective_to >= opening_date)
    ]
    if len(in_effect) != 1:
        revisions = ", ".join(entry.revision for entry in in_effect) or "none"
        raise NoRulebookInEffect(f"rulebooks in effect on {opening_date.isoformat()}: {revisions}")
    entry = in_effect[0]
    rulebook = Rulebook.model_validate(yaml.safe_load((rules_dir / entry.file).read_text()))
    if rulebook.revision != entry.revision:
        raise ValueError(
            f"{entry.file} holds revision {rulebook.revision}, the effective-date table says {entry.revision}"
        )
    return rulebook


def load_surety_snapshots(deployment_dir: Path) -> list[SuretySnapshot]:
    registers_dir = deployment_dir / "registers"
    index = TypeAdapter(list[_SuretyIndexEntry]).validate_python(
        yaml.safe_load((registers_dir / "sureties_index.yaml").read_text())
    )
    snapshots = []
    for entry in index:
        with (registers_dir / entry.file).open(newline="") as register:
            names = [row["name"].strip() for row in csv.DictReader(register) if row["name"].strip()]
        snapshots.append(SuretySnapshot(effective_from=entry.effective_from, names=names))
    return sorted(snapshots, key=lambda snapshot: snapshot.effective_from)


def surety_snapshot_for(snapshots: list[SuretySnapshot], opening_date: date) -> SuretySnapshot:
    in_effect = [snapshot for snapshot in snapshots if snapshot.effective_from <= opening_date]
    if not in_effect:
        raise NoSuretySnapshotInEffect(f"no surety register snapshot in effect on {opening_date.isoformat()}")
    return max(in_effect, key=lambda snapshot: snapshot.effective_from)


class FileLicenseRegistry:
    """LicenseRegistry backed by licenses.json. A date outside every period reads as EXPIRED, not as unknown."""

    def __init__(self, records: list[LicenseRecord]) -> None:
        self._records = {record.license_number: record for record in records}

    @classmethod
    def from_deployment(cls, deployment_dir: Path) -> "FileLicenseRegistry":
        licenses_path = deployment_dir / "registers" / "licenses.json"
        return cls(TypeAdapter(list[LicenseRecord]).validate_python(json.loads(licenses_path.read_text())))

    def status(self, license_number: str, as_of: date) -> LicenseStatus | None:
        record = self._records.get(license_number)
        if record is None:
            return None
        covering = [period for period in record.periods if period.start <= as_of <= period.end]
        state = max(covering, key=lambda period: period.start).status if covering else "EXPIRED"
        return LicenseStatus(
            license_number=record.license_number,
            holder_name=record.holder_name,
            license_class=record.license_class,
            status=state,
            as_of=as_of,
        )
