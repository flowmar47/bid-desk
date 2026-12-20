"""The fictional world: bidders, sureties, licenses and the eight solicitations. Every name is invented."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from bidesk.contracts.packet import Addendum, ScheduleItem, Solicitation
from bidesk.contracts.rules import LicensePeriod, LicenseRecord, SuretySnapshot

GRANITE_LEDGER = "Granite Ledger Surety Company"
BELLHAVEN = "Bellhaven Indemnity Company"
LANTERN_BAY = "Lantern Bay Casualty & Surety Company"
PEMBERTON = "Pemberton Fidelity and Guaranty Company"
STONECROP = "Stonecrop National Surety Inc."
WEXFORD = "Wexford Hollow Insurance Company"
ASHGROVE = "Ashgrove Bonding Company"
MERRIWETHER = "Merriwether Surety Corporation"
HARBOR_CREST = "Harbor Crest Surety Group"

SURETY_SNAPSHOTS = (
    SuretySnapshot(
        effective_from=date(2026, 1, 1),
        names=[ASHGROVE, BELLHAVEN, GRANITE_LEDGER, LANTERN_BAY, PEMBERTON, STONECROP, WEXFORD],
    ),
    SuretySnapshot(
        effective_from=date(2026, 4, 1),
        names=[BELLHAVEN, GRANITE_LEDGER, LANTERN_BAY, MERRIWETHER, PEMBERTON, STONECROP, WEXFORD],
    ),
)


@dataclass(frozen=True)
class Bidder:
    bidder_id: str
    name: str
    license_number: str
    license_class: str
    signer: str
    signer_title: str
    street: str
    city_line: str
    surety: str
    notary: str
    notary_commission: str


def _bidder(
    number: int,
    name: str,
    license_class: str,
    signer: str,
    title: str,
    street: str,
    surety: str,
    notary: str,
) -> Bidder:
    return Bidder(
        bidder_id=f"BDR-{number:02d}",
        name=name,
        license_number=str(1040000 + number * 1373),
        license_class=license_class,
        signer=signer,
        signer_title=title,
        street=street,
        city_line="Quillfield, QF 10417" if number % 3 else "Port Ellery, QF 10452",
        surety=surety,
        notary=notary,
        notary_commission=str(2290000 + number * 211),
    )


BIDDERS: dict[str, Bidder] = {
    bidder.bidder_id: bidder
    for bidder in (
        _bidder(
            1,
            "Ridgeback Civil Constructors LLC",
            "A",
            "Dana Whitfield",
            "Managing Member",
            "4410 Tannery Road",
            GRANITE_LEDGER,
            "R. Okafor",
        ),
        _bidder(
            2,
            "Copperline Underground Inc.",
            "A",
            "Marcus Ellery",
            "President",
            "77 Foundry Lane",
            PEMBERTON,
            "J. Castellanos",
        ),
        _bidder(
            3,
            "Harlan & Voss Paving Co.",
            "A",
            "Lena Voss",
            "Vice President",
            "2900 Quarry Avenue",
            STONECROP,
            "T. Albrecht",
        ),
        _bidder(
            4,
            "Northgate Pipeline Partners LP",
            "A",
            "Owen Sato",
            "General Partner",
            "18 Levee Street",
            BELLHAVEN,
            "M. Duarte",
        ),
        _bidder(
            5, "Quarry Hill Excavation LLC", "A", "Priya Raman", "Member", "615 Gravel Pit Road", WEXFORD, "S. Novak"
        ),
        _bidder(
            6,
            "Ironwood Utility Constructors",
            "A",
            "Gil Haddad",
            "Chief Estimator",
            "1201 Ironwood Way",
            LANTERN_BAY,
            "K. Brennan",
        ),
        _bidder(
            7,
            "Dunmore Earthworks Co.",
            "A",
            "Ruth Calder",
            "President",
            "9 Dunmore Industrial Park",
            GRANITE_LEDGER,
            "A. Mensah",
        ),
        _bidder(
            8,
            "Silverhook Engineering Contractors",
            "A",
            "Theo Marchetti",
            "Principal",
            "340 Silverhook Drive",
            PEMBERTON,
            "L. Fairbanks",
        ),
        _bidder(
            9,
            "Mossrock Paving & Grading Inc.",
            "A",
            "Ines Navarro",
            "President",
            "5280 Basalt Street",
            STONECROP,
            "D. Whitcombe",
        ),
        _bidder(
            10,
            "Calloway Brothers General Engineering",
            "A",
            "Abe Calloway",
            "Partner",
            "61 Calloway Court",
            BELLHAVEN,
            "P. Ostrowski",
        ),
        _bidder(
            11,
            "Fenwick-Dale Contractors Inc.",
            "A",
            "Mira Fenwick",
            "Secretary",
            "1450 Old Mill Road",
            WEXFORD,
            "H. Ibarra",
        ),
        _bidder(
            12, "Westbrook Flatwork Inc.", "A", "Cole Westbrook", "Owner", "88 Slab Street", LANTERN_BAY, "N. Yilmaz"
        ),
        _bidder(
            13,
            "Tamarind Heavy Civil LLC",
            "A",
            "Jonah Pell",
            "Operations Manager",
            "700 Tamarind Avenue",
            GRANITE_LEDGER,
            "E. Sorensen",
        ),
        _bidder(
            14,
            "Brackenridge Pipe & Utility Co.",
            "C-34",
            "Vera Lindqvist",
            "President",
            "23 Conduit Row",
            PEMBERTON,
            "B. Achebe",
        ),
        _bidder(
            15, "Lowfield Grading Company", "C-12", "Hector Ruiz", "Owner", "4 Lowfield Spur", ASHGROVE, "C. Delacroix"
        ),
        _bidder(
            16,
            "Osprey Ridge Constructors Inc.",
            "A",
            "Nadia Brook",
            "President",
            "3131 Osprey Ridge Road",
            STONECROP,
            "G. Whitlow",
        ),
        _bidder(
            20, "Bluefern Electric Co.", "C-10", "Sam Okonjo", "President", "17 Filament Way", BELLHAVEN, "R. Kowalczyk"
        ),
        _bidder(
            21,
            "Thornbury Traffic Systems LLC",
            "C-10",
            "Ada Thornbury",
            "Managing Member",
            "905 Signal Hill Road",
            WEXFORD,
            "F. Mbeki",
        ),
        _bidder(
            22,
            "Voltaic Signal & Lighting Inc.",
            "C-10",
            "Ravi Mehta",
            "Vice President",
            "260 Ampere Street",
            GRANITE_LEDGER,
            "O. Lindgren",
        ),
        _bidder(
            23,
            "Redwing Electrical Contractors",
            "C-10",
            "Paula Redwing",
            "Owner",
            "1188 Redwing Lane",
            STONECROP,
            "W. Achterberg",
        ),
        _bidder(
            24,
            "Sablewood Electric Company",
            "C-10",
            "Ike Sable",
            "President",
            "42 Sablewood Terrace",
            LANTERN_BAY,
            "Y. Haddad",
        ),
        _bidder(
            25,
            "Halvorsen Signal Works Inc.",
            "C-10",
            "Kari Halvorsen",
            "President",
            "3 Halvorsen Plaza",
            PEMBERTON,
            "U. Ferreira",
        ),
        _bidder(
            26,
            "Penrose Electric & Controls LLC",
            "C-10",
            "Malik Penrose",
            "Member",
            "510 Relay Road",
            BELLHAVEN,
            "Z. Kaminski",
        ),
        _bidder(
            30,
            "Aldergate Building Company",
            "B",
            "Hannah Alder",
            "President",
            "12 Aldergate Square",
            WEXFORD,
            "R. Okafor",
        ),
        _bidder(
            31,
            "Marrow Creek Builders Inc.",
            "B",
            "Tobias Marrow",
            "Vice President",
            "8800 Creekside Drive",
            GRANITE_LEDGER,
            "J. Castellanos",
        ),
        _bidder(
            32,
            "Bramblewood Construction Group",
            "B",
            "Elise Bramble",
            "Chief Executive",
            "71 Bramblewood Lane",
            STONECROP,
            "T. Albrecht",
        ),
        _bidder(
            33,
            "Kingsfold General Contractors",
            "B",
            "Desmond King",
            "President",
            "400 Kingsfold Road",
            LANTERN_BAY,
            "M. Duarte",
        ),
        _bidder(
            34, "Hollis & Pike Builders LLC", "B", "June Hollis", "Member", "26 Pike Street", PEMBERTON, "S. Novak"
        ),
        _bidder(
            35,
            "Cobblestone Construction Inc.",
            "B",
            "Victor Amsel",
            "President",
            "1900 Cobblestone Way",
            BELLHAVEN,
            "K. Brennan",
        ),
        _bidder(36, "Juniper Row Builders", "B", "Celia Juniper", "Owner", "55 Juniper Row", MERRIWETHER, "A. Mensah"),
        _bidder(
            37,
            "Easterly Construction Co.",
            "B",
            "Frank Easterly",
            "President",
            "630 Easterly Avenue",
            WEXFORD,
            "L. Fairbanks",
        ),
        _bidder(
            40,
            "Saltmarsh Roofing & Sheet Metal",
            "C-39",
            "Greta Salt",
            "Owner",
            "14 Tidewater Road",
            GRANITE_LEDGER,
            "D. Whitcombe",
        ),
        _bidder(
            41,
            "Pinecrest Roofing Inc.",
            "C-39",
            "Arlo Pine",
            "President",
            "2222 Pinecrest Boulevard",
            STONECROP,
            "P. Ostrowski",
        ),
        _bidder(
            42,
            "Slatehouse Roofing Company",
            "C-39",
            "Bea Slater",
            "Vice President",
            "80 Slatehouse Lane",
            LANTERN_BAY,
            "H. Ibarra",
        ),
        _bidder(
            43,
            "Overcast Roof Systems LLC",
            "C-39",
            "Nils Overgaard",
            "Member",
            "301 Overcast Road",
            PEMBERTON,
            "N. Yilmaz",
        ),
        _bidder(
            44,
            "Highgable Roofing Co.",
            "C-39",
            "Rosa Gable",
            "President",
            "19 Highgable Street",
            BELLHAVEN,
            "E. Sorensen",
        ),
        _bidder(
            45,
            "Weatherline Roofing Inc.",
            "C-39",
            "Quinn Weathers",
            "Estimator",
            "1010 Weatherline Way",
            WEXFORD,
            "B. Achebe",
        ),
        _bidder(
            46,
            "Tarnhill Roofing & Waterproofing",
            "C-39",
            "Ezra Tarn",
            "Owner",
            "77 Tarnhill Road",
            GRANITE_LEDGER,
            "C. Delacroix",
        ),
        _bidder(
            50,
            "Kestrel Mechanical Services Inc.",
            "C-20",
            "Iris Kestrel",
            "President",
            "600 Kestrel Court",
            STONECROP,
            "G. Whitlow",
        ),
        _bidder(
            51,
            "Larkspur Air & Heating LLC",
            "C-20",
            "Omar Larkin",
            "Member",
            "45 Larkspur Lane",
            LANTERN_BAY,
            "R. Kowalczyk",
        ),
        _bidder(
            52,
            "Cindervale Mechanical Inc.",
            "C-20",
            "Tess Cinder",
            "Vice President",
            "3300 Cindervale Road",
            PEMBERTON,
            "F. Mbeki",
        ),
        _bidder(
            53,
            "Gusthaven Climate Systems Co.",
            "C-20",
            "Leo Gust",
            "President",
            "12 Gusthaven Way",
            BELLHAVEN,
            "O. Lindgren",
        ),
        _bidder(
            54,
            "Ashby Comfort Systems Inc.",
            "C-20",
            "Wren Ashby",
            "Owner",
            "908 Ashby Avenue",
            WEXFORD,
            "W. Achterberg",
        ),
        _bidder(
            55,
            "Frostline Refrigeration Co.",
            "C-38",
            "Boris Frost",
            "President",
            "2 Coldstream Drive",
            GRANITE_LEDGER,
            "Y. Haddad",
        ),
        _bidder(
            56,
            "Brightwater HVAC Inc.",
            "C-20",
            "Sasha Bright",
            "Chief Estimator",
            "715 Brightwater Street",
            STONECROP,
            "U. Ferreira",
        ),
        _bidder(
            57,
            "Oriel Mechanical Contractors",
            "C-20",
            "Felix Oriel",
            "Principal",
            "28 Oriel Place",
            LANTERN_BAY,
            "Z. Kaminski",
        ),
    )
}

EXPIRED_THEN_RENEWED_BIDDER = "BDR-13"


def license_records() -> list[LicenseRecord]:
    records: list[LicenseRecord] = []
    for bidder in sorted(BIDDERS.values(), key=lambda entry: entry.bidder_id):
        if bidder.bidder_id == EXPIRED_THEN_RENEWED_BIDDER:
            periods = [
                LicensePeriod(start=date(2024, 5, 2), end=date(2026, 5, 1), status="ACTIVE"),
                LicensePeriod(start=date(2026, 5, 2), end=date(2026, 5, 7), status="EXPIRED"),
                LicensePeriod(start=date(2026, 5, 8), end=date(2028, 5, 7), status="ACTIVE"),
            ]
        else:
            periods = [LicensePeriod(start=date(2024, 7, 1), end=date(2028, 6, 30), status="ACTIVE")]
        records.append(
            LicenseRecord(
                license_number=bidder.license_number,
                holder_name=bidder.name,
                license_class=bidder.license_class,
                periods=periods,
            )
        )
    return records


@dataclass(frozen=True)
class SolicitationWorld:
    solicitation: Solicitation
    split: str
    engineers_estimate_cents: dict[str, int]
    sheet_size: int = 7


def _items(rows: list[tuple[str, str, str, str, int, int | None]]) -> tuple[list[ScheduleItem], dict[str, int]]:
    items = [
        ScheduleItem(item_no=no, description=desc, unit=unit, quantity=Decimal(qty), added_by_addendum=addendum)
        for no, desc, unit, qty, _, addendum in rows
    ]
    return items, {no: estimate for no, _, _, _, estimate, _ in rows}


def _world(
    solicitation_id: str,
    title: str,
    split: str,
    opening: str,
    license_class: str,
    sbe_goal: str,
    addenda: list[Addendum],
    rows: list[tuple[str, str, str, str, int, int | None]],
) -> SolicitationWorld:
    items, estimates = _items(rows)
    return SolicitationWorld(
        solicitation=Solicitation(
            solicitation_id=solicitation_id,
            title=title,
            bid_opening=datetime.fromisoformat(opening),
            addenda=addenda,
            schedule=items,
            sbe_goal_pct=Decimal(sbe_goal),
            license_class=license_class,
            validity_days_required=90,
        ),
        split=split,
        engineers_estimate_cents=estimates,
    )


WORLDS: dict[str, SolicitationWorld] = {
    world.solicitation.solicitation_id: world
    for world in (
        _world(
            "Q-2026-003",
            "Street Resurfacing Program 2026",
            "dev",
            "2026-02-10T14:00:00-08:00",
            "A",
            "12",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 1, 27),
                    price_affecting=False,
                    summary="Clarifies the work-hour restrictions on arterial streets.",
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 2, 2),
                    price_affecting=True,
                    summary="Adds bid item 13 for asphalt base repair at failed sections.",
                    adds_items=["13"],
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 8500000, None),
                ("2", "Traffic control", "LS", "1", 6200000, None),
                ("3", "Cold plane asphalt pavement, 2-inch", "SY", "48500", 310, None),
                ("4", "Asphalt concrete overlay, Type B, 2-inch", "TON", "5950", 11800, None),
                ("5", "Full-depth pavement repair", "SY", "2150", 6400, None),
                ("6", "Crack sealing", "LF", "18400", 185, None),
                ("7", "Adjust manhole frame to grade", "EA", "46", 78000, None),
                ("8", "Adjust water valve box to grade", "EA", "38", 41000, None),
                ("9", "Thermoplastic striping, 4-inch", "LF", "31200", 95, None),
                ("10", "Thermoplastic crosswalk markings", "SF", "6400", 640, None),
                ("11", "Raised pavement markers", "EA", "1150", 725, None),
                ("12", "Replace traffic loop detector", "EA", "24", 135000, None),
                ("13", "Asphalt concrete base repair, 6-inch", "TON", "312.5", 14237, 2),
            ],
        ),
        _world(
            "Q-2026-006",
            "Traffic Signal Modernization, Corridor 5",
            "test",
            "2026-02-24T14:00:00-08:00",
            "C-10",
            "10",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 2, 9),
                    price_affecting=True,
                    summary="Revises the controller cabinet specification to Type 332 with battery backup.",
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 2, 13),
                    price_affecting=False,
                    summary="Answers bidder questions on the pre-bid walk and corrects a sheet reference.",
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 4800000, None),
                ("2", "Traffic control", "LS", "1", 5500000, None),
                ("3", "Remove existing signal equipment", "LS", "1", 3600000, None),
                ("4", "Signal pole with mast arm, 40-foot", "EA", "12", 2450000, None),
                ("5", "Pedestrian push-button pole", "EA", "16", 285000, None),
                ("6", "Traffic signal controller cabinet, Type 332", "EA", "4", 3850000, None),
                ("7", "Video detection system", "EA", "4", 2140000, None),
                ("8", "Conduit, 3-inch PVC, trenched", "LF", "2800", 4200, None),
                ("9", "Pull box, No. 6", "EA", "36", 115000, None),
                ("10", "Signal cable, 12-conductor", "LF", "6400", 680, None),
                ("11", "LED signal head, 3-section", "EA", "44", 148000, None),
                ("12", "Accessible pedestrian signal", "EA", "16", 192000, None),
                ("13", "Emergency vehicle preemption system", "EA", "4", 975000, None),
                ("14", "Fiber optic interconnect cable", "LF", "5200", 1150, None),
            ],
        ),
        _world(
            "Q-2026-009",
            "Water Main Replacement, Elm Street",
            "test",
            "2026-03-01T14:00:00-08:00",
            "A",
            "12",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 2, 12),
                    price_affecting=True,
                    summary="Adds bid items 17 and 18 for hydrant laterals and air release valves.",
                    adds_items=["17", "18"],
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 2, 19),
                    price_affecting=False,
                    summary="Extends the question deadline and clarifies the traffic control plan sheet.",
                ),
                Addendum(
                    number=3,
                    issued=date(2026, 2, 24),
                    price_affecting=False,
                    summary="Publishes the pre-bid meeting sign-in sheet.",
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 12000000, None),
                ("2", "Traffic control", "LS", "1", 9500000, None),
                ("3", "8-inch ductile iron water main", "LF", "3400", 21000, None),
                ("4", "12-inch ductile iron water main", "LF", "2150", 28500, None),
                ("5", "8-inch gate valve", "EA", "18", 340000, None),
                ("6", "12-inch butterfly valve", "EA", "8", 690000, None),
                ("7", "Fire hydrant assembly", "EA", "14", 820000, None),
                ("8", "Water service reconnection, 1-inch", "EA", "96", 235000, None),
                ("9", "Water service reconnection, 2-inch", "EA", "12", 460000, None),
                ("10", "Connection to existing main", "EA", "9", 780000, None),
                ("11", "Abandon existing water main", "LF", "5550", 950, None),
                ("12", "Trench rock excavation", "CY", "640", 18500, None),
                ("13", "Imported trench backfill", "TON", "4800", 3800, None),
                ("14", "Asphalt trench patch", "SY", "6300", 6800, None),
                ("15", "Temporary water system", "LS", "1", 6400000, None),
                ("16", "Disinfection and testing", "LS", "1", 2800000, None),
                ("17", "6-inch ductile iron hydrant lateral", "LF", "420", 16500, 1),
                ("18", "Air release valve assembly", "EA", "6", 520000, 1),
            ],
        ),
        _world(
            "Q-2026-014",
            "Storm Drain Rehabilitation Phase 2",
            "test",
            "2026-04-14T14:00:00-07:00",
            "A",
            "10",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 3, 24),
                    price_affecting=False,
                    summary="Corrects the pre-bid meeting room number and restates the question deadline.",
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 3, 31),
                    price_affecting=True,
                    summary="Revises the cured-in-place pipe resin specification and minimum wall thickness.",
                ),
                Addendum(
                    number=3,
                    issued=date(2026, 4, 3),
                    price_affecting=True,
                    summary="Adds bid items 19 and 20 for outfall headwall repair and riprap.",
                    adds_items=["19", "20"],
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 11000000, None),
                ("2", "Traffic control", "LS", "1", 8400000, None),
                ("3", "Bypass pumping", "LS", "1", 7200000, None),
                ("4", "CCTV inspection, pre- and post-construction", "LF", "9800", 340, None),
                ("5", "Cured-in-place pipe lining, 12-inch", "LF", "3600", 11800, None),
                ("6", "Cured-in-place pipe lining, 18-inch", "LF", "2450", 16400, None),
                ("7", "Cured-in-place pipe lining, 24-inch", "LF", "1250", 21200, None),
                ("8", "Reinstate lateral connection", "EA", "64", 64000, None),
                ("9", "Remove and replace 18-inch RCP, Class III", "LF", "380", 39500, None),
                ("10", "Remove and replace 24-inch RCP, Class III", "LF", "210", 46500, None),
                ("11", "Manhole rehabilitation, cementitious lining", "VF", "420", 31000, None),
                ("12", "Replace catch basin, Type C", "EA", "12", 680000, None),
                ("13", "Point repair, open cut", "EA", "18", 490000, None),
                ("14", "Root and grease removal", "LF", "4200", 475, None),
                ("15", "Trench resurfacing", "SY", "1150", 7200, None),
                ("16", "Erosion and sediment control", "LS", "1", 1850000, None),
                ("17", "Storm drain cleaning, heavy", "LF", "2600", 620, None),
                ("18", "Construction surveying", "LS", "1", 2200000, None),
                ("19", "Outfall headwall repair", "EA", "2", 1850000, 3),
                ("20", "Riprap outlet protection", "TON", "140", 16500, 3),
            ],
        ),
        _world(
            "Q-2026-019",
            "Park Restroom Building, Fernhill Park",
            "dev",
            "2026-04-21T14:00:00-07:00",
            "B",
            "8",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 4, 7),
                    price_affecting=False,
                    summary="Clarifies the hours the park parking lot is available for staging.",
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 2800000, None),
                ("2", "Site demolition", "LS", "1", 1950000, None),
                ("3", "Concrete foundation and slab", "CY", "64", 115000, None),
                ("4", "CMU walls, split-face", "SF", "2240", 4600, None),
                ("5", "Standing-seam metal roof", "SF", "1180", 3100, None),
                ("6", "Plumbing fixtures, vandal-resistant", "EA", "14", 265000, None),
                ("7", "Electrical and lighting", "LS", "1", 4800000, None),
                ("8", "Accessible path of travel, concrete", "SF", "3100", 1450, None),
                ("9", "Sanitary sewer lateral", "LF", "180", 16500, None),
                ("10", "Toilet partitions and accessories", "LS", "1", 2250000, None),
            ],
        ),
        _world(
            "Q-2026-022",
            "ADA Curb Ramps, Citywide Group 3",
            "test",
            "2026-05-05T14:00:00-07:00",
            "A",
            "12",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 4, 20),
                    price_affecting=False,
                    summary="Clarifies that ramp locations may be sequenced by the contractor.",
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 4, 24),
                    price_affecting=True,
                    summary="Adds bid item 10 for retaining curb at sloped ramps.",
                    adds_items=["10"],
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 2200000, None),
                ("2", "Traffic control", "LS", "1", 2600000, None),
                ("3", "Remove concrete curb ramp", "EA", "48", 72000, None),
                ("4", "Construct concrete curb ramp, Case A", "EA", "30", 385000, None),
                ("5", "Construct concrete curb ramp, Case C", "EA", "18", 460000, None),
                ("6", "Detectable warning surface", "SF", "760", 3800, None),
                ("7", "Remove and replace curb and gutter", "LF", "1120", 5800, None),
                ("8", "Asphalt patch at gutter lip", "SY", "410", 9500, None),
                ("9", "Relocate pedestrian push button", "EA", "12", 245000, None),
                ("10", "Retaining curb at sloped ramp", "LF", "260", 8600, 2),
            ],
        ),
        _world(
            "Q-2026-027",
            "Library Roof Replacement, Central Library",
            "dev",
            "2026-05-12T14:00:00-07:00",
            "C-39",
            "8",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 4, 28),
                    price_affecting=True,
                    summary="Increases the required insulation R-value and revises the tapered layout.",
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 5, 1),
                    price_affecting=False,
                    summary="Clarifies the library's operating hours during construction.",
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 2400000, None),
                ("2", "Remove existing built-up roofing", "SF", "18600", 320, None),
                ("3", "Roof deck repair", "SF", "2400", 1400, None),
                ("4", "Tapered polyiso insulation", "SF", "18600", 540, None),
                ("5", "Modified bitumen roofing system", "SF", "18600", 980, None),
                ("6", "Sheet metal flashing and coping", "LF", "1240", 3800, None),
                ("7", "Roof drain replacement", "EA", "14", 165000, None),
                ("8", "Skylight curb reflashing", "EA", "6", 230000, None),
                ("9", "Fall protection anchors", "EA", "22", 89000, None),
                ("10", "Rooftop equipment curb adjustments", "EA", "9", 145000, None),
                ("11", "Temporary weather protection", "LS", "1", 1600000, None),
            ],
        ),
        _world(
            "Q-2026-031",
            "Fire Station 4 HVAC Replacement",
            "test",
            "2026-06-02T14:00:00-07:00",
            "C-20",
            "9",
            [
                Addendum(
                    number=1,
                    issued=date(2026, 5, 15),
                    price_affecting=False,
                    summary="Clarifies station access while crews remain on duty.",
                ),
                Addendum(
                    number=2,
                    issued=date(2026, 5, 22),
                    price_affecting=True,
                    summary="Adds bid item 14 for a dedicated outdoor air unit.",
                    adds_items=["14"],
                ),
            ],
            [
                ("1", "Mobilization", "LS", "1", 2600000, None),
                ("2", "Demolition of existing HVAC equipment", "LS", "1", 3400000, None),
                ("3", "Rooftop unit, 15-ton, gas/electric", "EA", "2", 4850000, None),
                ("4", "Rooftop unit, 7.5-ton, gas/electric", "EA", "2", 2980000, None),
                ("5", "Apparatus bay exhaust system", "LS", "1", 6800000, None),
                ("6", "Ductless split system, 2-ton", "EA", "4", 840000, None),
                ("7", "Galvanized ductwork", "LB", "6800", 1450, None),
                ("8", "Duct insulation", "SF", "4200", 680, None),
                ("9", "Building automation controls", "LS", "1", 5200000, None),
                ("10", "Roof curb adapters", "EA", "4", 315000, None),
                ("11", "Gas piping", "LF", "240", 7200, None),
                ("12", "Testing, adjusting and balancing", "LS", "1", 1450000, None),
                ("13", "Crane and rigging", "LS", "1", 1200000, None),
                ("14", "Dedicated outdoor air unit", "EA", "1", 4100000, 2),
            ],
        ),
    )
}
