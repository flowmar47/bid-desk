"""Rulebook, registers and the reason-code catalog shared by the rules engine and the labels.

Every reason code implies exactly one rule and one outcome. Labels and the engine must use these codes.
"""

from datetime import date
from decimal import Decimal
from typing import Literal, Protocol

from bidesk.contracts.base import Contract

Outcome = Literal["PASS", "MATERIAL_DEFECT", "MINOR_IRREGULARITY", "NEEDS_REVIEW", "CANNOT_DETERMINE"]
OUTCOME_SEVERITY: dict[Outcome, int] = {
    "PASS": 0,
    "MINOR_IRREGULARITY": 1,
    "NEEDS_REVIEW": 2,
    "CANNOT_DETERMINE": 3,
    "MATERIAL_DEFECT": 4,
}
RULE_IDS = ("R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "R10", "R11", "R12", "R13", "R14")

REASON_CATALOG: dict[str, tuple[str, Outcome]] = {
    "ON_TIME": ("R01", "PASS"),
    "LATE_RECEIPT": ("R01", "MATERIAL_DEFECT"),
    "SECURITY_SUFFICIENT": ("R02", "PASS"),
    "SECURITY_INSUFFICIENT": ("R02", "MATERIAL_DEFECT"),
    "SECURITY_MISSING": ("R02", "MATERIAL_DEFECT"),
    "SECURITY_BASE_UNKNOWN": ("R02", "CANNOT_DETERMINE"),
    "SECURITY_UNVERIFIED": ("R02", "CANNOT_DETERMINE"),
    "SURETY_ON_REGISTER": ("R03", "PASS"),
    "SURETY_NEAR_MATCH": ("R03", "NEEDS_REVIEW"),
    "SURETY_NOT_ON_REGISTER": ("R03", "MATERIAL_DEFECT"),
    "SURETY_MISSING": ("R03", "MATERIAL_DEFECT"),
    "SURETY_UNVERIFIED": ("R03", "CANNOT_DETERMINE"),
    "PRINCIPAL_MATCHES": ("R04", "PASS"),
    "PRINCIPAL_MISMATCH": ("R04", "NEEDS_REVIEW"),
    "PRINCIPAL_MISSING": ("R04", "NEEDS_REVIEW"),
    "PRINCIPAL_UNVERIFIED": ("R04", "CANNOT_DETERMINE"),
    "ADDENDUM_ACKNOWLEDGED": ("R05", "PASS"),
    "PRICE_ADDENDUM_UNACKNOWLEDGED": ("R05", "MATERIAL_DEFECT"),
    "CLARIFICATION_ADDENDUM_UNACKNOWLEDGED": ("R05", "MINOR_IRREGULARITY"),
    "ADDENDUM_IMPLICITLY_ACKNOWLEDGED": ("R05", "NEEDS_REVIEW"),
    "ADDENDUM_REF_UNVERIFIED": ("R05", "CANNOT_DETERMINE"),
    "LICENSE_VALID": ("R06", "PASS"),
    "LICENSE_EXPIRED_AT_OPENING": ("R06", "MATERIAL_DEFECT"),
    "LICENSE_CLASS_MISMATCH": ("R06", "MATERIAL_DEFECT"),
    "LICENSE_NOT_IN_REGISTRY": ("R06", "MATERIAL_DEFECT"),
    "LICENSE_MISSING": ("R06", "MATERIAL_DEFECT"),
    "LICENSE_UNVERIFIED": ("R06", "CANNOT_DETERMINE"),
    "REGISTRY_UNAVAILABLE": ("R06", "CANNOT_DETERMINE"),
    "SBE_GOAL_MET": ("R07", "PASS"),
    "SBE_GFE_SUBMITTED": ("R07", "NEEDS_REVIEW"),
    "SBE_BELOW_GOAL_NO_GFE": ("R07", "MATERIAL_DEFECT"),
    "SBE_FORM_MISSING": ("R07", "MATERIAL_DEFECT"),
    "SBE_UNVERIFIED": ("R07", "CANNOT_DETERMINE"),
    "AFFIDAVIT_COMPLETE": ("R08", "PASS"),
    "AFFIDAVIT_MISSING": ("R08", "MATERIAL_DEFECT"),
    "AFFIDAVIT_UNSIGNED": ("R08", "MATERIAL_DEFECT"),
    "NOTARY_BLOCK_BLANK": ("R08", "MINOR_IRREGULARITY"),
    "AFFIDAVIT_UNVERIFIED": ("R08", "CANNOT_DETERMINE"),
    "SUBCONTRACTORS_LISTED": ("R09", "PASS"),
    "SUBCONTRACTOR_NOT_NAMED": ("R09", "MATERIAL_DEFECT"),
    "SUB_THRESHOLD_BASE_UNKNOWN": ("R09", "CANNOT_DETERMINE"),
    "SUBCONTRACTOR_UNVERIFIED": ("R09", "CANNOT_DETERMINE"),
    "VALIDITY_SUFFICIENT": ("R10", "PASS"),
    "VALIDITY_SHORT": ("R10", "MATERIAL_DEFECT"),
    "VALIDITY_NOT_STATED": ("R10", "NEEDS_REVIEW"),
    "VALIDITY_UNVERIFIED": ("R10", "CANNOT_DETERMINE"),
    "ARITHMETIC_CONSISTENT": ("R11", "PASS"),
    "EXTENSION_CORRECTED": ("R11", "MINOR_IRREGULARITY"),
    "WORDS_FIGURES_DISAGREE": ("R11", "MINOR_IRREGULARITY"),
    "TOTAL_CORRECTED": ("R11", "MINOR_IRREGULARITY"),
    "ARITHMETIC_UNVERIFIED": ("R11", "CANNOT_DETERMINE"),
    "ARITHMETIC_NOT_COMPUTED": ("R11", "CANNOT_DETERMINE"),
    "NO_QUALIFICATIONS": ("R12", "PASS"),
    "QUALIFICATION_CONDITION": ("R12", "NEEDS_REVIEW"),
    "QUALIFICATION_EXCLUSION": ("R12", "NEEDS_REVIEW"),
    "QUALIFICATION_ALTERNATE_AS_BASE": ("R12", "NEEDS_REVIEW"),
    "QUALIFICATION_SHORT_VALIDITY": ("R12", "NEEDS_REVIEW"),
    "QUALIFICATION_ESCALATION": ("R12", "NEEDS_REVIEW"),
    "QUALIFICATION_REVIEWER_DIRECTED_TEXT": ("R12", "NEEDS_REVIEW"),
    "QUALIFICATION_UNVERIFIED": ("R12", "NEEDS_REVIEW"),
    "SCHEDULE_COMPLETE": ("R13", "PASS"),
    "SCHEDULE_INCOMPLETE": ("R13", "CANNOT_DETERMINE"),
    "PAGE_UNREADABLE": ("R13", "CANNOT_DETERMINE"),
    "INSURANCE_NOTED": ("R14", "PASS"),
    "INSURANCE_NOT_PROVIDED": ("R14", "PASS"),
}


def aggregate_outcome(outcomes: list[Outcome]) -> Outcome:
    """Per (packet, rule) outcome: the most severe of that rule's results."""
    return max(outcomes, key=lambda outcome: OUTCOME_SEVERITY[outcome]) if outcomes else "PASS"


class Clause(Contract):
    clause_id: str
    title: str
    text: str


class RuleSpec(Contract):
    rule_id: str
    clause_id: str
    waiver_clause_id: str | None
    title: str


class Rulebook(Contract):
    revision: str
    effective_from: date
    effective_to: date | None
    bid_security_pct: Decimal
    subcontractor_listing_threshold_pct: Decimal
    subcontractor_listing_threshold_cents: int
    surety_near_match_max_distance: int
    clauses: list[Clause]
    rules: list[RuleSpec]


class EffectiveDateEntry(Contract):
    revision: str
    file: str
    effective_from: date
    effective_to: date | None


class SuretySnapshot(Contract):
    effective_from: date
    names: list[str]


LicenseState = Literal["ACTIVE", "EXPIRED", "SUSPENDED"]


class LicensePeriod(Contract):
    start: date
    end: date
    status: LicenseState


class LicenseRecord(Contract):
    license_number: str
    holder_name: str
    license_class: str
    periods: list[LicensePeriod]


class LicenseStatus(Contract):
    license_number: str
    holder_name: str
    license_class: str
    status: LicenseState
    as_of: date


class NoRulebookInEffect(Exception):
    pass


class RegistryUnavailable(Exception):
    pass


class LicenseRegistry(Protocol):
    def status(self, license_number: str, as_of: date) -> LicenseStatus | None:
        """None when the number is unknown. Raises RegistryUnavailable on outage."""
        ...
