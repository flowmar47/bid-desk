"""Surface forms the generator writes (contracts.md section 3), OCR-style noise and stable JSON output."""

import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import JsonValue

MoneyStyle = Literal["dollar_commas", "plain_commas", "dollar_plain"]
WordsCents = Literal["fraction", "words"]

ONES = [
    "Zero",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
]
TENS = ["_", "_", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
SCALES = ((1_000_000_000, "Billion"), (1_000_000, "Million"), (1_000, "Thousand"))


def seeded_int(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


def round_half_up_cents(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def money(cents: int, style: MoneyStyle) -> str:
    dollars, remainder = divmod(cents, 100)
    if style == "dollar_plain":
        return f"${dollars}.{remainder:02d}"
    body = f"{dollars:,}.{remainder:02d}"
    return f"${body}" if style == "dollar_commas" else body


def quantity(value: Decimal) -> str:
    whole, _, fraction = format(value.normalize(), "f").partition(".")
    return f"{int(whole):,}" + (f".{fraction}" if fraction else "")


def _under_thousand(number: int) -> list[str]:
    words: list[str] = []
    hundreds, rest = divmod(number, 100)
    if hundreds:
        words += [ONES[hundreds], "Hundred"]
    if rest >= 20:
        tens, ones = divmod(rest, 10)
        words.append(TENS[tens] + (f"-{ONES[ones]}" if ones else ""))
    elif rest:
        words.append(ONES[rest])
    return words


def number_words(number: int) -> str:
    if number == 0:
        return "Zero"
    words: list[str] = []
    for scale, name in SCALES:
        count, number = divmod(number, scale)
        if count:
            words += [*_under_thousand(count), name]
    return " ".join(words + _under_thousand(number))


def total_words(cents: int, cents_style: WordsCents, upper: bool) -> str:
    dollars, remainder = divmod(cents, 100)
    if remainder == 0:
        tail = "No Cents"
    elif cents_style == "words" and remainder > 1:
        tail = f"{number_words(remainder)} Cents"
    else:
        tail = f"{remainder:02d}/100"
    text = f"{number_words(dollars)} Dollars and {tail}"
    return text.upper() if upper else text


def percent_text(value: Decimal, style: Literal["plain", "spaced", "word"]) -> str:
    if style == "word" and value == value.to_integral_value():
        return f"{int(value)} percent"
    return f"{value:.1f} %" if style == "spaced" else f"{value:.1f}%"


def validity_text(days: int, style: Literal["paren_calendar", "calendar", "paren", "bare"]) -> str:
    word = number_words(days).lower()
    return {
        "paren_calendar": f"{word} ({days}) calendar days",
        "calendar": f"{days} calendar days",
        "paren": f"{word} ({days}) days",
        "bare": f"{days} days",
    }[style]


NOISE = {"0": "O", "1": "l", "5": "S"}


def noise_positions(text: str) -> list[int]:
    """Digits 0, 1 or 5 with a digit on both sides: inside a digit run under any reading of the grammar."""
    return [
        index
        for index in range(1, len(text) - 1)
        if text[index] in NOISE and text[index - 1].isdigit() and text[index + 1].isdigit()
    ]


def add_noise(text: str, seed: str) -> str:
    positions = noise_positions(text)
    if not positions:
        return text
    index = positions[seeded_int(seed, text) % len(positions)]
    return text[:index] + NOISE[text[index]] + text[index + 1 :]


def _is_leaf(value: JsonValue) -> bool:
    if isinstance(value, dict):
        return all(not isinstance(item, dict | list) for item in value.values())
    if isinstance(value, list):
        return all(not isinstance(item, dict | list) for item in value) and len(value) <= 12
    return True


def compact_json(value: JsonValue, indent: int = 0) -> str:
    """Pretty JSON that keeps every flat object (a packet line, a cited field) on one line."""
    if _is_leaf(value):
        return json.dumps(value, ensure_ascii=False)
    pad, inner = " " * indent, " " * (indent + 2)
    if isinstance(value, dict):
        body = ",\n".join(
            f"{inner}{json.dumps(key, ensure_ascii=False)}: {compact_json(item, indent + 2)}"
            for key, item in value.items()
        )
        return "{\n" + body + "\n" + pad + "}"
    if isinstance(value, list):
        body = ",\n".join(inner + compact_json(item, indent + 2) for item in value)
        return "[\n" + body + "\n" + pad + "]"
    return json.dumps(value, ensure_ascii=False)
