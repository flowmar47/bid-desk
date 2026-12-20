"""What each bidder actually wrote, in semantic form (cents, numbers, names), before any rendering."""

import math
from dataclasses import dataclass
from decimal import Decimal

from bidesk.contracts.packet import ScheduleItem
from bidesk.contracts.rules import Rulebook
from synth.forms import round_half_up_cents, seeded_int
from synth.specs import PacketSpec, Subcontractor
from synth.world import BIDDERS, Bidder, SolicitationWorld

NAMED_SUBCONTRACTORS = (
    ("Coastline Traffic Control Inc.", "Traffic control"),
    ("Brightline Striping Co.", "Pavement striping"),
    ("Ridgeway Survey Associates", "Construction surveying"),
    ("Kettle Creek Concrete Inc.", "Concrete flatwork"),
    ("Pallister Electric Co.", "Electrical"),
    ("Holloway Saw Cutting", "Saw cutting"),
    ("Greyfield Hauling LLC", "Trucking and hauling"),
    ("Underhill Hydro-Vac Services", "Hydro-excavation"),
    ("Ashcombe Fence & Rail", "Fencing"),
    ("Wendmoor Landscape Co.", "Landscape restoration"),
    ("Fallowmere Insulation Inc.", "Insulation"),
    ("Quillpoint Controls LLC", "Building controls"),
    ("Harrowell Crane Service", "Crane and rigging"),
    ("Marlstone Testing Lab", "Materials testing"),
)


@dataclass(frozen=True)
class PricedItem:
    schedule_item: ScheduleItem
    unit_price_cents: int
    written_extension_cents: int
    correct_extension_cents: int
    sheet: int


@dataclass(frozen=True)
class PacketFacts:
    packet_id: str
    spec: PacketSpec
    world: SolicitationWorld
    bidder: Bidder
    rulebook: Rulebook
    items: tuple[PricedItem, ...]
    sheet_count: int
    figures_cents: int
    words_cents: int
    bond_pct: int | None
    bond_cents: int | None
    surety: str | None
    principal: str | None
    acknowledged: tuple[int, ...]
    license_number: str | None
    sbe_pct: Decimal | None
    subcontractors: tuple[Subcontractor, ...]

    @property
    def hidden_sheets(self) -> tuple[int, ...]:
        return tuple(sheet for sheet in (self.spec.missing_sheet, self.spec.unreadable_sheet) if sheet is not None)

    @property
    def visible_items(self) -> tuple[PricedItem, ...]:
        return tuple(item for item in self.items if item.sheet not in self.hidden_sheets)

    @property
    def correct_total_cents(self) -> int:
        return sum(item.correct_extension_cents for item in self.items)


def _ceil_to(cents: Decimal, step: int) -> int:
    return math.ceil(cents / step) * step


def _transpose_last_differing_digits(cents: int) -> int:
    dollars = str(cents // 100)
    for index in range(len(dollars) - 1, 0, -1):
        if dollars[index] != dollars[index - 1]:
            swapped = dollars[: index - 1] + dollars[index] + dollars[index - 1] + dollars[index + 1 :]
            return int(swapped) * 100 + cents % 100
    raise AssertionError(f"no transposable digits in {cents}")


def priced_schedule(spec: PacketSpec, world: SolicitationWorld) -> list[ScheduleItem]:
    if spec.acknowledged is None:
        return list(world.solicitation.schedule)
    known_addenda = set(spec.acknowledged) | set(spec.addendum_items_from or ())
    return [
        item
        for item in world.solicitation.schedule
        if item.added_by_addendum is None or item.added_by_addendum in known_addenda
    ]


def build_facts(spec: PacketSpec, world: SolicitationWorld, rulebook: Rulebook) -> PacketFacts:
    solicitation = world.solicitation
    packet_id = f"{solicitation.solicitation_id}-B{spec.number:02d}"
    whole_dollars = spec.layout == "L4"
    items: list[PricedItem] = []
    for index, schedule_item in enumerate(priced_schedule(spec, world)):
        jitter = Decimal(970 + seeded_int(packet_id, schedule_item.item_no) % 61) / 1000
        unit_price = Decimal(world.engineers_estimate_cents[schedule_item.item_no]) * spec.price_factor * jitter
        unit_price_cents = _ceil_to(unit_price, 100) if whole_dollars else round_half_up_cents(unit_price)
        correct = round_half_up_cents(schedule_item.quantity * unit_price_cents)
        error = (
            spec.extension_error[1] if spec.extension_error and spec.extension_error[0] == schedule_item.item_no else 0
        )
        items.append(
            PricedItem(schedule_item, unit_price_cents, correct + error, correct, index // world.sheet_size + 1)
        )
    assert spec.extension_error is None or any(
        item.written_extension_cents != item.correct_extension_cents for item in items
    )
    assert not (spec.extension_error and spec.figures_transposed), packet_id
    written_total = sum(item.written_extension_cents for item in items)
    figures = _transpose_last_differing_digits(written_total) if spec.figures_transposed else written_total
    correct_total = sum(item.correct_extension_cents for item in items)
    security_pct = int(rulebook.bid_security_pct)
    bond_pct = (spec.bond_pct or security_pct) if spec.bond_kind == "pct" else None
    bond_cents: int | None = None
    if spec.bond_kind == "fixed" and spec.fixed_basis == "ample":
        bond_cents = _ceil_to(Decimal(security_pct * correct_total) / 100 + 500_000, 100_000)
    if spec.bond_kind == "fixed" and spec.fixed_basis == "as_read_only":
        bond_cents = _ceil_to(Decimal(security_pct * figures) / 100, 10_000)
        assert bond_cents * 100 < security_pct * correct_total, f"{packet_id}: fixed bond must fail the corrected base"
    seed = seeded_int(packet_id, "subcontractors")
    named = [NAMED_SUBCONTRACTORS[(seed + step * 5) % len(NAMED_SUBCONTRACTORS)] for step in range(2 + seed % 2)]
    subcontractors = [
        Subcontractor(name, work, _ceil_to(Decimal(correct_total * (2 + (seed >> step) % 4)) / 100, 10_000))
        for step, (name, work) in enumerate(named)
    ]
    bidder = BIDDERS[spec.bidder_id]
    has_bond = spec.bond_kind != "missing"
    return PacketFacts(
        packet_id=packet_id,
        spec=spec,
        world=world,
        bidder=bidder,
        rulebook=rulebook,
        items=tuple(items),
        sheet_count=-(-len(items) // world.sheet_size),
        figures_cents=figures,
        words_cents=written_total,
        bond_pct=bond_pct,
        bond_cents=bond_cents,
        surety=(spec.surety or bidder.surety) if has_bond else None,
        principal=(spec.principal or bidder.name) if has_bond else None,
        acknowledged=tuple(addendum.number for addendum in solicitation.addenda)
        if spec.acknowledged is None
        else spec.acknowledged,
        license_number=(spec.license_number or bidder.license_number) if spec.license_page else None,
        sbe_pct=(spec.sbe_pct or solicitation.sbe_goal_pct + 1 + seed % 3) if spec.sbe_form else None,
        subcontractors=tuple([*subcontractors, *([spec.unnamed_subcontractor] if spec.unnamed_subcontractor else [])]),
    )
