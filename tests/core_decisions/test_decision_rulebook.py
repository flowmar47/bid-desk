from datetime import date
from pathlib import Path

import pytest
import yaml
from pydantic import TypeAdapter

from bidesk.contracts.rules import LicensePeriod, LicenseRecord, NoRulebookInEffect, SuretySnapshot
from bidesk.core.rulebook import (
    FileLicenseRegistry,
    NoSuretySnapshotInEffect,
    load_rulebook,
    load_surety_snapshots,
    surety_snapshot_for,
)
from tests.core_decisions.decision_builders import make_rulebook, older_rulebook


def write_rules(deployment_dir: Path, table: list[dict[str, str | None]]) -> None:
    rules_dir = deployment_dir / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "effective_dates.yaml").write_text(yaml.safe_dump(table))
    for rulebook in (older_rulebook(), make_rulebook()):
        (rules_dir / f"{rulebook.revision}.yaml").write_text(yaml.safe_dump(rulebook.model_dump(mode="json")))


TABLE: list[dict[str, str | None]] = [
    {
        "revision": "QPC-2025-11",
        "file": "QPC-2025-11.yaml",
        "effective_from": "2025-11-01",
        "effective_to": "2026-02-28",
    },
    {"revision": "QPC-2026-03", "file": "QPC-2026-03.yaml", "effective_from": "2026-03-01", "effective_to": None},
]


@pytest.mark.parametrize(
    ("opening", "revision"),
    [
        (date(2025, 11, 1), "QPC-2025-11"),
        (date(2026, 2, 28), "QPC-2025-11"),
        (date(2026, 3, 1), "QPC-2026-03"),
        (date(2026, 3, 2), "QPC-2026-03"),
        (date(2031, 1, 1), "QPC-2026-03"),
    ],
)
def test_rulebook_in_effect_on_the_opening_date(tmp_path: Path, opening: date, revision: str) -> None:
    write_rules(tmp_path, TABLE)
    assert load_rulebook(tmp_path, opening).revision == revision


def test_no_rulebook_before_the_first_effective_date(tmp_path: Path) -> None:
    write_rules(tmp_path, TABLE)
    with pytest.raises(NoRulebookInEffect, match="none"):
        load_rulebook(tmp_path, date(2025, 10, 31))


def test_a_gap_in_the_table_never_falls_back(tmp_path: Path) -> None:
    gapped = [TABLE[0] | {"effective_to": "2026-02-20"}, TABLE[1]]
    write_rules(tmp_path, gapped)
    with pytest.raises(NoRulebookInEffect):
        load_rulebook(tmp_path, date(2026, 2, 25))


def test_overlapping_rulebooks_are_refused(tmp_path: Path) -> None:
    overlapping = [TABLE[0] | {"effective_to": None}, TABLE[1]]
    write_rules(tmp_path, overlapping)
    with pytest.raises(NoRulebookInEffect, match=r"QPC-2025-11, QPC-2026-03"):
        load_rulebook(tmp_path, date(2026, 3, 5))


def test_a_file_holding_another_revision_is_refused(tmp_path: Path) -> None:
    mislabeled = [TABLE[0], TABLE[1] | {"file": "QPC-2025-11.yaml"}]
    write_rules(tmp_path, mislabeled)
    with pytest.raises(ValueError, match="holds revision QPC-2025-11"):
        load_rulebook(tmp_path, date(2026, 3, 5))


def write_sureties(deployment_dir: Path) -> None:
    registers = deployment_dir / "registers"
    registers.mkdir(parents=True)
    (registers / "sureties_index.yaml").write_text(
        "- file: sureties_2026-03.csv\n  effective_from: 2026-03-01\n"
        "- file: sureties_2025-11.csv\n  effective_from: 2025-11-01\n"
    )
    (registers / "sureties_2025-11.csv").write_text("name\nNorthgate Surety Company\n")
    (registers / "sureties_2026-03.csv").write_text("name\nNorthgate Surety Company\n\n  Bluefin Bonding Co  \n")


def test_surety_snapshots_load_sorted_and_trimmed(tmp_path: Path) -> None:
    write_sureties(tmp_path)
    snapshots = load_surety_snapshots(tmp_path)
    assert [snapshot.effective_from for snapshot in snapshots] == [date(2025, 11, 1), date(2026, 3, 1)]
    assert snapshots[1].names == ["Northgate Surety Company", "Bluefin Bonding Co"]


@pytest.mark.parametrize(
    ("opening", "effective_from"),
    [
        (date(2025, 11, 1), date(2025, 11, 1)),
        (date(2026, 2, 28), date(2025, 11, 1)),
        (date(2026, 3, 1), date(2026, 3, 1)),
    ],
)
def test_surety_snapshot_is_the_latest_on_or_before_the_opening(opening: date, effective_from: date) -> None:
    snapshots = [
        SuretySnapshot(effective_from=date(2026, 3, 1), names=["B"]),
        SuretySnapshot(effective_from=date(2025, 11, 1), names=["A"]),
    ]
    assert surety_snapshot_for(snapshots, opening).effective_from == effective_from


def test_no_surety_snapshot_before_the_first(tmp_path: Path) -> None:
    with pytest.raises(NoSuretySnapshotInEffect):
        surety_snapshot_for([SuretySnapshot(effective_from=date(2025, 11, 1), names=[])], date(2025, 10, 1))


def license_records() -> list[LicenseRecord]:
    return [
        LicenseRecord(
            license_number="804512",
            holder_name="Granite Ledger Co",
            license_class="B",
            periods=[
                LicensePeriod(start=date(2024, 1, 1), end=date(2025, 12, 31), status="ACTIVE"),
                LicensePeriod(start=date(2026, 2, 1), end=date(2026, 2, 28), status="SUSPENDED"),
                LicensePeriod(start=date(2026, 3, 1), end=date(2027, 2, 28), status="ACTIVE"),
            ],
        )
    ]


@pytest.mark.parametrize(
    ("as_of", "status"),
    [
        (date(2025, 6, 1), "ACTIVE"),
        (date(2026, 1, 15), "EXPIRED"),
        (date(2026, 2, 10), "SUSPENDED"),
        (date(2026, 3, 1), "ACTIVE"),
        (date(2027, 3, 1), "EXPIRED"),
    ],
)
def test_license_status_on_a_date(tmp_path: Path, as_of: date, status: str) -> None:
    registers = tmp_path / "registers"
    registers.mkdir()
    (registers / "licenses.json").write_bytes(TypeAdapter(list[LicenseRecord]).dump_json(license_records()))
    result = FileLicenseRegistry.from_deployment(tmp_path).status("804512", as_of)
    assert result is not None
    assert (result.status, result.as_of, result.license_class, result.holder_name) == (
        status,
        as_of,
        "B",
        "Granite Ledger Co",
    )


def test_unknown_license_number_is_none() -> None:
    assert FileLicenseRegistry(license_records()).status("000001", date(2026, 3, 1)) is None
