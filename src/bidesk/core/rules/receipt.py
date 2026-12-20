"""R01: the portal receipt log, never packet text, decides late and superseded submissions."""

from typing import Literal

from bidesk.contracts.packet import ReceiptEntry, Solicitation
from bidesk.contracts.results import RuleResult
from bidesk.contracts.rules import Rulebook
from bidesk.core.rules.results import ResultFactory

ReceiptStatus = Literal["OPERATIVE", "LATE", "SUPERSEDED"]


def classify_receipts(solicitation: Solicitation, entries: list[ReceiptEntry]) -> dict[str, ReceiptStatus]:
    """Per bidder, the latest entry at or before the opening is operative; earlier ones are superseded."""
    statuses: dict[str, ReceiptStatus] = {}
    on_time_by_bidder: dict[str, list[ReceiptEntry]] = {}
    for entry in entries:
        if entry.solicitation_id != solicitation.solicitation_id:
            continue
        if entry.received_at > solicitation.bid_opening:
            statuses[entry.packet_id] = "LATE"
        else:
            on_time_by_bidder.setdefault(entry.bidder_id, []).append(entry)
    for bidder_entries in on_time_by_bidder.values():
        *earlier, operative = sorted(bidder_entries, key=lambda entry: (entry.received_at, entry.submission_id))
        statuses.update({entry.packet_id: "SUPERSEDED" for entry in earlier})
        statuses[operative.packet_id] = "OPERATIVE"
    return statuses


def receipt_result(status: ReceiptStatus, rulebook: Rulebook) -> RuleResult:
    if status == "SUPERSEDED":
        raise ValueError("superseded submissions receive no rule results")
    return ResultFactory(rulebook).result("ON_TIME" if status == "OPERATIVE" else "LATE_RECEIPT")
