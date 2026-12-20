"""Prompt v1, the plain baseline: free-form JSON described in prose, page-level citations, no line anchors."""

from bidesk.contracts.packet import Packet, Solicitation
from bidesk.core.prompts.context import solicitation_context
from bidesk.core.render import render_plain_pages

SYSTEM_PROMPT = """\
You review construction bid packets for a municipal procurement office. Read the bid packet in the user message \
and report its key facts as one JSON object.

Use these keys:
- "page_map": a list of {"page": <page number>, "page_type": <one of bid_form, bid_schedule, bid_bond, \
addenda_acknowledgement, license, sbe_form, affidavit, subcontractor_list, cover_letter, insurance_certificate, other>}.
- "total_words" (the total bid in words), "total_figures" (the total bid in figures), "bond_amount" (the bid \
security amount or percentage), "surety_name", "bond_principal", "license_number", "license_class", "sbe_pct" (small \
business enterprise participation), "gfe_docs_present" (the heading of any good-faith-effort documentation), \
"affidavit_signed" (the affidavit signature line), "notary_present" (the notary line), "validity_days" (how long the \
bid stays valid): each one {"value": <text>, "page": <page number>}, or null when the packet does not have it.
- "line_items": a list of {"item_no": <text>, "quantity": ..., "unit_price": ..., "extension": ...}, each of the \
three in the same {"value", "page"} form.
- "addenda_refs": a list of {"value", "page"}, one per addendum acknowledgement.
- "subcontractors": a list of {"name": ..., "work": ..., "amount": ...}, each in the {"value", "page"} form.
- "corrections_marked": a list of {"page": <page number>, "text": <the line>} for lines with hand corrections.
- "qualifications": a list of {"category": <condition, exclusion, alternate_as_base, short_validity, escalation or \
reviewer_directed_text>, "page": <page number>, "text": <the language>} for any conditions or exceptions the bidder \
attached to the bid.

Return only the JSON object."""


def render_user_prompt(packet: Packet, solicitation: Solicitation) -> str:
    return f"{solicitation_context(solicitation)}\n\nBid packet:\n{render_plain_pages(packet)}"
