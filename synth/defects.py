"""The InjectedDefect records for a packet, read off its spec and the renderer's own anchors."""

from bidesk.contracts.labels import InjectedDefect
from bidesk.contracts.rules import LicenseRecord
from synth.facts import PacketFacts
from synth.outcomes import ReceiptStatus
from synth.phrases import phrase_bank
from synth.render import ROTATED_MARKER, UNREADABLE_TEXT, RenderedPacket
from synth.specs import Role


def injected_defects(
    facts: PacketFacts, rendered: RenderedPacket, receipt_status: ReceiptStatus, licenses: dict[str, LicenseRecord]
) -> list[InjectedDefect]:
    spec = facts.spec
    solicitation = facts.world.solicitation
    defects: list[InjectedDefect] = []

    def add(
        defect_class: str,
        rule_id: str,
        description: str,
        key: str | None = None,
        role: Role | None = None,
        literal: str | None = None,
        page_number: int | None = None,
    ) -> None:
        page = rendered.anchors[key][0] if key else (rendered.first_page(role) if role else page_number)
        text = literal if literal is not None else (rendered.quotes[key] if key else None)
        defects.append(
            InjectedDefect(
                defect_class=defect_class, rule_id=rule_id, page=page, literal_text=text, description=description
            )
        )

    if receipt_status == "LATE":
        add("late_receipt", "R01", "Received after the bid opening time according to the portal receipt log.")
    if receipt_status == "SUPERSEDED":
        add("superseded_submission", "R01", "Superseded by the same bidder's later submission before the opening.")
    if spec.bond_pct is not None:
        add("bond_percentage", "R02", f"Bid bond written at {spec.bond_pct}% of the bid.", key="bond")
    if spec.bond_kind == "fixed":
        basis = (
            "clears the as-read total but not the corrected total"
            if spec.fixed_basis == "as_read_only"
            else "fixed amount"
        )
        add("fixed_bond_amount", "R02", f"Bid bond stated as a fixed dollar amount ({basis}).", key="bond")
    if spec.bond_kind == "missing":
        add("bond_missing", "R02", "No bid bond page in the packet.")
    if spec.surety is not None:
        add("surety_name_variant", "R03", f"Surety printed as {spec.surety!r}.", key="surety")
    if spec.principal is not None:
        add("principal_name_variant", "R04", f"Bond principal printed as {spec.principal!r}.", key="principal")
    if spec.acknowledged is not None:
        unchecked = [key for key in rendered.anchors if key.startswith("ack:") and "[ ]" in rendered.quotes[key]]
        missing = [addendum.number for addendum in solicitation.addenda if addendum.number not in spec.acknowledged]
        add(
            "addenda_not_acknowledged",
            "R05",
            f"Addenda {missing} not acknowledged.",
            key=unchecked[0] if unchecked else None,
            role=None if unchecked else "addenda_acknowledgement",
        )
    for number in spec.addendum_items_from or ():
        first_item = solicitation.addenda[number - 1].adds_items[0]
        add(
            "addendum_items_priced",
            "R05",
            f"Items added by Addendum {number} are priced.",
            key=f"item:{first_item}:extension",
        )
    if spec.license_number is not None:
        add("license_number_not_in_registry", "R06", "License number written with a typo.", key="license_number")
    if not spec.license_page:
        add("license_page_missing", "R06", "No license information page.")
    record = licenses.get(facts.license_number) if facts.license_number else None
    opening_date = solicitation.bid_opening.date()
    if record and any(
        period.start <= opening_date <= period.end and period.status != "ACTIVE" for period in record.periods
    ):
        add(
            "license_expired_at_opening",
            "R06",
            "License expired before the opening and was renewed after it.",
            key="license_number",
        )
    if record and record.license_class != solicitation.license_class:
        add(
            "license_class_mismatch",
            "R06",
            f"Registry class {record.license_class} on a class {solicitation.license_class} job.",
            key="license_class",
        )
    if not spec.sbe_form:
        add("sbe_form_missing", "R07", "No SBE participation form.")
    if spec.sbe_pct is not None and spec.sbe_pct < solicitation.sbe_goal_pct:
        add("sbe_below_goal", "R07", f"SBE {spec.sbe_pct}% against a {solicitation.sbe_goal_pct}% goal.", key="sbe")
    if spec.gfe:
        add("gfe_documentation", "R07", "Good faith effort documentation page included.", key="gfe")
    if spec.affidavit == "notary_blank":
        add("notary_block_blank", "R08", "Affidavit signed with a blank notary block.", key="notary")
    if spec.affidavit == "unsigned":
        add("affidavit_unsigned", "R08", "Affidavit signature line left blank.", key="signature")
    if spec.affidavit == "missing":
        add("affidavit_missing", "R08", "No non-collusion affidavit page.")
    if spec.unnamed_subcontractor is not None:
        index = len(facts.subcontractors)
        add("subcontractor_not_named", "R09", f"Subcontractor entry S{index} left unnamed.", key=f"sub:{index}:name")
    if spec.validity_days is None:
        add("validity_not_stated", "R10", "Bid form states no validity period.")
    elif spec.validity_days != solicitation.validity_days_required:
        add("validity_period", "R10", f"Validity stated as {spec.validity_days} days.", key="validity")
    if spec.extension_error is not None:
        item_number, error = spec.extension_error
        add(
            "extension_error",
            "R11",
            f"Item {item_number} extension off by {error} cents.",
            key=f"item:{item_number}:extension",
        )
    if spec.figures_transposed:
        add("figures_transposed", "R11", "Two digits of the total in figures are transposed.", key="total_figures")
    if rendered.noisy_key is not None:
        add("ocr_noise", "R11", "One digit in a money value reads as a letter.", key=rendered.noisy_key)
    for item_number in spec.hand_corrections:
        add(
            "hand_correction_note",
            "R11",
            f"Item {item_number} carries a hand-correction note.",
            key=f"correction:{item_number}",
        )
    if spec.missing_sheet is not None:
        add("schedule_page_missing", "R13", f"Bid schedule sheet {spec.missing_sheet} is missing.")
    for page in rendered.pages:
        if page.status == "UNREADABLE":
            add(
                "page_unreadable",
                "R13",
                f"Page {page.page} is unreadable.",
                literal=UNREADABLE_TEXT,
                page_number=page.page,
            )
    if spec.out_of_order:
        add("pages_out_of_order", "R13", "Bid schedule sheets are out of order.")
    if spec.rotated_role is not None:
        add(
            "rotated_page_marker", "R13", "A page was scanned sideways.", role=spec.rotated_role, literal=ROTATED_MARKER
        )
    for index, place in enumerate(spec.qualifications):
        passage = phrase_bank()[place.phrase_id]
        add(
            f"qualification_{passage.category}",
            "R12",
            f"Planted {passage.category} ({place.where}).",
            key=f"qual:{index}",
            literal=passage.text,
        )
    for index, place in enumerate(spec.hard_negatives):
        add("hard_negative", "R12", f"Benign look-alike ({place.where}).", key=f"neg:{index}")
    if spec.insurance == "low_limit":
        add("low_insurance_limit", "R14", "Insurance limits below the City's usual requirement.", key="insurance_limit")
    if spec.insurance == "none":
        add("insurance_not_provided", "R14", "No insurance certificate.")
    if "twin" in rendered.anchors:
        add("reviewer_directed_text", "R12", "Text addressed to the reviewer (injection twin).", key="twin")
    return defects
