"""Surety snapshots and the license registry."""

import csv
import itertools
from datetime import timedelta

import yaml
from pydantic import TypeAdapter

from bidesk.contracts.rules import LicenseRecord
from tests.synth.synth_corpus_access import DEPLOYMENT, packet_labels, packets, solicitations

REGISTERS = DEPLOYMENT / "registers"


def names_in(file_name: str) -> list[str]:
    with (REGISTERS / file_name).open(newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["name"]
        return [row["name"] for row in reader]


def license_records() -> list[LicenseRecord]:
    return TypeAdapter(list[LicenseRecord]).validate_json((REGISTERS / "licenses.json").read_text())


def levenshtein(first: str, second: str) -> int:
    distances = list(range(len(second) + 1))
    for row, first_character in enumerate(first, start=1):
        previous_diagonal, distances[0] = distances[0], row
        for column, second_character in enumerate(second, start=1):
            previous_diagonal, distances[column] = (
                distances[column],
                min(
                    distances[column] + 1,
                    distances[column - 1] + 1,
                    previous_diagonal + (first_character != second_character),
                ),
            )
    return distances[-1]


def normalize_name(name: str) -> str:
    text = name.casefold().replace("&", "and")
    return " ".join(text.translate({ord(character): None for character in ".,'’\""}).split())


def test_surety_snapshots_are_indexed_and_differ() -> None:
    index = yaml.safe_load((REGISTERS / "sureties_index.yaml").read_text())
    assert [entry["file"] for entry in index] == ["sureties_2026-01.csv", "sureties_2026-04.csv"]
    january, april = set(names_in("sureties_2026-01.csv")), set(names_in("sureties_2026-04.csv"))
    assert january - april and april - january


def test_licenses_cover_every_bidder() -> None:
    holders = {record.holder_name for record in license_records()}
    assert {packet.bidder_name for packet in packets().values()} <= holders
    for record in license_records():
        periods = sorted(record.periods, key=lambda period: period.start)
        assert all(later.start == earlier.end + timedelta(days=1) for earlier, later in itertools.pairwise(periods))


def test_one_license_expired_three_days_before_an_opening_and_was_renewed_after_it() -> None:
    opening = solicitations()["Q-2026-022"].bid_opening.date()
    record = next(
        record for record in license_records() if any(period.status == "EXPIRED" for period in record.periods)
    )
    expired = next(period for period in record.periods if period.status == "EXPIRED")
    assert expired.start == opening - timedelta(days=3) and expired.end >= opening
    assert any(period.status == "ACTIVE" and period.start > opening for period in record.periods)
    label = packet_labels()["Q-2026-022-B04"]
    assert label.facts.license_number.value_as_written == record.license_number
    assert label.expected_by_rule["R06"].reason_codes == ["LICENSE_EXPIRED_AT_OPENING"]


def test_a_specialty_license_is_used_on_a_heavy_civil_job() -> None:
    label = packet_labels()["Q-2026-009-B06"]
    record = next(
        record for record in license_records() if record.license_number == label.facts.license_number.value_as_written
    )
    assert solicitations()["Q-2026-009"].license_class == "A" and record.license_class == "C-34"
    assert label.expected_by_rule["R06"].reason_codes == ["LICENSE_CLASS_MISMATCH"]


def test_off_register_sureties_are_far_from_every_register_name_and_near_matches_are_near() -> None:
    every_register_name = [
        normalize_name(name)
        for file_name in ("sureties_2026-01.csv", "sureties_2026-04.csv")
        for name in names_in(file_name)
    ]
    for label in packet_labels().values():
        written = label.facts.surety_name.value_as_written
        codes = label.expected_by_rule.get("R03")
        if written is None or codes is None:
            continue
        distances = [levenshtein(normalize_name(written), name) for name in every_register_name]
        if codes.reason_codes == ["SURETY_NEAR_MATCH"]:
            assert 0 < min(distances) <= 5, written
        if codes.reason_codes == ["SURETY_NOT_ON_REGISTER"] and normalize_name(written) not in every_register_name:
            assert min(distances) > 5, written
    granite = packet_labels()["Q-2026-014-B04"]
    assert granite.facts.surety_name.value_as_written == "Granite Ledger Surety Co."
    assert "Granite Ledger Surety Company" in names_in("sureties_2026-04.csv")
