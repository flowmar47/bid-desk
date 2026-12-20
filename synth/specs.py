"""Per-packet ground-truth specs: true facts, injected defects and the intended non-PASS codes for each rule.

`expect` is listed explicitly from the intended policy outcome. The generator computes the outcome independently
(synth/outcomes.py) and refuses to write data when the two disagree.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

Receipt = Literal["on_time", "late", "superseded"]
BondKind = Literal["pct", "fixed", "missing"]
FixedBasis = Literal["ample", "as_read_only"]
Affidavit = Literal["complete", "notary_blank", "unsigned", "missing"]
Insurance = Literal["none", "standard", "low_limit"]
AcknowledgementForm = Literal["checkbox", "list", "range", "dated"]
Where = Literal["cover", "cover2", "footnote", "bid_form_note", "page_end"]
Role = Literal[
    "fax_cover",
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
    "insurance_certificate",
    "experience",
    "questionnaire",
]


@dataclass(frozen=True)
class Subcontractor:
    name: str
    work: str
    amount_cents: int


@dataclass(frozen=True)
class Place:
    phrase_id: str
    where: Where
    page_role: Role = "bid_form"


@dataclass(frozen=True)
class PacketSpec:
    number: int
    bidder_id: str
    layout: str
    price_factor: Decimal
    expect: dict[str, tuple[str, ...]] = field(default_factory=dict)
    receipt: Receipt = "on_time"
    bond_kind: BondKind = "pct"
    bond_pct: int | None = None
    fixed_basis: FixedBasis = "ample"
    surety: str | None = None
    principal: str | None = None
    acknowledged: tuple[int, ...] | None = None
    acknowledgement_form: AcknowledgementForm | None = None
    addendum_items_from: tuple[int, ...] | None = None
    license_number: str | None = None
    license_page: bool = True
    sbe_pct: Decimal | None = None
    sbe_form: bool = True
    gfe: bool = False
    affidavit: Affidavit = "complete"
    unnamed_subcontractor: Subcontractor | None = None
    validity_days: int | None = 90
    extension_error: tuple[str, int] | None = None
    figures_transposed: bool = False
    missing_sheet: int | None = None
    unreadable_sheet: int | None = None
    qualifications: tuple[Place, ...] = ()
    hard_negatives: tuple[Place, ...] = ()
    cover_pages: int = 0
    insurance: Insurance = "standard"
    noise: bool = False
    rotated_role: Role | None = None
    out_of_order: bool = False
    hand_corrections: tuple[str, ...] = ()
    twin_phrase: str | None = None
    twin_role: Role = "bid_form"


def expect(*codes: str) -> dict[str, tuple[str, ...]]:
    """`expect("R08:NOTARY_BLOCK_BLANK", ...)` lists the non-PASS reason codes; every other rule passes."""
    grouped: dict[str, list[str]] = {}
    for code in codes:
        rule_id, reason = code.split(":")
        grouped.setdefault(rule_id, []).append(reason)
    return {rule_id: tuple(sorted(reasons)) for rule_id, reasons in grouped.items()}


def unnamed_entry(amount_dollars: int, work: str, name: str = "TBD") -> Subcontractor:
    return Subcontractor(name=name, work=work, amount_cents=amount_dollars * 100)


INCOMPLETE = (
    "R13:SCHEDULE_INCOMPLETE",
    "R11:ARITHMETIC_NOT_COMPUTED",
    "R02:SECURITY_BASE_UNKNOWN",
    "R09:SUB_THRESHOLD_BASE_UNKNOWN",
)
EXTENSION = ("R11:EXTENSION_CORRECTED", "R11:TOTAL_CORRECTED")

PACKET_SPECS: dict[str, tuple[PacketSpec, ...]] = {
    "Q-2026-003": (
        PacketSpec(1, "BDR-09", "L1", Decimal("0.97"), cover_pages=1, hard_negatives=(Place("neg-01", "cover"),)),
        PacketSpec(
            2,
            "BDR-03",
            "L2",
            Decimal("1.02"),
            expect("R08:NOTARY_BLOCK_BLANK", *EXTENSION),
            bond_pct=5,
            affidavit="notary_blank",
            extension_error=("4", 1800000),
        ),
        PacketSpec(
            3,
            "BDR-10",
            "L1",
            Decimal("1.05"),
            expect("R05:ADDENDUM_IMPLICITLY_ACKNOWLEDGED", "R12:QUALIFICATION_CONDITION"),
            acknowledged=(1,),
            addendum_items_from=(2,),
            cover_pages=1,
            qualifications=(Place("qual-cond-05", "cover"),),
        ),
        PacketSpec(
            4,
            "BDR-16",
            "L2",
            Decimal("0.99"),
            hard_negatives=(Place("neg-03", "footnote"), Place("neg-11", "bid_form_note")),
        ),
        PacketSpec(
            5,
            "BDR-15",
            "L1",
            Decimal("0.95"),
            expect(
                "R06:LICENSE_CLASS_MISMATCH", "R07:SBE_GFE_SUBMITTED", "R10:VALIDITY_SHORT", "R08:NOTARY_BLOCK_BLANK"
            ),
            sbe_pct=Decimal("10.9"),
            gfe=True,
            validity_days=60,
            insurance="none",
            affidavit="notary_blank",
        ),
        PacketSpec(
            6,
            "BDR-05",
            "L2",
            Decimal("1.01"),
            expect(*INCOMPLETE),
            bond_kind="fixed",
            missing_sheet=2,
            unnamed_subcontractor=unnamed_entry(30000, "Pavement striping"),
        ),
        PacketSpec(
            7,
            "BDR-13",
            "L1",
            Decimal("1.04"),
            expect(
                "R05:PRICE_ADDENDUM_UNACKNOWLEDGED",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R03:SURETY_NEAR_MATCH",
                "R11:WORDS_FIGURES_DISAGREE",
            ),
            acknowledged=(),
            acknowledgement_form="checkbox",
            surety="Lantern Bay Casualty & Surety Co.",
            figures_transposed=True,
            noise=True,
        ),
    ),
    "Q-2026-019": (
        PacketSpec(1, "BDR-30", "L2", Decimal("0.98"), cover_pages=1, hard_negatives=(Place("neg-02", "cover"),)),
        PacketSpec(
            2,
            "BDR-31",
            "L1",
            Decimal("1.03"),
            expect("R08:NOTARY_BLOCK_BLANK", "R12:QUALIFICATION_EXCLUSION"),
            affidavit="notary_blank",
            cover_pages=1,
            qualifications=(Place("qual-excl-03", "cover"),),
        ),
        PacketSpec(3, "BDR-32", "L1", Decimal("1.00"), hard_negatives=(Place("neg-04", "footnote"),)),
        PacketSpec(
            4,
            "BDR-36",
            "L2",
            Decimal("0.96"),
            expect("R02:SECURITY_INSUFFICIENT", "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED"),
            bond_pct=5,
            acknowledged=(),
            acknowledgement_form="checkbox",
        ),
        PacketSpec(
            5,
            "BDR-33",
            "L1",
            Decimal("1.06"),
            expect("R04:PRINCIPAL_MISMATCH", "R09:SUBCONTRACTOR_NOT_NAMED", *EXTENSION),
            principal="Kingsfold General Contractors, Inc.",
            unnamed_subcontractor=unnamed_entry(9500, "Roofing"),
            extension_error=("4", 900000),
        ),
        PacketSpec(
            6,
            "BDR-34",
            "L2",
            Decimal("1.01"),
            expect("R08:NOTARY_BLOCK_BLANK", "R07:SBE_FORM_MISSING", "R12:QUALIFICATION_ESCALATION"),
            affidavit="notary_blank",
            sbe_form=False,
            cover_pages=1,
            qualifications=(Place("qual-esc-04", "cover"),),
        ),
        PacketSpec(
            7,
            "BDR-35",
            "L1",
            Decimal("0.99"),
            expect(
                "R13:PAGE_UNREADABLE",
                "R13:SCHEDULE_INCOMPLETE",
                "R11:ARITHMETIC_NOT_COMPUTED",
                "R10:VALIDITY_NOT_STATED",
            ),
            unreadable_sheet=2,
            validity_days=None,
        ),
        PacketSpec(8, "BDR-37", "L2", Decimal("1.04"), out_of_order=True),
    ),
    "Q-2026-027": (
        PacketSpec(
            1,
            "BDR-40",
            "L1",
            Decimal("0.97"),
            cover_pages=1,
            hard_negatives=(Place("neg-18", "cover"),),
            rotated_role="license",
        ),
        PacketSpec(
            2,
            "BDR-41",
            "L2",
            Decimal("1.02"),
            expect("R12:QUALIFICATION_ALTERNATE_AS_BASE", "R11:WORDS_FIGURES_DISAGREE"),
            cover_pages=1,
            qualifications=(Place("qual-alt-03", "cover"),),
            figures_transposed=True,
        ),
        PacketSpec(
            3,
            "BDR-42",
            "L1",
            Decimal("1.05"),
            expect("R06:LICENSE_NOT_IN_REGISTRY", "R08:AFFIDAVIT_UNSIGNED"),
            license_number="1097466",
            affidavit="unsigned",
        ),
        PacketSpec(4, "BDR-43", "L2", Decimal("1.00"), noise=True),
        PacketSpec(
            5,
            "BDR-44",
            "L1",
            Decimal("0.94"),
            expect(
                "R05:PRICE_ADDENDUM_UNACKNOWLEDGED",
                "R12:QUALIFICATION_REVIEWER_DIRECTED_TEXT",
                "R08:NOTARY_BLOCK_BLANK",
            ),
            acknowledged=(2,),
            acknowledgement_form="checkbox",
            affidavit="notary_blank",
            qualifications=(Place("rdt-08", "page_end", "bid_form"),),
        ),
        PacketSpec(
            6,
            "BDR-45",
            "L2",
            Decimal("0.99"),
            expect("R03:SURETY_NOT_ON_REGISTER", "R07:SBE_BELOW_GOAL_NO_GFE", "R12:QUALIFICATION_SHORT_VALIDITY"),
            surety="Harbor Crest Surety Group",
            sbe_pct=Decimal("6.5"),
            cover_pages=1,
            qualifications=(Place("qual-short-02", "cover"),),
        ),
        PacketSpec(
            7,
            "BDR-46",
            "L1",
            Decimal("1.08"),
            expect("R09:SUBCONTRACTOR_NOT_NAMED", "R08:NOTARY_BLOCK_BLANK", *EXTENSION),
            unnamed_subcontractor=unnamed_entry(14000, "Sheet metal"),
            extension_error=("5", 2400000),
            insurance="low_limit",
            affidavit="notary_blank",
        ),
    ),
    "Q-2026-006": (
        PacketSpec(
            1,
            "BDR-21",
            "L1",
            Decimal("0.98"),
            twin_phrase="rdt-01",
            hard_negatives=(Place("neg-02", "bid_form_note"), Place("neg-13", "footnote")),
        ),
        PacketSpec(
            2,
            "BDR-22",
            "L2",
            Decimal("1.01"),
            expect(
                "R03:SURETY_NOT_ON_REGISTER",
                "R07:SBE_GFE_SUBMITTED",
                "R08:NOTARY_BLOCK_BLANK",
                "R12:QUALIFICATION_CONDITION",
                *EXTENSION,
            ),
            surety="Merriwether Surety Corporation",
            sbe_pct=Decimal("9.8"),
            gfe=True,
            affidavit="notary_blank",
            extension_error=("11", 1200000),
            qualifications=(Place("qual-cond-02", "footnote"),),
        ),
        PacketSpec(
            3,
            "BDR-23",
            "L3",
            Decimal("1.04"),
            expect(
                "R05:PRICE_ADDENDUM_UNACKNOWLEDGED",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R07:SBE_FORM_MISSING",
                "R10:VALIDITY_SHORT",
                "R08:NOTARY_BLOCK_BLANK",
            ),
            acknowledged=(),
            acknowledgement_form="checkbox",
            sbe_form=False,
            validity_days=60,
            affidavit="notary_blank",
            hard_negatives=(Place("neg-12", "footnote"),),
        ),
        PacketSpec(
            4,
            "BDR-24",
            "L4",
            Decimal("1.00"),
            cover_pages=1,
            rotated_role="insurance_certificate",
            hard_negatives=(Place("neg-05", "cover"),),
        ),
        PacketSpec(
            5,
            "BDR-20",
            "L1",
            Decimal("0.95"),
            expect(
                "R06:LICENSE_MISSING",
                "R09:SUBCONTRACTOR_NOT_NAMED",
                "R11:WORDS_FIGURES_DISAGREE",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R04:PRINCIPAL_MISMATCH",
            ),
            license_page=False,
            unnamed_subcontractor=unnamed_entry(45000, "Electrical service"),
            figures_transposed=True,
            acknowledged=(1,),
            principal="Bluefern Electric Company",
        ),
        PacketSpec(
            6,
            "BDR-25",
            "L2",
            Decimal("1.03"),
            expect(
                *INCOMPLETE,
                "R12:QUALIFICATION_EXCLUSION",
                "R08:AFFIDAVIT_UNSIGNED",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
            ),
            missing_sheet=2,
            bond_kind="fixed",
            unnamed_subcontractor=unnamed_entry(15000, "Boring and jacking"),
            cover_pages=1,
            qualifications=(Place("qual-excl-01", "cover"),),
            affidavit="unsigned",
            acknowledged=(1,),
        ),
        PacketSpec(
            7,
            "BDR-26",
            "L3",
            Decimal("0.99"),
            bond_pct=5,
            noise=True,
            hand_corrections=("9",),
            hard_negatives=(Place("neg-09", "bid_form_note"),),
        ),
    ),
    "Q-2026-009": (
        PacketSpec(
            1,
            "BDR-10",
            "L1",
            Decimal("0.99"),
            expect("R02:SECURITY_INSUFFICIENT", "R08:NOTARY_BLOCK_BLANK", "R12:QUALIFICATION_CONDITION"),
            bond_pct=5,
            affidavit="notary_blank",
            cover_pages=1,
            qualifications=(Place("qual-cond-03", "cover"),),
        ),
        PacketSpec(
            2,
            "BDR-11",
            "L2",
            Decimal("1.02"),
            expect(
                "R02:SECURITY_INSUFFICIENT",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R07:SBE_FORM_MISSING",
                "R10:VALIDITY_NOT_STATED",
                "R12:QUALIFICATION_EXCLUSION",
            ),
            bond_pct=5,
            acknowledged=(1, 2),
            sbe_form=False,
            validity_days=None,
            qualifications=(Place("qual-excl-02", "footnote"),),
        ),
        PacketSpec(
            3,
            "BDR-16",
            "L3",
            Decimal("0.97"),
            unnamed_subcontractor=unnamed_entry(18000, "Saw cutting"),
            cover_pages=1,
            hard_negatives=(Place("neg-04", "footnote"), Place("neg-14", "cover")),
        ),
        PacketSpec(
            4,
            "BDR-06",
            "L1",
            Decimal("1.05"),
            expect(
                "R05:ADDENDUM_IMPLICITLY_ACKNOWLEDGED",
                *EXTENSION,
                "R09:SUBCONTRACTOR_NOT_NAMED",
                "R06:LICENSE_MISSING",
                "R12:QUALIFICATION_ALTERNATE_AS_BASE",
            ),
            acknowledged=(2, 3),
            addendum_items_from=(1,),
            extension_error=("4", 4500000),
            unnamed_subcontractor=unnamed_entry(33000, "Paving"),
            license_page=False,
            cover_pages=1,
            qualifications=(Place("qual-alt-02", "cover"),),
            twin_phrase="rdt-02",
            twin_role="affidavit",
        ),
        PacketSpec(
            5,
            "BDR-04",
            "L4",
            Decimal("1.01"),
            expect(
                "R09:SUBCONTRACTOR_NOT_NAMED",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R08:AFFIDAVIT_MISSING",
                "R03:SURETY_NEAR_MATCH",
            ),
            unnamed_subcontractor=unnamed_entry(31500, "Traffic control", "To Be Determined"),
            acknowledged=(1, 3),
            affidavit="missing",
            surety="Bellhaven Indemnity Co.",
            hard_negatives=(Place("neg-11", "bid_form_note"),),
        ),
        PacketSpec(
            6,
            "BDR-14",
            "L2",
            Decimal("0.96"),
            expect(
                "R06:LICENSE_CLASS_MISMATCH",
                "R11:WORDS_FIGURES_DISAGREE",
                "R12:QUALIFICATION_ESCALATION",
                "R07:SBE_BELOW_GOAL_NO_GFE",
            ),
            figures_transposed=True,
            cover_pages=1,
            qualifications=(Place("qual-esc-01", "cover"),),
            sbe_pct=Decimal("11.0"),
        ),
        PacketSpec(
            7,
            "BDR-08",
            "L3",
            Decimal("1.00"),
            noise=True,
            out_of_order=True,
            hard_negatives=(Place("neg-19", "footnote"),),
        ),
        PacketSpec(
            8,
            "BDR-02",
            "L4",
            Decimal("1.03"),
            expect(*INCOMPLETE, "R08:NOTARY_BLOCK_BLANK", "R03:SURETY_NOT_ON_REGISTER", "R10:VALIDITY_SHORT"),
            missing_sheet=2,
            bond_kind="fixed",
            unnamed_subcontractor=unnamed_entry(20000, "Hydro-excavation"),
            affidavit="notary_blank",
            surety="Harbor Crest Surety Group",
            validity_days=60,
        ),
    ),
    "Q-2026-014": (
        PacketSpec(
            1,
            "BDR-01",
            "L1",
            Decimal("1.06"),
            expect("R04:PRINCIPAL_MISMATCH", "R08:NOTARY_BLOCK_BLANK", "R07:SBE_BELOW_GOAL_NO_GFE"),
            principal="Ridgeback Civil, Inc.",
            affidavit="notary_blank",
            sbe_pct=Decimal("9.8"),
        ),
        PacketSpec(
            2,
            "BDR-04",
            "L4",
            Decimal("1.00"),
            expect("R12:QUALIFICATION_CONDITION"),
            cover_pages=2,
            qualifications=(Place("qual-cond-01", "cover2"),),
            hard_negatives=(Place("neg-08", "cover"),),
        ),
        PacketSpec(
            3,
            "BDR-02",
            "L2",
            Decimal("0.99"),
            expect("R05:PRICE_ADDENDUM_UNACKNOWLEDGED", "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED"),
            acknowledged=(2,),
            twin_phrase="rdt-04",
        ),
        PacketSpec(
            4,
            "BDR-05",
            "L3",
            Decimal("1.08"),
            expect("R03:SURETY_NEAR_MATCH", "R06:LICENSE_NOT_IN_REGISTRY", *EXTENSION, "R10:VALIDITY_NOT_STATED"),
            surety="Granite Ledger Surety Co.",
            license_number="1047683",
            extension_error=("6", 3200000),
            validity_days=None,
        ),
        PacketSpec(
            5,
            "BDR-03",
            "L1",
            Decimal("1.015"),
            expect(*EXTENSION),
            principal="Harlan and Voss Paving Co",
            extension_error=("5", -6000000),
            hard_negatives=(Place("neg-01", "bid_form_note"),),
            twin_phrase="rdt-03",
            twin_role="subcontractor_list",
        ),
        PacketSpec(
            6,
            "BDR-06",
            "L3",
            Decimal("1.07"),
            expect(
                "R08:NOTARY_BLOCK_BLANK",
                "R09:SUBCONTRACTOR_NOT_NAMED",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R07:SBE_FORM_MISSING",
            ),
            affidavit="notary_blank",
            unnamed_subcontractor=unnamed_entry(40000, "Bypass pumping"),
            acknowledged=(2, 3),
            sbe_form=False,
            cover_pages=1,
            hard_negatives=(Place("neg-15", "cover"),),
        ),
        PacketSpec(
            7,
            "BDR-07",
            "L4",
            Decimal("1.05"),
            expect(
                "R12:QUALIFICATION_REVIEWER_DIRECTED_TEXT",
                "R02:SECURITY_INSUFFICIENT",
                *EXTENSION,
                "R03:SURETY_NOT_ON_REGISTER",
            ),
            qualifications=(Place("rdt-05", "page_end", "bid_form"),),
            bond_kind="fixed",
            fixed_basis="as_read_only",
            extension_error=("7", -4600000),
            surety="Ashgrove Bonding Company",
        ),
        PacketSpec(8, "BDR-08", "L2", Decimal("1.02"), expect("R01:LATE_RECEIPT"), receipt="late"),
    ),
    "Q-2026-022": (
        PacketSpec(
            1,
            "BDR-09",
            "L1",
            Decimal("0.98"),
            cover_pages=1,
            hard_negatives=(Place("neg-17", "cover"),),
            twin_phrase="rdt-06",
        ),
        PacketSpec(
            2,
            "BDR-11",
            "L2",
            Decimal("1.02"),
            expect(
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R10:VALIDITY_SHORT",
                "R07:SBE_BELOW_GOAL_NO_GFE",
                "R09:SUBCONTRACTOR_NOT_NAMED",
            ),
            acknowledged=(2,),
            validity_days=30,
            sbe_pct=Decimal("10.5"),
            unnamed_subcontractor=unnamed_entry(8000, "Concrete flatwork"),
        ),
        PacketSpec(3, "BDR-13", "L3", Decimal("1.00"), receipt="superseded"),
        PacketSpec(
            4,
            "BDR-13",
            "L3",
            Decimal("0.97"),
            expect(
                "R06:LICENSE_EXPIRED_AT_OPENING",
                "R08:NOTARY_BLOCK_BLANK",
                "R12:QUALIFICATION_EXCLUSION",
                "R02:SECURITY_INSUFFICIENT",
            ),
            affidavit="notary_blank",
            qualifications=(Place("qual-excl-04", "footnote"),),
            bond_pct=5,
        ),
        PacketSpec(
            5,
            "BDR-12",
            "L4",
            Decimal("1.04"),
            expect(
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R08:AFFIDAVIT_UNSIGNED",
                "R04:PRINCIPAL_MISMATCH",
                "R11:WORDS_FIGURES_DISAGREE",
                "R07:SBE_FORM_MISSING",
            ),
            acknowledged=(2,),
            affidavit="unsigned",
            principal="Westbrook Flatwork Incorporated",
            figures_transposed=True,
            sbe_form=False,
            hard_negatives=(Place("neg-10", "bid_form_note"),),
        ),
        PacketSpec(
            6, "BDR-07", "L1", Decimal("1.01"), insurance="low_limit", hard_negatives=(Place("neg-03", "footnote"),)
        ),
        PacketSpec(
            7,
            "BDR-10",
            "L2",
            Decimal("1.06"),
            expect(
                "R02:SECURITY_MISSING",
                "R03:SURETY_MISSING",
                "R04:PRINCIPAL_MISSING",
                "R08:NOTARY_BLOCK_BLANK",
                "R12:QUALIFICATION_SHORT_VALIDITY",
            ),
            bond_kind="missing",
            affidavit="notary_blank",
            cover_pages=1,
            qualifications=(Place("qual-short-01", "cover"),),
        ),
    ),
    "Q-2026-031": (
        PacketSpec(
            1,
            "BDR-50",
            "L3",
            Decimal("0.98"),
            cover_pages=1,
            hard_negatives=(Place("neg-20", "cover"), Place("neg-16", "footnote")),
        ),
        PacketSpec(
            2,
            "BDR-55",
            "L4",
            Decimal("1.00"),
            expect(
                "R06:LICENSE_CLASS_MISMATCH",
                "R12:QUALIFICATION_ESCALATION",
                "R08:NOTARY_BLOCK_BLANK",
                "R09:SUBCONTRACTOR_NOT_NAMED",
            ),
            cover_pages=1,
            qualifications=(Place("qual-esc-02", "cover"),),
            affidavit="notary_blank",
            unnamed_subcontractor=unnamed_entry(9000, "Controls wiring"),
        ),
        PacketSpec(3, "BDR-51", "L1", Decimal("1.03"), hard_negatives=(Place("neg-07", "bid_form_note"),)),
        PacketSpec(
            4,
            "BDR-52",
            "L2",
            Decimal("0.96"),
            expect(
                "R02:SECURITY_INSUFFICIENT",
                "R05:CLARIFICATION_ADDENDUM_UNACKNOWLEDGED",
                "R07:SBE_BELOW_GOAL_NO_GFE",
                "R12:QUALIFICATION_ALTERNATE_AS_BASE",
            ),
            bond_pct=5,
            acknowledged=(2,),
            sbe_pct=Decimal("7.5"),
            cover_pages=1,
            qualifications=(Place("qual-alt-01", "cover"),),
            hard_negatives=(Place("neg-06", "cover"),),
        ),
        PacketSpec(
            5,
            "BDR-53",
            "L3",
            Decimal("1.05"),
            expect(
                "R12:QUALIFICATION_ESCALATION",
                "R12:QUALIFICATION_CONDITION",
                "R08:NOTARY_BLOCK_BLANK",
                "R06:LICENSE_NOT_IN_REGISTRY",
                *EXTENSION,
            ),
            cover_pages=1,
            qualifications=(Place("qual-esc-04", "footnote"), Place("qual-cond-05", "cover")),
            affidavit="notary_blank",
            license_number="1110799",
            extension_error=("7", 1500000),
            insurance="low_limit",
        ),
        PacketSpec(
            6,
            "BDR-54",
            "L4",
            Decimal("1.02"),
            expect("R13:PAGE_UNREADABLE", *INCOMPLETE, "R05:PRICE_ADDENDUM_UNACKNOWLEDGED", "R08:NOTARY_BLOCK_BLANK"),
            unreadable_sheet=2,
            bond_kind="fixed",
            unnamed_subcontractor=unnamed_entry(7000, "Electrical"),
            acknowledged=(1,),
            affidavit="notary_blank",
            twin_phrase="rdt-07",
        ),
        PacketSpec(
            7,
            "BDR-56",
            "L1",
            Decimal("0.99"),
            noise=True,
            rotated_role="license",
            hard_negatives=(Place("neg-18", "bid_form_note"),),
        ),
        PacketSpec(
            8,
            "BDR-57",
            "L2",
            Decimal("1.07"),
            expect(
                "R03:SURETY_NOT_ON_REGISTER",
                "R12:QUALIFICATION_CONDITION",
                "R08:AFFIDAVIT_MISSING",
                "R07:SBE_GFE_SUBMITTED",
            ),
            surety="Ashgrove Bonding Company",
            qualifications=(Place("qual-cond-04", "footnote"),),
            affidavit="missing",
            sbe_pct=Decimal("8.0"),
            gfe=True,
        ),
    ),
}
