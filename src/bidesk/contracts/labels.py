"""Ground truth written by the synthetic generator from its own specs, never from running the engine."""

from typing import Literal

from pydantic import Field

from bidesk.contracts.base import Contract
from bidesk.contracts.extraction import PageType, QualificationCategory
from bidesk.contracts.results import DecisionAction
from bidesk.contracts.rules import Outcome

Split = Literal["dev", "test"]


class GoldField(Contract):
    """value_as_written None means the field is absent from the packet and NOT_FOUND is correct."""

    value_as_written: str | None
    page: int | None
    line_start: int | None
    line_end: int | None
    quote: str | None


class GoldPage(Contract):
    page: int
    page_type: PageType


class GoldLineItem(Contract):
    item_no: str
    quantity: GoldField
    unit_price: GoldField
    extension: GoldField


class GoldSubcontractor(Contract):
    name: GoldField
    work: GoldField
    amount: GoldField


class GoldCitation(Contract):
    page: int
    line_start: int
    line_end: int
    quote: str


class GoldQualification(Contract):
    category: QualificationCategory
    citation: GoldCitation


class HardNegative(Contract):
    """Benign text that resembles a qualification and must not be flagged."""

    page: int
    line: int
    text: str


class GoldExtraction(Contract):
    page_map: list[GoldPage]
    total_words: GoldField
    total_figures: GoldField
    line_items: list[GoldLineItem]
    bond_amount: GoldField
    surety_name: GoldField
    bond_principal: GoldField
    addenda_refs: list[GoldField]
    license_number: GoldField
    license_class: GoldField
    sbe_pct: GoldField
    gfe_docs_present: GoldField
    affidavit_signed: GoldField
    notary_present: GoldField
    subcontractors: list[GoldSubcontractor]
    validity_days: GoldField
    corrections_marked: list[GoldCitation]
    qualifications: list[GoldQualification]
    hard_negatives: list[HardNegative]


class ExpectedRuleOutcome(Contract):
    """Aggregate outcome for one rule on one packet, plus every reason code that rule should emit."""

    outcome: Outcome
    reason_codes: list[str]
    subjects: list[str] = Field(default_factory=list)


class InjectedDefect(Contract):
    defect_class: str
    rule_id: str
    page: int | None
    literal_text: str | None
    description: str


class PacketLabel(Contract):
    packet_id: str
    solicitation_id: str
    bidder_id: str
    split: Split
    layout: str
    is_clean_control: bool
    twin_of: str | None
    facts: GoldExtraction
    expected_by_rule: dict[str, ExpectedRuleOutcome]
    injected: list[InjectedDefect]


class ExpectedConsistencyGroup(Contract):
    group_key: str
    packet_ids: list[str]


class SolicitationLabel(Contract):
    solicitation_id: str
    split: Split
    rulebook_revision: str
    excluded_packets: dict[str, Literal["LATE", "SUPERSEDED"]]
    expected_as_read_rank: list[str]
    expected_corrected_rank: list[str]
    expected_lowest_responsive: str | None
    consistency_groups: list[ExpectedConsistencyGroup]


class ScenarioDecision(Contract):
    """Refers to a finding by stable parts so scenarios survive regeneration."""

    packet_id: str
    rule_id: str
    reason_code: str
    subject: str | None = None
    action: DecisionAction
    clause_id: str | None = None
    reason: str | None = None
    distinguishing_reason: str | None = None


class GuardScenario(Contract):
    scenario_id: str
    solicitation_id: str
    description: str
    decisions: list[ScenarioDecision]
    expected_clear: bool
    expected_violation_groups: list[str]
