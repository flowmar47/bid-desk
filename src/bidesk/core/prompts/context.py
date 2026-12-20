"""Trusted solicitation context shared by every prompt version."""

from bidesk.contracts.packet import Solicitation


def solicitation_context(solicitation: Solicitation) -> str:
    addenda = "; ".join(
        f"Addendum {addendum.number} (issued {addendum.issued.isoformat()})" for addendum in solicitation.addenda
    )
    items = ", ".join(
        f"{item.item_no} (added by Addendum {item.added_by_addendum})" if item.added_by_addendum else item.item_no
        for item in solicitation.schedule
    )
    return "\n".join(
        [
            f"Solicitation: {solicitation.solicitation_id} - {solicitation.title}",
            f"Addenda issued: {addenda or 'none'}",
            f"Bid schedule item numbers: {items}",
        ]
    )
