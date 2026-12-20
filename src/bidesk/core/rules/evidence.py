"""Reads a transcribed field the way every rule must: FOUND and parseable, NOT_FOUND, or unverified.

TextField status is trusted as the citation verifier left it, so the verifier-off ablation changes outcomes. A FOUND
value that fails to parse is unverified for the rule that reads it.
"""

from collections.abc import Callable
from dataclasses import dataclass

from bidesk.contracts.extraction import Citation, TextField
from bidesk.core.parsers import ParseError


@dataclass(frozen=True)
class Found[T]:
    value: T


@dataclass(frozen=True)
class Missing:
    pass


@dataclass(frozen=True)
class Unverified:
    problem: str


type Reading[T] = Found[T] | Missing | Unverified


def read_field[T](field: TextField, parse: Callable[[str], T]) -> Reading[T]:
    if field.status == "NOT_FOUND":
        return Missing()
    if field.status == "UNVERIFIED":
        return Unverified("its citation did not verify against the packet")
    if field.value_as_written is None:
        return Unverified("no value was transcribed")
    try:
        return Found(parse(field.value_as_written))
    except ParseError:
        return Unverified(f"the value as written, “{field.value_as_written}”, does not parse")


def read_single_line_field[T](field: TextField, parse: Callable[[str], T]) -> Reading[T]:
    """For a field printed on one line: a FOUND value whose citation spans more lines is unverified."""
    reading = read_field(field, parse)
    citation = field.citation
    if isinstance(reading, Found) and citation is not None and citation.line_end > citation.line_start:
        return Unverified(
            f"it cites lines {citation.line_start} to {citation.line_end} of page {citation.page}, "
            "but it is one printed line"
        )
    return reading


def as_written(text: str) -> str:
    return text


def citations(*fields: TextField) -> list[Citation]:
    return [field.citation for field in fields if field.citation is not None]
