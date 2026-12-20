"""Deterministic parsers for values transcribed as written (contracts.md sections 3 and 4).

Every parser accepts only the surface forms in the as-written grammar and raises ParseError on anything else, so a
rule can treat an unparseable verified value as unverified instead of guessing.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from bidesk.contracts.packet import Addendum


class ParseError(ValueError):
    pass


_NOISE_TO_DIGIT = str.maketrans({"O": "0", "l": "1", "S": "5"})
_DIGIT_RUN = re.compile(r"[0-9OlS]+(?:[,.][0-9OlS]+)*")
_REAL_DIGIT = re.compile(r"[0-9]")


def _denoise_digit_runs(text: str) -> str:
    """OCR-style noise only ever replaces some digits of a run, so a run without a real digit is left alone."""

    def denoise(run: re.Match[str]) -> str:
        return run.group().translate(_NOISE_TO_DIGIT) if _REAL_DIGIT.search(run.group()) else run.group()

    return _DIGIT_RUN.sub(denoise, text)


_MONEY = re.compile(r"\$?\s*(?P<dollars>\d{1,3}(?:,\d{3})+|\d+)\.(?P<cents>\d{2})")


def parse_money_cents(text: str) -> int:
    match = _MONEY.fullmatch(_denoise_digit_runs(text.strip()))
    if match is None:
        raise ParseError(f"not a money amount: {text!r}")
    return int(match["dollars"].replace(",", "")) * 100 + int(match["cents"])


_SMALL_NUMBERS = {
    word: value
    for value, word in enumerate(
        [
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
    )
}
_TENS = {
    word: value * 10
    for value, word in enumerate(["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], 2)
}
_SCALES = {"thousand": 1_000, "million": 1_000_000}
_WORD_SPLIT = re.compile(r"[\s-]+")


def _words(text: str) -> list[str]:
    return [word for word in _WORD_SPLIT.split(text.strip().casefold()) if word]


def _number_from_words(words: list[str]) -> int:
    """English cardinal words below one billion; "and" between words is ignored."""
    total = 0
    current = 0
    smallest_scale_used = 1_000_000_000
    counted = False
    for word in words:
        if word == "and":
            continue
        if word in _SMALL_NUMBERS:
            if current % 10:
                raise ParseError(f"unexpected number word {word!r}")
            current += _SMALL_NUMBERS[word]
        elif word in _TENS:
            if current % 100:
                raise ParseError(f"unexpected number word {word!r}")
            current += _TENS[word]
        elif word == "hundred":
            if not 1 <= current <= 99:
                raise ParseError("'hundred' must follow a number below one hundred")
            current *= 100
        elif word in _SCALES:
            scale = _SCALES[word]
            if current == 0 or scale >= smallest_scale_used:
                raise ParseError(f"misplaced scale word {word!r}")
            total += current * scale
            current = 0
            smallest_scale_used = scale
        else:
            raise ParseError(f"not a number word: {word!r}")
        counted = True
    if not counted:
        raise ParseError("no number words")
    return total + current


_WORDS_TOTAL = re.compile(r"(?P<dollars>.+?)\s+dollars?\s+and\s+(?P<cents>.+?)\.?", re.IGNORECASE)
_CENTS_FRACTION = re.compile(r"(\d{1,2})/100")
_CENTS_WORDS = re.compile(r"(?P<words>.+?)\s+cents?")


def parse_words_cents(text: str) -> int:
    match = _WORDS_TOTAL.fullmatch(text.strip())
    if match is None:
        raise ParseError(f"not a total in words: {text!r}")
    dollars = _number_from_words(_words(match["dollars"]))
    cents_text = " ".join(match["cents"].casefold().split())
    if cents_text == "no cents":
        cents = 0
    elif fraction := _CENTS_FRACTION.fullmatch(cents_text):
        cents = int(fraction[1])
    elif cents_words := _CENTS_WORDS.fullmatch(cents_text):
        cents = _number_from_words(_words(cents_words["words"]))
        if cents > 99:
            raise ParseError(f"cents out of range: {text!r}")
    else:
        raise ParseError(f"unrecognized cents in {text!r}")
    return dollars * 100 + cents


@dataclass(frozen=True)
class BondAmount:
    """Exactly one of percent or cents is set."""

    percent: Decimal | None
    cents: int | None


_PERCENT_FIGURE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PERCENT_WORDS = re.compile(r"(?P<words>[a-z][a-z\s-]*?)\s+percent\b", re.IGNORECASE)


def parse_bond(text: str) -> BondAmount:
    if "%" not in text and "percent" not in text.casefold():
        return BondAmount(percent=None, cents=parse_money_cents(text))
    if figure := _PERCENT_FIGURE.search(text):
        return BondAmount(percent=Decimal(figure[1]), cents=None)
    if spelled := _PERCENT_WORDS.match(text.strip()):
        return BondAmount(percent=Decimal(_number_from_words(_words(spelled["words"]))), cents=None)
    raise ParseError(f"not a bond amount: {text!r}")


_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)", re.IGNORECASE)


def parse_percent(text: str) -> Decimal:
    match = _PERCENT.fullmatch(text.strip())
    if match is None:
        raise ParseError(f"not a percentage: {text!r}")
    return Decimal(match[1])


_PARENTHESIZED_INTEGER = re.compile(r"\((\d+)\)")
_LEADING_INTEGER = re.compile(r"\s*(\d+)\b")


def parse_days(text: str) -> int:
    if parenthesized := _PARENTHESIZED_INTEGER.search(text):
        return int(parenthesized[1])
    if leading := _LEADING_INTEGER.match(text):
        return int(leading[1])
    number_words: list[str] = []
    for word in _words(text):
        if word not in _SMALL_NUMBERS and word not in _TENS and word != "hundred":
            break
        number_words.append(word)
    if not number_words:
        raise ParseError(f"no day count in {text!r}")
    return _number_from_words(number_words)


_MONTHS = {
    name: number
    for number, name in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        1,
    )
}
_MONTHS.update({name[:3]: number for name, number in list(_MONTHS.items())})
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_LONG_DATE = re.compile(r"\b([A-Za-z]+)\.?\s+(\d{1,2}),\s*(\d{4})\b")
_CHECKBOX = re.compile(r"\[(?P<mark>[^\]]*)\]\s*(?P<rest>.*)", re.DOTALL)
_BOX = re.compile(r"\[([^\]]*)\]")
_CHECK_MARKS = frozenset("xX✓✔")
_TOKEN_CHARACTER = re.compile(r"\w")
_ADDENDUM_KEYWORD = re.compile(r"\baddend(?:um|a)\b", re.IGNORECASE)
_REFERENCE_TOKEN = re.compile(r"\d+|[a-z]+|[,&]")
_NUMBER_PREFIXES = ("no", "nos", "number", "numbers")
_RANGE_WORDS = ("through", "thru", "to")
_LIST_SEPARATORS = (",", "&", "and")


def _calendar_date(year: str, month: int, day: str) -> date:
    try:
        return date(int(year), month, int(day))
    except ValueError as error:
        raise ParseError(f"invalid date {year}-{month}-{day}") from error


def _take_dates(text: str) -> tuple[set[date], str]:
    """Dates carry digits that would otherwise read as addendum numbers, so they are removed before counting."""
    found: set[date] = set()

    def take_iso(match: re.Match[str]) -> str:
        found.add(_calendar_date(match[1], int(match[2]), match[3]))
        return " "

    def take_long(match: re.Match[str]) -> str:
        month = _MONTHS.get(match[1].casefold())
        if month is None:
            return match.group()
        found.add(_calendar_date(match[3], month, match[2]))
        return " "

    remainder = _LONG_DATE.sub(take_long, _ISO_DATE.sub(take_iso, text))
    return found, remainder


def _reference_value(token: str) -> int | None:
    value = int(token) if token.isdigit() else _SMALL_NUMBERS.get(token, _TENS.get(token))
    return value if value else None


def _addendum_numbers(text: str) -> set[int]:
    tokens = _REFERENCE_TOKEN.findall(text.casefold())
    while tokens and tokens[0] in _NUMBER_PREFIXES:
        tokens.pop(0)
    numbers: set[int] = set()
    last_value: int | None = None
    range_start: int | None = None
    for token in tokens:
        value = _reference_value(token)
        if value is not None:
            if range_start is not None:
                if value < range_start:
                    raise ParseError(f"descending addendum range {range_start} through {value}")
                numbers.update(range(range_start, value + 1))
                range_start = None
            else:
                numbers.add(value)
            last_value = value
        elif token in _RANGE_WORDS and last_value is not None:
            range_start = last_value
        elif token not in _LIST_SEPARATORS:
            break
    if range_start is not None:
        raise ParseError("addendum range has no end")
    return numbers


def _is_checked(mark: str, text: str) -> bool:
    """The brackets hold one mark (checked) or only whitespace (unchecked)."""
    content = mark.strip()
    if not content:
        return False
    if content not in _CHECK_MARKS:
        raise ParseError(f"a checkbox holds one mark or only whitespace: {text!r}")
    return True


def token_bounded_prefixes(value: str, text: str) -> list[str]:
    """The text printed before each place the value appears in the text without splitting a token, both
    whitespace-normalized.

    A token is a run of letters, digits and underscores, and a number keeps a "," or "." between digits, so "Addendum
    No. 1" is not inside "Addendum No. 12", "1" is not inside "$1,234.00" and "____" is not inside "________".
    """
    value = " ".join(value.split())
    if not value:
        return []
    no_token_before = (r"(?<!\w)" if _TOKEN_CHARACTER.fullmatch(value[0]) else "") + (
        r"(?<!\d[,.])" if value[0].isdigit() else ""
    )
    no_token_after = (r"(?!\w)" if _TOKEN_CHARACTER.fullmatch(value[-1]) else "") + (
        r"(?![,.]\d)" if value[-1].isdigit() else ""
    )
    printed = " ".join(text.split())
    pattern = re.compile(no_token_before + re.escape(value) + no_token_after)
    return [printed[: match.start()] for match in pattern.finditer(printed)]


def _printed_before(value: str, cited_lines: list[str]) -> str:
    """What the packet prints before the value, on the one cited line that holds it once."""
    prefixes = [prefix for line in cited_lines for prefix in token_bounded_prefixes(value, line)]
    if len(prefixes) != 1:
        where = "no cited line holds" if not prefixes else "more than one place on the cited lines holds"
        raise ParseError(f"{where} {value!r}")
    return prefixes[0]


def parse_addenda_ref(text: str, addenda: list[Addendum], cited_lines: list[str]) -> set[int]:
    """Addendum numbers acknowledged by one reference; an unchecked box acknowledges none.

    The box that governs is read from the packet, never from the model's quote: the value's own leading box, or else
    the nearest box printed before the value on its cited line.
    """
    remainder = " ".join(text.split())
    printed_before = _printed_before(remainder, cited_lines)
    mark: str | None
    if checkbox := _CHECKBOX.fullmatch(remainder):
        mark, remainder = checkbox["mark"], checkbox["rest"]
    else:
        boxes = _BOX.findall(printed_before)
        mark = boxes[-1] if boxes else None
    if mark is not None and not _is_checked(mark, text):
        return set()
    keyword = _ADDENDUM_KEYWORD.search(remainder)
    if keyword is None:
        raise ParseError(f"not an addendum reference: {text!r}")
    dates, without_dates = _take_dates(remainder[keyword.end() :])
    if numbers := _addendum_numbers(without_dates):
        return numbers
    if not dates:
        raise ParseError(f"no addendum number or date in {text!r}")
    resolved = {addendum.number for addendum in addenda if addendum.issued in dates}
    if not resolved:
        raise ParseError(f"no addendum was issued on the date in {text!r}")
    return resolved


def parse_license_number(text: str) -> str:
    number = text.strip()
    if not number.isascii() or not number.isdigit():
        raise ParseError(f"license numbers are digits only: {text!r}")
    return number


def is_signed_line(text: str) -> bool:
    """One label, a colon, then an underscore run (blank) or a signature (signed: it contains a letter)."""
    label, colon, signature = text.partition(":")
    if not colon or not any(character.isalpha() for character in label):
        raise ParseError(f"no signature label in {text!r}")
    if ":" in signature:
        raise ParseError(f"more than one label in {text!r}")
    blank = signature.strip()
    after_underscores = blank.lstrip("_")
    if after_underscores and after_underscores != blank:
        raise ParseError(f"text after a blank underscore run in {text!r}")
    if any(character.isalpha() for character in signature):
        return True
    if not blank or after_underscores:
        raise ParseError(f"neither a signature nor a blank underscore run in {text!r}")
    return False


_NAME_PUNCTUATION = str.maketrans("", "", ".,'’\"")
_UNNAMED = frozenset({"tbd", "to be determined", ""})


def normalize_name(text: str) -> str:
    return " ".join(text.casefold().replace("&", "and").translate(_NAME_PUNCTUATION).split())


def levenshtein(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for row, left_character in enumerate(left, 1):
        current = [row]
        for column, right_character in enumerate(right, 1):
            substitution = previous[column - 1] + (left_character != right_character)
            current.append(min(previous[column] + 1, current[column - 1] + 1, substitution))
        previous = current
    return previous[-1]


def is_unnamed_subcontractor(text: str) -> bool:
    return normalize_name(text) in _UNNAMED


def format_cents(cents: int | Decimal) -> str:
    whole_cents = int(Decimal(cents).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    dollars, remainder = divmod(whole_cents, 100)
    return f"${dollars:,}.{remainder:02d}"


def format_percent(value: Decimal) -> str:
    return f"{value.normalize():f}"
