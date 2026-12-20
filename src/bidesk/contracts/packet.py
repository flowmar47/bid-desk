"""Solicitations, bid packets and the portal receipt log, as stored under data/."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, Field

from bidesk.contracts.base import Contract, canonical_json, sha256_hex

PageStatus = Literal["OK", "UNREADABLE"]


class Line(Contract):
    page: int
    line: int
    text: str


class Page(Contract):
    page: int
    status: PageStatus
    lines: list[Line]


class Packet(Contract):
    packet_id: str
    solicitation_id: str
    bidder_id: str
    bidder_name: str
    sha256: str
    pages: list[Page]


def packet_digest(pages: list[Page]) -> str:
    return sha256_hex(canonical_json([page.model_dump(mode="json") for page in pages]))


class ScheduleItem(Contract):
    item_no: str
    description: str
    unit: str
    quantity: Decimal
    added_by_addendum: int | None = None


class Addendum(Contract):
    number: int
    issued: date
    price_affecting: bool
    summary: str
    adds_items: list[str] = Field(default_factory=list)


class Solicitation(Contract):
    solicitation_id: str
    title: str
    bid_opening: AwareDatetime
    addenda: list[Addendum]
    schedule: list[ScheduleItem]
    sbe_goal_pct: Decimal
    license_class: str
    validity_days_required: int


class ReceiptEntry(Contract):
    """The portal's receipt log is the only source for late and superseded submissions."""

    submission_id: str
    solicitation_id: str
    bidder_id: str
    packet_id: str
    received_at: AwareDatetime
