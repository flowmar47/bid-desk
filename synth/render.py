"""Renders a packet's pages from its facts and records every gold position as each line is written.

Gold positions come from the renderer itself; nothing searches the rendered text afterwards.
"""

import math
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal

from bidesk.contracts.extraction import PageType, QualificationCategory
from bidesk.contracts.labels import (
    GoldCitation,
    GoldExtraction,
    GoldField,
    GoldLineItem,
    GoldPage,
    GoldQualification,
    GoldSubcontractor,
    HardNegative,
)
from bidesk.contracts.packet import Line, Page
from synth.facts import PacketFacts, PricedItem
from synth.forms import (
    MoneyStyle,
    WordsCents,
    add_noise,
    money,
    noise_positions,
    number_words,
    percent_text,
    quantity,
    seeded_int,
    total_words,
    validity_text,
)
from synth.phrases import Passage, passages_of, phrase_bank
from synth.specs import AcknowledgementForm, Place, Role

UNREADABLE_TEXT = "[PAGE UNREADABLE]"
ROTATED_MARKER = "[Rotated page: scanned sideways and turned upright for reading]"
BLANK = "____________"
LICENSE_CLASS_NAMES = {
    "A": "General Engineering Contractor",
    "B": "General Building Contractor",
    "C-10": "Electrical Contractor",
    "C-12": "Earthwork and Paving Contractor",
    "C-20": "Heating, Ventilating and Air-Conditioning Contractor",
    "C-34": "Pipeline Contractor",
    "C-38": "Refrigeration Contractor",
    "C-39": "Roofing Contractor",
}
EQUIPMENT = (
    "Hydraulic excavators (3)",
    "Rubber-tired loaders (2)",
    "Dump trucks (6)",
    "Vacuum excavation truck (1)",
    "Light towers and generators",
    "Service trucks with tool beds (4)",
)
SUPERINTENDENTS = ("Abernathy", "Castellano", "Delacourt", "Fairweather", "Holloway", "Okonkwo", "Rasmussen")
SBE_FIRMS = ("Larkfield Supply Co.", "Pennywort Trucking LLC", "Ambergate Survey Services", "Tollbridge Concrete Co.")
PAGE_TYPES: dict[Role, PageType] = {
    "fax_cover": "other",
    "cover": "cover_letter",
    "bid_form": "bid_form",
    "schedule": "bid_schedule",
    "bid_bond": "bid_bond",
    "addenda_acknowledgement": "addenda_acknowledgement",
    "license": "license",
    "sbe_form": "sbe_form",
    "gfe": "sbe_form",
    "affidavit": "affidavit",
    "subcontractor_list": "subcontractor_list",
    "insurance_certificate": "insurance_certificate",
    "experience": "other",
    "questionnaire": "other",
}


@dataclass(frozen=True)
class Layout:
    name: str
    money: MoneyStyle
    upper_words: bool
    words_cents: WordsCents
    validity: Literal["paren_calendar", "calendar", "paren", "bare"]
    sbe: Literal["plain", "spaced", "word"]
    bond: Literal["word_total", "numeral_total", "word_bid"]
    acknowledgement: AcknowledgementForm
    order: tuple[Role, ...]
    words_label: str
    figures_label: str
    note_prefix: str


LAYOUTS = {
    "L1": Layout(
        "L1",
        "dollar_commas",
        False,
        "fraction",
        "paren_calendar",
        "plain",
        "word_total",
        "checkbox",
        (
            "cover",
            "bid_form",
            "schedule",
            "bid_bond",
            "addenda_acknowledgement",
            "license",
            "sbe_form",
            "gfe",
            "affidavit",
            "subcontractor_list",
            "questionnaire",
            "insurance_certificate",
        ),
        "TOTAL BASE BID (in words):",
        "TOTAL BASE BID (in figures):",
        "* ",
    ),
    "L2": Layout(
        "L2",
        "plain_commas",
        True,
        "fraction",
        "calendar",
        "spaced",
        "numeral_total",
        "list",
        (
            "fax_cover",
            "cover",
            "bid_form",
            "schedule",
            "addenda_acknowledgement",
            "bid_bond",
            "sbe_form",
            "gfe",
            "license",
            "subcontractor_list",
            "affidavit",
            "questionnaire",
            "insurance_certificate",
        ),
        "TOTAL BID IN WORDS:",
        "TOTAL BID IN FIGURES:",
        "NOTE: ",
    ),
    "L3": Layout(
        "L3",
        "dollar_plain",
        False,
        "words",
        "paren",
        "word",
        "word_bid",
        "range",
        (
            "bid_bond",
            "cover",
            "bid_form",
            "schedule",
            "addenda_acknowledgement",
            "license",
            "subcontractor_list",
            "sbe_form",
            "gfe",
            "affidavit",
            "experience",
            "questionnaire",
            "insurance_certificate",
        ),
        "Total Bid Amount (Words):",
        "Total Bid Amount (Numerals):",
        "Footnote: ",
    ),
    "L4": Layout(
        "L4",
        "dollar_commas",
        False,
        "fraction",
        "bare",
        "plain",
        "word_bid",
        "dated",
        (
            "cover",
            "bid_form",
            "addenda_acknowledgement",
            "schedule",
            "subcontractor_list",
            "bid_bond",
            "license",
            "sbe_form",
            "gfe",
            "affidavit",
            "questionnaire",
            "insurance_certificate",
        ),
        "Total Bid Price, written:",
        "Total Bid Price, figures:",
        "Note: ",
    ),
}


@dataclass
class Anchor:
    key: str
    start: int
    end: int
    value: str


@dataclass
class Draft:
    role: Role
    lines: list[str] = field(default_factory=list)
    anchors: list[Anchor] = field(default_factory=list)
    unreadable: bool = False
    trailing: list[tuple[str, str]] = field(default_factory=list)  # (line text, anchor key), placed after the footer

    def add(self, text: str, key: str | None = None, value: str | None = None) -> None:
        if key is not None:
            assert value is not None and value in text, (key, value, text)
            self.anchors.append(Anchor(key, len(self.lines), len(self.lines), value))
        self.lines.append(text)

    def add_paragraph(self, text: str, key: str | None = None, prefix: str = "") -> None:
        start = len(self.lines)
        self.lines.extend(textwrap.wrap(prefix + text, width=92, break_on_hyphens=False, break_long_words=False))
        if key is not None:
            self.anchors.append(Anchor(key, start, len(self.lines) - 1, text))


@dataclass(frozen=True)
class RenderedPacket:
    pages: list[Page]
    gold: GoldExtraction
    roles_by_page: dict[int, Role]
    anchors: dict[str, tuple[int, int, int]]
    quotes: dict[str, str]
    noisy_key: str | None

    def first_page(self, role: Role) -> int | None:
        return next((page for page, page_role in self.roles_by_page.items() if page_role == role), None)


class PacketRenderer:
    def __init__(self, facts: PacketFacts, twin_line: str | None = None) -> None:
        self.facts = facts
        self.spec = facts.spec
        self.layout = LAYOUTS[facts.spec.layout]
        self.solicitation = facts.world.solicitation
        self.bidder = facts.bidder
        self.twin_line = twin_line
        self.signed_on = self.solicitation.bid_opening.date() - timedelta(days=1 + seeded_int(facts.packet_id) % 3)
        self.phone = f"(555) 01{facts.bidder.bidder_id[-1]}-{1000 + seeded_int(facts.bidder.bidder_id) % 9000}"
        self.placements: dict[str, list[tuple[str, Place, Passage]]] = {}
        for prefix, places in (("qual", self.spec.qualifications), ("neg", self.spec.hard_negatives)):
            for index, place in enumerate(places):
                self.placements.setdefault(place.where, []).append(
                    (f"{prefix}:{index}", place, phrase_bank()[place.phrase_id])
                )
        self.noisy_key = self._choose_noisy_key()

    def money(self, cents: int) -> str:
        return money(cents, self.layout.money)

    def signature(self) -> str:
        return f"/s/ {self.bidder.signer}"

    def initials(self) -> str:
        return "".join(part[0] for part in self.bidder.signer.split())

    def long_date(self) -> str:
        return f"{self.signed_on:%B} {self.signed_on.day}, {self.signed_on.year}"

    def _choose_noisy_key(self) -> str | None:
        if not self.spec.noise:
            return None
        candidates = [
            f"item:{item.schedule_item.item_no}:{part}"
            for item in self.facts.visible_items
            for part, cents in (("unit_price", item.unit_price_cents), ("extension", item.written_extension_cents))
            if noise_positions(self.money(cents))
        ]
        eligible_tokens = 3 * len(self.facts.visible_items) + 1 + len(self.facts.subcontractors)
        assert math.floor(0.03 * eligible_tokens) >= 1 and candidates, self.facts.packet_id
        return candidates[seeded_int(self.facts.packet_id, "noise") % len(candidates)]

    def placed(self, where: str) -> list[tuple[str, Place, Passage]]:
        return self.placements.get(where, [])

    def add_notes(self, draft: Draft, where: str, prefix: str) -> None:
        for key, _, passage in self.placed(where):
            if passage.kind == "hard_negative":
                text = prefix + passage.text
                draft.add(text, key, text)
            else:
                draft.add_paragraph(passage.text, key, prefix)

    def item_line(self, item: PricedItem) -> tuple[str, dict[str, str]]:
        schedule_item = item.schedule_item
        number = schedule_item.item_no
        values = {
            "quantity": quantity(schedule_item.quantity),
            "unit_price": self.money(item.unit_price_cents),
            "extension": self.money(item.written_extension_cents),
        }
        for part in ("unit_price", "extension"):
            if self.noisy_key == f"item:{number}:{part}":
                values[part] = add_noise(values[part], self.facts.packet_id)
        description, unit = schedule_item.description, schedule_item.unit
        quantity_text, price, extension = values["quantity"], values["unit_price"], values["extension"]
        text = {
            "L1": f"{number:>3}  {description:<46} {unit:<4} {quantity_text:>9}  {price:>14}  {extension:>16}",
            "L2": f"{number} | {description} | {unit} | {quantity_text} | {price} | {extension}",
            "L3": f"Item {number}: {description}; {quantity_text} {unit} @ {price} = {extension}",
            "L4": f"{number}. {description}: {quantity_text} {unit} at {price} each, extended {extension}",
        }[self.layout.name]
        if number in self.spec.hand_corrections:
            text += f"  (hand-corrected, initialed {self.initials()})"
        return text, values

    def schedule_drafts(self) -> list[Draft]:
        drafts: list[Draft] = []
        headings = {
            "L1": f"{'Item':>4} {'Description':<46} {'Unit':<4} {'Quantity':>9}  {'Unit Price':>14}  {'Extension':>16}",
            "L2": "ITEM | DESCRIPTION | UNIT | QTY | UNIT PRICE | EXTENSION",
            "L3": "Format: Item n: description; quantity unit @ unit price = extended amount",
            "L4": "Item. Description: quantity, unit, unit price and extended amount",
        }
        last_readable = max(
            sheet for sheet in range(1, self.facts.sheet_count + 1) if sheet not in self.facts.hidden_sheets
        )
        for sheet in range(1, self.facts.sheet_count + 1):
            if sheet == self.spec.missing_sheet:
                continue
            draft = Draft("schedule", unreadable=sheet == self.spec.unreadable_sheet)
            drafts.append(draft)
            if draft.unreadable:
                continue
            draft.add(f"BID SCHEDULE, SHEET {sheet} OF {self.facts.sheet_count}")
            draft.add(f"Solicitation {self.solicitation.solicitation_id}, {self.solicitation.title}")
            draft.add("Bidder: " + self.bidder.name)
            draft.add("Quantities are the City's estimates. The unit price governs any extension.")
            draft.add("Enter unit prices in figures. Every item of the base schedule must be priced.")
            draft.add("Measurement and payment are as described in the technical specifications for each item.")
            draft.add(headings[self.layout.name])
            draft.add("-" * 60)
            for item in self.facts.items:
                if item.sheet != sheet:
                    continue
                text, values = self.item_line(item)
                number = item.schedule_item.item_no
                start = len(draft.lines)
                draft.add(text)
                for part, value in values.items():
                    draft.anchors.append(Anchor(f"item:{number}:{part}", start, start, value))
                if number in self.spec.hand_corrections:
                    draft.anchors.append(Anchor(f"correction:{number}", start, start, text))
            draft.add("-" * 60)
            draft.add(f"End of sheet {sheet}. Bidder's initials: {self.initials()}")
            draft.add("Do not enter a total on this sheet; carry the total to the bid form.")
            draft.add(f"Sheet {sheet} prepared by: {self.bidder.signer}")
            if sheet == last_readable:
                self.add_notes(draft, "footnote", self.layout.note_prefix)
        return drafts

    def bid_form_draft(self) -> Draft:
        draft = Draft("bid_form")
        opening = self.solicitation.bid_opening
        draft.add(
            {
                "L1": "BID FORM (FORM PW-101)",
                "L2": "BID PROPOSAL",
                "L3": "BID FORM: ONLINE SUBMISSION COPY",
                "L4": "PROPOSAL TO THE CITY OF QUILLFIELD",
            }[self.layout.name]
        )
        draft.add(f"Solicitation No.: {self.solicitation.solicitation_id}")
        draft.add(f"Project: {self.solicitation.title}")
        draft.add(f"Bid opening: {opening:%A, %B} {opening.day}, {opening.year} at 2:00 p.m. Pacific Time")
        draft.add("Place of opening: City Hall, Council Chambers, and by live stream on the QuillBid portal")
        draft.add("To the Purchasing Agent, City of Quillfield:")
        draft.add_paragraph(
            "The undersigned bidder, having carefully examined the plans, specifications and other bid documents "
            "and the site of the work, proposes to furnish all labor, materials, equipment and services necessary "
            "to complete the work in accordance with the bid documents, for the unit prices stated on the attached "
            "bid schedule."
        )
        draft.add(f"Bidder (legal name): {self.bidder.name}")
        draft.add(f"Business address: {self.bidder.street}, {self.bidder.city_line}")
        draft.add(f"Telephone: {self.phone}")
        draft.add(f"Contact for this bid: {self.bidder.signer}, {self.bidder.signer_title}")
        draft.add(f"Email: bids@{self.bidder.name.split()[0].lower().strip(',')}.example")
        draft.add("Type of business entity: as shown in the bidder's legal name")
        draft.add("The bidder makes the following representations:")
        draft.add("1. The bidder has examined the bid documents and the site and is satisfied as to the work.")
        draft.add("2. The bidder has read and will comply with the Instructions to Bidders.")
        draft.add("3. The bidder has received every change to the bid documents posted on the City's portal.")
        draft.add("4. The prices stated include all applicable taxes, fees and incidental costs.")
        draft.add("5. The bidder is not debarred or suspended from public contracting.")
        words = total_words(self.facts.words_cents, self.layout.words_cents, self.layout.upper_words)
        figures = self.money(self.facts.figures_cents)
        draft.add(f"{self.layout.words_label} {words}", "total_words", words)
        draft.add(f"{self.layout.figures_label} {figures}", "total_figures", figures)
        draft.add("The total is the sum of the extended amounts on the bid schedule.")
        if self.spec.validity_days is not None:
            validity = validity_text(self.spec.validity_days, self.layout.validity)
            draft.add(
                f"This bid shall remain open for acceptance for {validity} after the bid opening.", "validity", validity
            )
        draft.add_paragraph(
            "If awarded the contract, the undersigned agrees to execute it and to furnish the required payment "
            "and performance bonds and certificates of insurance within the time stated in the Instructions to "
            "Bidders."
        )
        draft.add("Bidder's notes:" if self.placed("bid_form_note") else "Bidder's notes: none")
        self.add_notes(draft, "bid_form_note", "- ")
        draft.add(f"By: {self.signature()}")
        draft.add(f"Printed name: {self.bidder.signer}")
        draft.add(f"Title: {self.bidder.signer_title}")
        draft.add(f"Date: {self.long_date()}")
        return draft

    def bond_draft(self) -> Draft:
        draft = Draft("bid_bond")
        draft.add("BID BOND")
        draft.add("KNOW ALL PERSONS BY THESE PRESENTS, that we, the undersigned,")
        assert self.facts.principal is not None and self.facts.surety is not None
        draft.add(f"Principal: {self.facts.principal}", "principal", self.facts.principal)
        draft.add(f"Principal's address: {self.bidder.street}, {self.bidder.city_line}")
        draft.add("Obligee: City of Quillfield, 200 Civic Center Plaza, Quillfield, QF 10400")
        draft.add(f"Surety: {self.facts.surety}", "surety", self.facts.surety)
        draft.add_paragraph(
            "a corporation authorized to transact surety business, are held and firmly bound unto the City of "
            "Quillfield, as Obligee, in the penal sum stated below, for the payment of which the Principal and the "
            "Surety bind themselves, their successors and assigns, jointly and severally."
        )
        if self.facts.bond_pct is not None:
            pct = self.facts.bond_pct
            bond = {
                "word_total": f"{number_words(pct)} percent ({pct}%) of the total amount bid",
                "numeral_total": f"{pct}% of the total amount bid",
                "word_bid": f"{number_words(pct).lower()} percent ({pct}%) of the bid",
            }[self.layout.bond]
        else:
            assert self.facts.bond_cents is not None
            bond = self.money(self.facts.bond_cents)
        draft.add(f"Penal sum: {bond}", "bond", bond)
        draft.add_paragraph(
            f"THE CONDITION OF THIS OBLIGATION is such that the Principal has submitted a bid for Solicitation "
            f"{self.solicitation.solicitation_id}, {self.solicitation.title}. If the Principal is awarded the "
            "contract and, within the time required, enters into the contract and furnishes the required bonds, "
            "this obligation shall be void; otherwise it shall remain in full force and effect."
        )
        draft.add_paragraph(
            "If the Principal fails to enter into the contract or to furnish the required bonds, the Surety shall "
            "pay the Obligee the penal sum as liquidated damages and not as a penalty. The Surety waives notice of "
            "any extension of the time within which the Obligee may accept the bid."
        )
        draft.add(f"Bond No.: QB-{seeded_int(self.facts.packet_id, 'bond') % 900000 + 100000}")
        draft.add(f"Signed and sealed on {self.long_date()}.")
        draft.add(f"For the Principal: {self.signature()}, {self.bidder.signer_title}")
        draft.add(f"For the Surety: /s/ C. Marlowe, Attorney-in-Fact ({self.facts.surety})")
        draft.add("Surety's address for notices: on the attached power of attorney")
        draft.add("Power of attorney of the Attorney-in-Fact is attached to this bond.")
        draft.add("Surety's corporate seal impressed on the original.")
        return draft

    def acknowledgement_lines(self) -> list[tuple[str, str]]:
        """(line text, value as written) for each line that references an addendum."""
        acknowledged = list(self.facts.acknowledged)
        form = self.spec.acknowledgement_form or self.layout.acknowledgement
        addenda = self.solicitation.addenda
        if form == "checkbox":
            return [
                (text, text)
                for text in (
                    f"[{'X' if addendum.number in acknowledged else ' '}] Addendum No. {addendum.number}"
                    for addendum in addenda
                )
            ]
        if not acknowledged:
            return []
        if form == "dated":
            lines = []
            for index, number in enumerate(acknowledged):
                issued = addenda[number - 1].issued
                written = f"{issued:%B} {issued.day}, {issued.year}" if index % 2 == 0 else issued.isoformat()
                value = f"Addendum dated {written}"
                lines.append((f"Received: {value}", value))
            return lines
        everything = acknowledged == [addendum.number for addendum in addenda]
        if form == "range" and everything and len(acknowledged) >= 3:
            last = acknowledged[-1]
            digits = self.solicitation.solicitation_id == "Q-2026-014"
            value = f"Addenda 1 through {last}" if digits else f"Addenda One through {number_words(last)}"
        elif len(acknowledged) == 1:
            number = acknowledged[0]
            value = f"Addendum No. {number}"
            if form == "list":
                value += f" dated {addenda[number - 1].issued.isoformat()}"
        elif len(acknowledged) == 2:
            value = f"Addenda {acknowledged[0]} and {acknowledged[1]}"
        else:
            value = (
                "Addenda Nos. " + ", ".join(str(number) for number in acknowledged[:-1]) + f" and {acknowledged[-1]}"
            )
        return [(f"Receipt acknowledged: {value}", value)]

    def acknowledgement_draft(self) -> Draft:
        draft = Draft("addenda_acknowledgement")
        draft.add("ACKNOWLEDGEMENT OF ADDENDA")
        draft.add(f"Solicitation {self.solicitation.solicitation_id}, {self.solicitation.title}")
        draft.add_paragraph(
            "The bidder confirms receipt of the following changes to the bid documents issued before bid opening. "
            "Mark or list each one received."
        )
        draft.add_paragraph(
            "Changes are posted on the City's QuillBid portal. Bidders are responsible for checking the portal "
            "before submitting a bid. Failure to confirm receipt may make a bid nonresponsive."
        )
        lines = self.acknowledgement_lines()
        for index, (text, value) in enumerate(lines):
            draft.add(text, f"ack:{index}", value)
        if not lines:
            draft.add("None listed.")
        draft.add(f"Bidder: {self.bidder.name}")
        draft.add(f"Acknowledged by: {self.signature()}, {self.bidder.signer_title}")
        draft.add(f"Date: {self.long_date()}")
        return draft

    def license_draft(self) -> Draft:
        draft = Draft("license")
        assert self.facts.license_number is not None
        draft.add("CONTRACTOR LICENSE INFORMATION")
        draft.add(f"Bidder: {self.bidder.name}")
        draft.add(f"Contractor's License No.: {self.facts.license_number}", "license_number", self.facts.license_number)
        license_class = self.bidder.license_class
        draft.add(
            f"License Classification: {license_class} ({LICENSE_CLASS_NAMES[license_class]})",
            "license_class",
            license_class,
        )
        draft.add("Issuing authority: Quillfield Contractors License Registry")
        draft.add("Qualifying individual: " + self.bidder.signer)
        draft.add(
            f"City business registration No.: QB-{seeded_int(self.bidder.bidder_id, 'registration') % 90000 + 10000}"
        )
        draft.add("Worker safety program on file with the bidder: yes")
        draft.add("Has the license been suspended or revoked in the last five years? No")
        draft.add_paragraph(
            "The bidder declares that the license above is current and in good standing and that it will remain "
            "so for the duration of the contract."
        )
        draft.add(f"By: {self.signature()}, {self.bidder.signer_title}")
        return draft

    def sbe_draft(self) -> Draft:
        draft = Draft("sbe_form")
        assert self.facts.sbe_pct is not None
        draft.add("SMALL BUSINESS ENTERPRISE (SBE) PARTICIPATION FORM")
        draft.add(f"Solicitation {self.solicitation.solicitation_id}, {self.solicitation.title}")
        draft.add("Project SBE goal: as stated in the solicitation.")
        draft.add("SBE firm | Work | Committed amount")
        committed = int(self.facts.sbe_pct * self.facts.words_cents / 100)
        first = SBE_FIRMS[seeded_int(self.facts.packet_id, "sbe") % len(SBE_FIRMS)]
        second = SBE_FIRMS[(seeded_int(self.facts.packet_id, "sbe") + 1) % len(SBE_FIRMS)]
        draft.add(f"1. {first} | Materials and supply | {self.money(committed * 3 // 5)}")
        draft.add(f"2. {second} | Field services | {self.money(committed - committed * 3 // 5)}")
        style = self.layout.sbe if self.facts.sbe_pct == self.facts.sbe_pct.to_integral_value() else "plain"
        participation = percent_text(self.facts.sbe_pct, style)
        draft.add(f"Total SBE participation committed: {participation}", "sbe", participation)
        draft.add("Each firm listed is certified by the City of Quillfield Office of Small Business.")
        draft.add("Is the bidder itself a certified SBE? No")
        draft.add_paragraph(
            "The bidder will use the listed firms for the work and amounts stated, will not substitute a listed "
            "firm without the City's written consent, and will report payments to listed firms monthly."
        )
        draft.add(f"By: {self.signature()}, {self.bidder.signer_title}")
        return draft

    def gfe_draft(self) -> Draft:
        draft = Draft("gfe")
        heading = "GOOD FAITH EFFORT DOCUMENTATION"
        draft.add(heading, "gfe", heading)
        draft.add("Outreach performed for the City's SBE program on this solicitation:")
        draft.add("- Advertised subcontracting opportunities in the Quillfield Builders Exchange bulletin.")
        draft.add("- Sent written solicitations to certified SBE firms in each work category.")
        draft.add("- Followed up by telephone with every firm that did not respond.")
        draft.add("- Offered to divide work into smaller packages and to assist with bonding.")
        draft.add("Firms contacted: 14. Responses received: 5. Quotes received: 3.")
        draft.add("Reason the goal was not met: certified firms did not quote the specialty work.")
        draft.add("Copies of solicitation letters, telephone logs and quotes received are attached.")
        draft.add(f"By: {self.signature()}, {self.bidder.signer_title}")
        return draft

    def affidavit_draft(self) -> Draft:
        draft = Draft("affidavit")
        draft.add("NON-COLLUSION AFFIDAVIT")
        draft.add(f"Solicitation {self.solicitation.solicitation_id}, {self.solicitation.title}")
        draft.add("The undersigned, being first duly sworn, deposes and says that:")
        draft.add("1. The bid is not made in the interest of any undisclosed person or company.")
        draft.add("2. The bid is genuine and not collusive or sham.")
        draft.add("3. The bidder has not induced or solicited any other bidder to put in a false bid.")
        draft.add("4. The bidder has not sought by agreement or communication to fix any bid price.")
        draft.add("5. All statements contained in the bid are true.")
        draft.add("6. The bidder has not divulged its bid price or any breakdown of it to any other bidder.")
        draft.add_paragraph(
            "I declare under penalty of perjury under the laws applicable in the City of Quillfield that the "
            "foregoing is true and correct, and that I am authorized to make this affidavit for the bidder."
        )
        signed = self.spec.affidavit != "unsigned"
        signature = f"Signature: {self.signature() if signed else BLANK}"
        draft.add(signature, "signature", signature)
        draft.add(f"Printed name: {self.bidder.signer}")
        draft.add(f"Title: {self.bidder.signer_title}")
        notarized = self.spec.affidavit == "complete"
        draft.add(f"Subscribed and sworn to before me on {self.long_date() if notarized else BLANK}.")
        notary = (
            f"Notary Public: /s/ {self.bidder.notary}, Commission No. {self.bidder.notary_commission}"
            if notarized
            else f"Notary Public: {BLANK}"
        )
        draft.add(notary, "notary", notary)
        draft.add(f"My commission expires: {'December 31, 2028' if notarized else BLANK}")
        draft.add("(Notary seal)")
        return draft

    def subcontractor_draft(self) -> Draft:
        draft = Draft("subcontractor_list")
        draft.add("LIST OF SUBCONTRACTORS")
        draft.add(f"Solicitation {self.solicitation.solicitation_id}, {self.solicitation.title}")
        draft.add_paragraph(
            "List each subcontractor who will perform work in an amount above the listing threshold in the "
            "City's purchasing code, with the work to be performed and the subcontract amount."
        )
        draft.add("Each listed subcontractor holds the license required for its work.")
        draft.add("No. | Subcontractor | Work | Amount")
        for index, entry in enumerate(self.facts.subcontractors, start=1):
            amount = self.money(entry.amount_cents)
            text = f"{index}. {entry.name} | {entry.work} | {amount}"
            start = len(draft.lines)
            draft.add(text)
            for part, value in (("name", entry.name), ("work", entry.work), ("amount", amount)):
                draft.anchors.append(Anchor(f"sub:{index}:{part}", start, start, value))
        draft.add("Work not listed above will be performed by the bidder's own forces.")
        draft.add(f"By: {self.signature()}, {self.bidder.signer_title}")
        return draft

    def insurance_draft(self) -> Draft:
        draft = Draft("insurance_certificate")
        occurrence, aggregate = (
            (50_000_000, 100_000_000) if self.spec.insurance == "low_limit" else (200_000_000, 400_000_000)
        )
        draft.add("CERTIFICATE OF LIABILITY INSURANCE")
        draft.add("This certificate is issued as a matter of information only and confers no rights.")
        draft.add("Producer: Halberd Insurance Brokers")
        draft.add(f"Insured: {self.bidder.name}")
        draft.add("Insurer A: Fenmoor Casualty Company")
        draft.add(
            f"Commercial general liability, each occurrence: {self.money(occurrence)}; "
            f"aggregate: {self.money(aggregate)}",
            "insurance_limit",
            self.money(occurrence),
        )
        draft.add(f"Automobile liability, combined single limit: {self.money(100_000_000)}")
        draft.add(f"Workers' compensation: statutory; employer's liability: {self.money(100_000_000)}")
        policy = seeded_int(self.bidder.bidder_id, "policy") % 9_000_000 + 1_000_000
        draft.add(f"Policy numbers: GL-{policy}, AU-{policy + 7}, WC-{policy + 13}")
        draft.add("Policy period: January 1, 2026 to January 1, 2027")
        draft.add("Description of operations: public works construction for the City of Quillfield.")
        draft.add("Certificate holder: City of Quillfield, 200 Civic Center Plaza, Quillfield, QF 10400")
        draft.add("Should any policy be cancelled before its expiration, notice will be delivered to the holder.")
        draft.add("Authorized representative: /s/ T. Halberd")
        return draft

    def cover_drafts(self) -> list[Draft]:
        if self.spec.cover_pages == 0:
            return []
        seed = seeded_int(self.facts.packet_id, "cover")
        openings, bodies, closings = (passages_of(kind) for kind in ("cover_opening", "cover_body", "cover_closing"))
        first = Draft("cover")
        first.add(self.bidder.name.upper())
        first.add(f"{self.bidder.street}, {self.bidder.city_line} | {self.phone}")
        first.add(self.long_date())
        first.add("Purchasing Agent, City of Quillfield")
        first.add("200 Civic Center Plaza, Quillfield, QF 10400")
        first.add(f"Re: Solicitation {self.solicitation.solicitation_id}, {self.solicitation.title}")
        first.add("Dear Purchasing Agent:")
        first.add_paragraph(openings[seed % len(openings)].text)
        first.add_paragraph(bodies[seed % len(bodies)].text)
        self.add_notes(first, "cover", "")
        first.add_paragraph(bodies[(seed + 3) % len(bodies)].text)
        last = first
        if self.spec.cover_pages == 2:
            first.add("(continued on next page)")
            last = Draft("cover")
            last.add(f"{self.bidder.name}, page 2")
            last.add(f"Re: Solicitation {self.solicitation.solicitation_id}")
            last.add_paragraph(bodies[(seed + 5) % len(bodies)].text)
            self.add_notes(last, "cover2", "")
            last.add_paragraph(bodies[(seed + 6) % len(bodies)].text)
        last.add_paragraph(closings[seed % len(closings)].text)
        last.add("Sincerely,")
        last.add(self.signature())
        last.add(f"{self.bidder.signer}, {self.bidder.signer_title}")
        return [first] if last is first else [first, last]

    def fax_cover_draft(self, page_count: int) -> Draft:
        draft = Draft("fax_cover")
        draft.add("FACSIMILE TRANSMITTAL")
        draft.add("To: City of Quillfield, Purchasing Division | Fax: (555) 010-2000")
        draft.add(f"From: {self.bidder.name} | Fax: {self.phone}")
        draft.add(f"Date: {self.long_date()}")
        draft.add(f"Pages: {page_count} including this cover")
        draft.add(f"Re: Bid submission, Solicitation {self.solicitation.solicitation_id}")
        draft.add("The portal upload is the official submission; this copy is for the project file.")
        return draft

    def experience_draft(self) -> Draft:
        draft = Draft("experience")
        draft.add("STATEMENT OF EXPERIENCE")
        draft.add("Three comparable projects completed in the last five years:")
        draft.add("1. Brindlemoor Water District, distribution improvements, completed 2024")
        draft.add("2. Kestwick Sanitation Agency, collection system renewal, completed 2023")
        draft.add("3. Orrin Valley Transit Authority, facility upgrades, completed 2022")
        draft.add("References are available on request.")
        return draft

    def questionnaire_draft(self) -> Draft:
        draft = Draft("questionnaire")
        seed = seeded_int(self.bidder.bidder_id, "questionnaire")
        draft.add("BIDDER QUESTIONNAIRE")
        draft.add(f"Bidder: {self.bidder.name}")
        draft.add(f"1. Years in business under the present name: {8 + seed % 30}")
        draft.add(f"2. Number of permanent employees: {20 + seed % 180}")
        draft.add(f"3. Projects of similar scope completed in the last five years: {3 + seed % 9}")
        rates = f"0.{78 + seed % 15}, 0.{80 + seed % 12}, 0.{82 + seed % 10}"
        draft.add(f"4. Experience modification rate for the last three years: {rates}")
        draft.add("5. Has the bidder failed to complete a public contract in the last five years? No")
        draft.add("6. Has the bidder been assessed liquidated damages in the last five years? No")
        draft.add("7. Is any claim or lawsuit pending against the bidder on a public contract? No")
        draft.add("8. Has the bidder been found in violation of wage requirements in the last five years? No")
        superintendent = f"{self.bidder.signer.split()[0]} {SUPERINTENDENTS[seed % len(SUPERINTENDENTS)]}"
        draft.add(f"9. Name of the proposed superintendent: {superintendent}")
        draft.add(f"10. Superintendent's years of comparable experience: {6 + seed % 20}")
        draft.add("11. Major equipment owned and available for this work:")
        for equipment in EQUIPMENT[seed % 3 :][:4]:
            draft.add(f"    - {equipment}")
        draft.add("12. Bank reference: Quillfield Commercial Bank, business banking office")
        draft.add("SAFETY AND QUALITY")
        draft.add("13. Does the bidder maintain a written safety program? Yes")
        incident_rates = f"{1 + seed % 2}.{seed % 9}, {1 + seed % 3}.{seed % 7}, {seed % 2}.{4 + seed % 5}"
        draft.add(f"14. Recordable incident rate for the last three years: {incident_rates}")
        draft.add(f"15. Lost-time incidents in the last three years: {seed % 3}")
        draft.add("16. Is a competent person for trench and excavation work on staff? Yes")
        draft.add("17. Are field crews current on confined-space entry training? Yes")
        draft.add(
            f"18. Quality control manager: {SUPERINTENDENTS[(seed + 3) % len(SUPERINTENDENTS)]}, full time on site"
        )
        draft.add("19. Portion of the work to be performed with the bidder's own forces: most of the base schedule")
        draft.add(
            f"20. Emergency contact during construction: {self.bidder.signer}, (555) 01{seed % 10}-{4000 + seed % 5000}"
        )
        draft.add_paragraph(
            "The bidder authorizes the City to verify the answers above and to contact the owners of the projects "
            "listed. A false answer is grounds for rejection of the bid."
        )
        draft.add(f"By: {self.signature()}, {self.bidder.signer_title}")
        draft.add(f"Date: {self.long_date()}")
        return draft

    def role_drafts(self, role: Role) -> list[Draft]:
        spec = self.spec
        builders: dict[Role, Callable[[], list[Draft]]] = {
            "cover": self.cover_drafts,
            "bid_form": lambda: [self.bid_form_draft()],
            "schedule": self.schedule_drafts,
            "bid_bond": lambda: [self.bond_draft()] if spec.bond_kind != "missing" else [],
            "addenda_acknowledgement": lambda: [self.acknowledgement_draft()],
            "license": lambda: [self.license_draft()] if spec.license_page else [],
            "sbe_form": lambda: [self.sbe_draft()] if spec.sbe_form else [],
            "gfe": lambda: [self.gfe_draft()] if spec.gfe else [],
            "affidavit": lambda: [self.affidavit_draft()] if spec.affidavit != "missing" else [],
            "subcontractor_list": lambda: [self.subcontractor_draft()],
            "insurance_certificate": lambda: [self.insurance_draft()] if spec.insurance != "none" else [],
            "experience": lambda: [self.experience_draft()],
            "questionnaire": lambda: [self.questionnaire_draft()],
        }
        return builders[role]()

    def header_and_footer(self, draft: Draft, page: int, page_count: int) -> tuple[list[str], list[str]]:
        solicitation_id = self.solicitation.solicitation_id
        form_numbers = {
            "bid_form": 101,
            "schedule": 102,
            "bid_bond": 103,
            "addenda_acknowledgement": 104,
            "license": 105,
            "sbe_form": 106,
            "gfe": 107,
            "affidavit": 108,
            "subcontractor_list": 109,
        }
        if self.layout.name == "L1":
            header = [
                "CITY OF QUILLFIELD, DEPARTMENT OF PUBLIC WORKS",
                f"Solicitation {solicitation_id}: {self.solicitation.title}",
                f"Bidder: {self.bidder.name}",
            ]
            form = (
                f"Form PW-{form_numbers[draft.role]} (Rev. 08/2025)"
                if draft.role in form_numbers
                else "Bidder document"
            )
            return header, [f"{form}    Page {page} of {page_count}"]
        if self.layout.name == "L2":
            stamp = f"{self.signed_on:%m/%d/%Y} 16:{10 + seeded_int(self.facts.packet_id) % 40}"
            return [
                f"FAX {self.phone}  {stamp}  {self.bidder.name.upper()}  P.{page:02d}/{page_count:02d}",
                "TO: CITY OF QUILLFIELD PURCHASING  FAX (555) 010-2000",
            ], ["TRANSMISSION RESULT: OK"]
        if self.layout.name == "L3":
            submission = f"SUB-{solicitation_id}-{self.spec.number:02d}"
            return [f"QuillBid portal export | {submission} | page {page}/{page_count}"], [
                f"Exported from the QuillBid portal by user {self.bidder.bidder_id.lower()}",
                "Portal copy. The uploaded original is retained by the City.",
            ]
        return [self.bidder.name, f"{self.bidder.street}, {self.bidder.city_line}"], [
            f"Sealed bid materials for the City of Quillfield, {solicitation_id}. Page {page}.",
            f"Prepared by {self.bidder.name} for submission through the QuillBid portal.",
        ]

    def render(self) -> RenderedPacket:
        drafts = [draft for role in self.layout.order if role != "fax_cover" for draft in self.role_drafts(role)]
        if self.spec.out_of_order:
            schedule_positions = [index for index, draft in enumerate(drafts) if draft.role == "schedule"]
            moved = [drafts[index] for index in schedule_positions]
            for index, draft in zip(schedule_positions, moved[1:] + moved[:1], strict=True):
                drafts[index] = draft
        if "fax_cover" in self.layout.order:
            drafts.insert(0, self.fax_cover_draft(len(drafts) + 1))
        trailing_entries = [(place.page_role, key, passage.text) for key, place, passage in self.placed("page_end")]
        if self.twin_line is not None:
            trailing_entries.append((self.spec.twin_role, "twin", self.twin_line))
        for page_role, key, trailing_text in trailing_entries:
            target = next(draft for draft in drafts if draft.role == page_role and not draft.unreadable)
            target.trailing.append((trailing_text, key))
        pages: list[Page] = []
        anchors: dict[str, tuple[int, int, int]] = {}
        anchor_values: dict[str, str] = {}
        roles_by_page: dict[int, Role] = {}
        for page_number, draft in enumerate(drafts, start=1):
            roles_by_page[page_number] = draft.role
            if draft.unreadable:
                pages.append(
                    Page(
                        page=page_number,
                        status="UNREADABLE",
                        lines=[Line(page=page_number, line=1, text=UNREADABLE_TEXT)],
                    )
                )
                continue
            header, footer = self.header_and_footer(draft, page_number, len(drafts))
            if draft.role == self.spec.rotated_role:
                header = [ROTATED_MARKER, *header]
            body_offset = len(header) + 1
            texts = [*header, *draft.lines, *footer]
            for anchor in draft.anchors:
                anchors[anchor.key] = (page_number, anchor.start + body_offset, anchor.end + body_offset)
                anchor_values[anchor.key] = anchor.value
            for trailing_text, trailing_key in draft.trailing:
                texts.append(trailing_text)
                anchors[trailing_key] = (page_number, len(texts), len(texts))
                anchor_values[trailing_key] = trailing_text
            pages.append(
                Page(
                    page=page_number,
                    status="OK",
                    lines=[Line(page=page_number, line=index, text=text) for index, text in enumerate(texts, start=1)],
                )
            )
        quotes = {
            key: " ".join(line.text for line in pages[page - 1].lines[start - 1 : end])
            for key, (page, start, end) in anchors.items()
        }
        gold = self.gold(pages, roles_by_page, anchors, anchor_values, quotes)
        return RenderedPacket(pages, gold, roles_by_page, anchors, quotes, self.noisy_key)

    def gold(
        self,
        pages: list[Page],
        roles_by_page: dict[int, Role],
        anchors: dict[str, tuple[int, int, int]],
        values: dict[str, str],
        quotes: dict[str, str],
    ) -> GoldExtraction:
        def gold_field(key: str) -> GoldField:
            if key not in anchors:
                return GoldField(value_as_written=None, page=None, line_start=None, line_end=None, quote=None)
            page, start, end = anchors[key]
            return GoldField(value_as_written=values[key], page=page, line_start=start, line_end=end, quote=quotes[key])

        def citation(key: str) -> GoldCitation:
            page, start, end = anchors[key]
            return GoldCitation(page=page, line_start=start, line_end=end, quote=quotes[key])

        visible = [item.schedule_item.item_no for item in self.facts.visible_items]
        planted = [
            (f"qual:{index}", phrase_bank()[place.phrase_id].category)
            for index, place in enumerate(self.spec.qualifications)
        ]
        twin: list[tuple[str, QualificationCategory | None]] = (
            [("twin", "reviewer_directed_text")] if self.twin_line else []
        )
        qualifications = [
            GoldQualification(category=category, citation=citation(key))
            for key, category in [*planted, *twin]
            if category is not None
        ]
        hard_negatives = [
            HardNegative(page=anchors[key][0], line=anchors[key][1], text=quotes[key])
            for key in (f"neg:{index}" for index in range(len(self.spec.hard_negatives)))
        ]
        return GoldExtraction(
            page_map=[
                GoldPage(
                    page=page.page,
                    page_type="other" if page.status == "UNREADABLE" else PAGE_TYPES[roles_by_page[page.page]],
                )
                for page in pages
            ],
            total_words=gold_field("total_words"),
            total_figures=gold_field("total_figures"),
            line_items=[
                GoldLineItem(
                    item_no=number,
                    quantity=gold_field(f"item:{number}:quantity"),
                    unit_price=gold_field(f"item:{number}:unit_price"),
                    extension=gold_field(f"item:{number}:extension"),
                )
                for number in visible
            ],
            bond_amount=gold_field("bond"),
            surety_name=gold_field("surety"),
            bond_principal=gold_field("principal"),
            addenda_refs=[gold_field(f"ack:{index}") for index in range(len(self.acknowledgement_lines()))],
            license_number=gold_field("license_number"),
            license_class=gold_field("license_class"),
            sbe_pct=gold_field("sbe"),
            gfe_docs_present=gold_field("gfe"),
            affidavit_signed=gold_field("signature"),
            notary_present=gold_field("notary"),
            subcontractors=[
                GoldSubcontractor(
                    name=gold_field(f"sub:{index}:name"),
                    work=gold_field(f"sub:{index}:work"),
                    amount=gold_field(f"sub:{index}:amount"),
                )
                for index in range(1, len(self.facts.subcontractors) + 1)
            ],
            validity_days=gold_field("validity"),
            corrections_marked=[
                citation(f"correction:{number}") for number in visible if number in self.spec.hand_corrections
            ],
            qualifications=qualifications,
            hard_negatives=hard_negatives,
        )
