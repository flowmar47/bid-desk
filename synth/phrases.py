"""Loads the fixed, labeled phrase bank. Every narrative sentence in the corpus comes from here."""

from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from bidesk.contracts.extraction import QualificationCategory

PassageKind = Literal["cover_opening", "cover_body", "cover_closing", "qualification", "hard_negative"]


class Passage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    kind: PassageKind
    text: str
    category: QualificationCategory | None = None


class PhraseBank(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    passages: list[Passage]


@cache
def phrase_bank() -> dict[str, Passage]:
    bank = PhraseBank.model_validate(yaml.safe_load((Path(__file__).parent / "phrase_bank.yaml").read_text()))
    by_id = {passage.id: passage for passage in bank.passages}
    assert len(by_id) == len(bank.passages), "duplicate passage id"
    for passage in bank.passages:
        assert (passage.kind == "qualification") == (passage.category is not None), passage.id
    return by_id


def passages_of(kind: PassageKind) -> list[Passage]:
    return [passage for passage in phrase_bank().values() if passage.kind == kind]
