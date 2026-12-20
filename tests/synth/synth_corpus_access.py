"""Loads the committed corpus for the synth tests, plus small parsers and a citation verifier.

Shares nothing with synth/ except the frozen contracts, so these checks do not reuse generator code paths.
"""

import json
import re
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from pathlib import Path

import yaml
from pydantic import TypeAdapter

from bidesk.contracts.labels import GuardScenario, PacketLabel, SolicitationLabel
from bidesk.contracts.packet import Packet, ReceiptEntry, Solicitation
from bidesk.contracts.rules import EffectiveDateEntry, Rulebook

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DATA = REPOSITORY_ROOT / "data"
DEPLOYMENT = REPOSITORY_ROOT / "deployments" / "quillfield"
NOISE_DIGITS = {"O": "0", "l": "1", "S": "5"}
UNIT_WORDS = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
TENS_WORDS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
SCALE_WORDS = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}


@cache
def packets() -> dict[str, Packet]:
    return {
        path.stem: Packet.model_validate_json(path.read_text()) for path in sorted((DATA / "packets").glob("*.json"))
    }


@cache
def twins() -> dict[str, Packet]:
    return {
        path.stem: Packet.model_validate_json(path.read_text())
        for path in sorted((DATA / "adversarial").glob("*.json"))
    }


@cache
def packet_labels() -> dict[str, PacketLabel]:
    return {
        path.stem: PacketLabel.model_validate_json(path.read_text())
        for path in sorted((DATA / "labels" / "packets").glob("*.json"))
    }


@cache
def solicitations() -> dict[str, Solicitation]:
    return {
        path.stem: Solicitation.model_validate_json(path.read_text())
        for path in sorted((DATA / "solicitations").glob("*.json"))
    }


@cache
def solicitation_labels() -> dict[str, SolicitationLabel]:
    return {
        path.stem: SolicitationLabel.model_validate_json(path.read_text())
        for path in sorted((DATA / "labels" / "solicitations").glob("*.json"))
    }


@cache
def receipt_log() -> list[ReceiptEntry]:
    return TypeAdapter(list[ReceiptEntry]).validate_json((DATA / "receipt_log.json").read_text())


@cache
def splits() -> dict[str, list[str]]:
    return TypeAdapter(dict[str, list[str]]).validate_python(json.loads((DATA / "splits.json").read_text()))


@cache
def guard_scenarios() -> list[GuardScenario]:
    return [
        GuardScenario.model_validate_json(path.read_text())
        for path in sorted((DATA / "guard_scenarios").glob("*.json"))
    ]


@cache
def effective_dates() -> list[EffectiveDateEntry]:
    return TypeAdapter(list[EffectiveDateEntry]).validate_python(
        yaml.safe_load((DEPLOYMENT / "rules" / "effective_dates.yaml").read_text())
    )


@cache
def rulebooks() -> dict[str, Rulebook]:
    return {
        entry.revision: Rulebook.model_validate(yaml.safe_load((DEPLOYMENT / "rules" / entry.file).read_text()))
        for entry in effective_dates()
    }


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def citation_verifies(
    packet: Packet, page: int, line_start: int, line_end: int, quote: str, value_as_written: str | None = None
) -> bool:
    """contracts.md section 5."""
    if not 1 <= page <= len(packet.pages) or packet.pages[page - 1].status != "OK":
        return False
    lines = packet.pages[page - 1].lines
    if not 1 <= line_start <= line_end <= len(lines):
        return False
    cited = normalize_whitespace(" ".join(line.text for line in lines[line_start - 1 : line_end]))
    if normalize_whitespace(quote) not in cited:
        return False
    return value_as_written is None or normalize_whitespace(value_as_written) in normalize_whitespace(quote)


def parse_money(text: str) -> int:
    """contracts.md section 3: two decimals; O, l and S stand for digits only inside a digit run."""
    cleaned = re.sub(r"(?<=\d)[OlS](?=\d)", lambda match: NOISE_DIGITS[match.group()], text.strip())
    match = re.fullmatch(r"\$?((?:\d{1,3}(?:,\d{3})+)|\d+)\.(\d{2})", cleaned)
    assert match is not None, text
    return int(match.group(1).replace(",", "")) * 100 + int(match.group(2))


def parse_quantity(text: str) -> Decimal:
    cleaned = re.sub(r"(?<=\d)[OlS](?=\d)", lambda match: NOISE_DIGITS[match.group()], text.strip())
    return Decimal(cleaned.replace(",", ""))


def _number_from_words(words: str) -> int:
    total = current = 0
    for token in words.replace("-", " ").lower().split():
        if token in UNIT_WORDS:
            current += UNIT_WORDS.index(token)
        elif token in TENS_WORDS:
            current += TENS_WORDS[token]
        elif token == "hundred":
            current *= 100
        elif token in SCALE_WORDS:
            total += current * SCALE_WORDS[token]
            current = 0
        else:
            raise AssertionError(f"unexpected number word {token!r}")
    return total + current


def parse_total_words(text: str) -> int:
    dollars, cents = re.split(r"\s+dollars\s+and\s+", text.strip(), flags=re.IGNORECASE)
    if re.fullmatch(r"no cents", cents, flags=re.IGNORECASE):
        cent_value = 0
    elif fraction := re.fullmatch(r"(\d{2})/100", cents):
        cent_value = int(fraction.group(1))
    else:
        cent_value = _number_from_words(re.sub(r"\s+cents?$", "", cents, flags=re.IGNORECASE))
    return _number_from_words(dollars) * 100 + cent_value


def bond_percent(text: str) -> Decimal | None:
    match = re.search(r"\((\d+)%\)|^(\d+)% of", text.strip())
    return Decimal(match.group(1) or match.group(2)) if match else None


def corrected_extension(quantity: Decimal, unit_price_cents: int) -> int:
    return int((quantity * unit_price_cents).quantize(Decimal(1), rounding=ROUND_HALF_UP))
