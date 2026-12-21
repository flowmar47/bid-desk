"""Post-test analysis: recomputes, from the recordings, labels and packets, the mechanical facts behind the published
test-split numbers and renders them as evals/results/post-test-analysis.md.

It replays recordings through the same harness functions `bidesk eval` uses and grades with the same graders. It
writes no published number: results.json, the baseline and every generated report stay as `bidesk eval` and
`bidesk report` left them. `--check` writes nothing and exits 1 when the committed file differs from a fresh render.
"""

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

from bidesk.cli import find_repo_root
from bidesk.contracts.evals import ErrorExample, Labels, Split
from bidesk.contracts.extraction import Citation, Extraction, TextField
from bidesk.contracts.labels import GoldField, PacketLabel
from bidesk.contracts.packet import Packet, ScheduleItem
from bidesk.contracts.results import CallRecord, PacketOperating, Worksheet
from bidesk.core.assembly import assemble_worksheet
from bidesk.core.citations import (
    cited_lines,
    has_unverified_evidence,
    normalize_whitespace,
    unverified_qualifications,
    verify_citations,
)
from bidesk.core.pipeline import _context
from bidesk.core.prompts import PROMPT_VERSIONS
from bidesk.core.providers.recording import RecordingStore
from bidesk.core.rules import PacketEvaluation, classify_receipts, evaluate_packet
from bidesk.evals.configs import RECORDINGS_PATH, EvalConfigFile, EvalSources, load_eval_configs, open_sources
from bidesk.evals.graders import grade_stability
from bidesk.evals.graders.fields import FIELD_GROUPS, FieldPair, field_matches, field_pairs
from bidesk.evals.graders.operating import CLI_TURNS_ONE_GENERATION
from bidesk.evals.graders.outcomes import GRADED_STATUSES, grade_outcomes
from bidesk.evals.graders.population import GradedPacket, graded_packets
from bidesk.evals.labels import load_labels
from bidesk.evals.report import FICTIONAL_BANNER
from bidesk.evals.results import RESULTS_PATH, STABILITY_CONFIG_IDS, Results, SplitResult, load_results
from bidesk.evals.run import SplitReview, _review_split, _review_subset
from bidesk.evals.stats import Tally, percentile

ANALYSIS_PATH = Path("evals") / "results" / "post-test-analysis.md"
COMMAND = "uv run python -m bidesk.evals.posttest"
PHRASE_BANK_PATH = Path("synth") / "phrase_bank.yaml"
GRADED_MODEL_CONFIG_IDS = ("C0", "C1", "C2", "C3")
REPLAY_CONFIG_IDS = ("C4", "A1")
ITEMIZED_ERROR_LIMIT = 5
FIELD_EXACT_ROWS: tuple[tuple[str, Split], ...] = (
    ("C0", "test"),
    ("C1", "test"),
    ("C2", "test"),
    ("C3", "test"),
    ("C2", "dev"),
)
MISMATCH_ROWS: tuple[tuple[str, Split], ...] = (("C2", "test"), ("C3", "test"), ("C2", "dev"))
TIMING_ROWS: tuple[tuple[str, Split], ...] = (("C2", "dev"), ("C2", "test"), ("C3", "dev"), ("C3", "test"))
QUANTITY_COLUMN = "quantity"

MismatchClass = Literal["unit after quantity", "printed label before value", "clause after value", "anything else"]
MISMATCH_CLASSES: tuple[MismatchClass, ...] = (
    "unit after quantity",
    "printed label before value",
    "clause after value",
    "anything else",
)


@dataclass
class Replays:
    """Every replay the analysis reads, each run once. No model is called: replay is strict and offline."""

    root: Path
    sources: EvalSources
    labels: Labels
    configs: EvalConfigFile
    store: RecordingStore
    results: Results
    reviews: dict[tuple[str, Split], SplitReview] = field(default_factory=dict)

    @classmethod
    def open(cls, root: Path) -> "Replays":
        return cls(
            root=root,
            sources=open_sources(root),
            labels=load_labels(root),
            configs=load_eval_configs(root),
            store=RecordingStore(root / RECORDINGS_PATH),
            results=load_results(root / RESULTS_PATH),
        )

    def review(self, config_id: str, split: Split) -> SplitReview:
        if (config_id, split) not in self.reviews:
            entry = self.configs.find(config_id)
            if entry is None:
                raise ValueError(f"{config_id} is not in evals/configs.yaml")
            review = _review_split(entry, split, self.sources, self.store)
            if review.missing_keys:
                raise ValueError(f"{config_id} {split}: {len(review.missing_keys)} recordings missing or stale")
            self.reviews[(config_id, split)] = review
        return self.reviews[(config_id, split)]

    def graded(self, config_id: str, split: Split) -> list[GradedPacket]:
        return graded_packets(self.review(config_id, split).worksheets, self.labels)

    def reviewed(self, config_id: str, split: Split) -> list[GradedPacket]:
        return [packet for packet in self.graded(config_id, split) if packet.status == "REVIEWED"]

    def published(self, config_id: str, split: Split) -> SplitResult:
        entry = self.results.split_result(config_id, split)
        if entry is None:
            raise ValueError(f"results.json has no graded {split} row for {config_id}")
        return entry


# Formatting


def _cell(text: str | None) -> str:
    """Verbatim packet text inside a table cell: quoted, whitespace collapsed, pipes escaped."""
    if text is None:
        return "none"
    return "'" + normalize_whitespace(text).replace("|", "\\|") + "'"


def _count(num: int, den: int) -> str:
    return f"{num}/{den}"


def _milliseconds(value: float | None) -> str:
    """The same rounding results.md uses, so a figure printed in both reads the same."""
    return "n/a" if value is None else f"{value:,.0f}"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return [*lines, ""]


def _section(title: str, statement: str, body: list[str]) -> list[str]:
    return [f"## {title}", "", statement, "", *body]


# 1 and 4: rule outcomes against the labels


def rule_errors(replays: Replays, config_id: str, split: Split) -> list[ErrorExample]:
    """Every labeled (packet, rule) pair the config got wrong, from the outcome grader itself."""
    return grade_outcomes(replays.graded(config_id, split)).errors


def _produced_subjects(packet: GradedPacket, rule_id: str) -> list[str]:
    return sorted({result.subject for result in packet.results if result.rule_id == rule_id and result.subject})


def _error_row(replays: Replays, config_id: str, error: ErrorExample) -> list[str]:
    packet = next(item for item in replays.graded(config_id, "test") if item.label.packet_id == error.packet_id)
    expected = packet.label.expected_by_rule[error.rule_id]
    return [
        config_id,
        error.packet_id,
        error.rule_id,
        f"{error.expected} [{', '.join(error.expected_reason_codes)}]",
        ", ".join(expected.subjects) or "none",
        f"{error.predicted or 'no result'} [{', '.join(error.predicted_reason_codes)}]",
        ", ".join(_produced_subjects(packet, error.rule_id)) or "none",
    ]


def rule_error_section(replays: Replays) -> list[str]:
    config_ids = (*GRADED_MODEL_CONFIG_IDS, *REPLAY_CONFIG_IDS)
    errors = {config_id: rule_errors(replays, config_id, "test") for config_id in config_ids}
    rule_ids = sorted({rule_id for packet in replays.labels.packets.values() for rule_id in packet.expected_by_rule})
    count_rows = [
        [rule_id, *(str(sum(error.rule_id == rule_id for error in errors[config_id])) for config_id in config_ids)]
        for rule_id in rule_ids
    ]
    totals = []
    for config_id in config_ids:
        accuracy = replays.published(config_id, "test").metrics["rule_outcome_accuracy"]
        totals.append(f"{len(errors[config_id])} of {accuracy.den}")
    count_rows.append(["All rules", *totals])
    itemized = [
        _error_row(replays, config_id, error)
        for config_id in config_ids
        if len(errors[config_id]) <= ITEMIZED_ERROR_LIMIT
        for error in sorted(errors[config_id], key=lambda item: (item.packet_id, item.rule_id))
    ]
    quiet = [config_id for config_id in config_ids if not errors[config_id]]
    body = [
        *_table(["Rule", *config_ids], count_rows),
        f"Every disagreement, for each config with {ITEMIZED_ERROR_LIMIT} or fewer, with the label's subjects and the "
        "subjects the rules produced:",
        "",
        *_table(
            ["Config", "Packet", "Rule", "Expected [reasons]", "Expected subjects", "Produced [reasons]", "Subjects"],
            itemized,
        ),
        f"Configs with no disagreement: {', '.join(quiet) or 'none'}.",
        "",
    ]
    return _section(
        "1. Rule outcomes that differ from the label, test split",
        "Labeled (packet, rule) pairs where a config's aggregate outcome differs from the label, counted per rule. "
        "The denominator is every labeled pair on the reviewed test packets; the totals tie to rule outcome accuracy "
        "in results.json.",
        body,
    )


def material_pairs_by_packet(packets: list[GradedPacket]) -> dict[str, int]:
    """Labeled MATERIAL_DEFECT pairs per packet, over the packets material recall counts."""
    counted = [packet for packet in packets if packet.status in GRADED_STATUSES or packet.status == "FAILED_MODEL"]
    pairs = {
        packet.label.packet_id: sum(
            expected.outcome == "MATERIAL_DEFECT" for expected in packet.label.expected_by_rule.values()
        )
        for packet in counted
    }
    return {packet_id: count for packet_id, count in pairs.items() if count}


def recall_section(replays: Replays) -> list[str]:
    baseline_packets = replays.graded(GRADED_MODEL_CONFIG_IDS[0], "test")
    material = material_pairs_by_packet(baseline_packets)
    reviewed = sum(packet.status in GRADED_STATUSES for packet in baseline_packets)
    sharing = sum(count for count in material.values() if count > 1)
    summary_rows: list[list[str]] = []
    miss_rows: list[list[str]] = []
    pass_rows: list[list[str]] = []
    for config_id in GRADED_MODEL_CONFIG_IDS:
        packets = replays.graded(config_id, "test")
        grades = grade_outcomes(packets)
        misses = [error for error in grades.errors if error.expected == "MATERIAL_DEFECT"]
        pass_elsewhere = [
            error for error in grades.errors if error.predicted == "PASS" and error.expected != "MATERIAL_DEFECT"
        ]
        produced: dict[str, int] = {}
        for miss in misses:
            produced[miss.predicted or "no result"] = produced.get(miss.predicted or "no result", 0) + 1
        summary_rows.append(
            [
                config_id,
                _count(grades.material_recall.num, grades.material_recall.den),
                str(len(misses)),
                str(sum(miss.predicted == "PASS" for miss in misses)),
                ", ".join(f"{outcome} {count}" for outcome, count in sorted(produced.items())) or "none",
                str(len(pass_elsewhere)),
            ]
        )
        pass_rows += [
            [
                config_id,
                error.packet_id,
                error.rule_id,
                f"{error.expected} [{', '.join(error.expected_reason_codes)}]",
                f"PASS [{', '.join(error.predicted_reason_codes)}]",
            ]
            for error in sorted(pass_elsewhere, key=lambda item: (item.packet_id, item.rule_id))
        ]
        miss_rows += [
            [
                config_id,
                miss.packet_id,
                miss.rule_id,
                ", ".join(miss.expected_reason_codes),
                f"{miss.predicted or 'no result'} [{', '.join(miss.predicted_reason_codes)}]",
            ]
            for miss in sorted(misses, key=lambda item: (item.packet_id, item.rule_id))
        ]
    body = [
        f"The {sum(material.values())} labeled material pairs sit on {len(material)} of the {reviewed} reviewed "
        f"packets, and {sharing} of them share a packet with another material pair, so the pairs are not independent "
        "trials. The rule-of-three bound in results.json treats them as if they were.",
        "",
        *_table(
            [
                "Config",
                "Material recall",
                "Misses",
                "Misses produced as PASS",
                "Misses by produced outcome",
                "PASS on a pair with any other non-PASS label",
            ],
            summary_rows,
        ),
        *_table(["Config", "Packet", "Rule", "Expected reasons", "Produced [reasons]"], miss_rows),
        "PASS where the label is neither PASS nor MATERIAL_DEFECT, any rule. R12 passes when no qualification is "
        "extracted, so a packet whose qualifications are all missed lands here, not among the material misses:",
        "",
        *_table(["Config", "Packet", "Rule", "Expected [reasons]", "Produced [reasons]"], pass_rows),
    ]
    return _section(
        "4. Recall misses on material defects, test split",
        "Every labeled MATERIAL_DEFECT pair a config did not mark MATERIAL_DEFECT, with what it produced instead. "
        "The denominator is the labeled material pairs on the reviewed packets.",
        body,
    )


# 2 and 3: field exact match


@dataclass(frozen=True)
class PacketPairs:
    label: PacketLabel
    packet: Packet
    pairs: list[FieldPair]


def packet_field_pairs(replays: Replays, config_id: str, split: Split) -> list[PacketPairs]:
    """The field pairs grade_extraction scores: reviewed packets, every citation re-checked against the packet."""
    paired = []
    for graded in replays.reviewed(config_id, split):
        if graded.extraction is None:
            continue
        packet = replays.sources.packet(graded.label.packet_id)
        checked = verify_citations(graded.extraction, packet, enabled=True)
        paired.append(PacketPairs(label=graded.label, packet=packet, pairs=field_pairs(graded.label.facts, checked)))
    return paired


def _field_exact_table(paired: list[PacketPairs]) -> list[str]:
    columns = [*FIELD_GROUPS, QUANTITY_COLUMN, "all fields"]
    layouts = sorted({item.label.layout for item in paired})
    tallies = {(layout, column): Tally() for layout in [*layouts, "all"] for column in columns}
    packet_counts = {layout: sum(item.label.layout == layout for item in paired) for layout in layouts}
    for item in paired:
        for pair in item.pairs:
            matched = field_matches(pair)
            keys = [pair.group, "all fields", *([QUANTITY_COLUMN] if pair.part == QUANTITY_COLUMN else [])]
            for layout in (item.label.layout, "all"):
                for column in keys:
                    tallies[(layout, column)].add(matched)
    rows = [
        [
            f"{layout} ({packet_counts[layout]} packets)" if layout != "all" else f"all ({len(paired)} packets)",
            *(_count(tallies[(layout, column)].num, tallies[(layout, column)].den) for column in columns),
        ]
        for layout in [*layouts, "all"]
    ]
    return _table(["Layout", *columns], rows)


def _layout_example_rows(replays: Replays) -> list[list[str]]:
    """The first line-item row printed in the first packet of each layout, verbatim."""
    rows = []
    for layout in sorted({label.layout for label in replays.labels.packets.values()}):
        label = next(
            item
            for _, item in sorted(replays.labels.packets.items())
            if item.layout == layout and item.twin_of is None and item.facts.line_items
        )
        splits = sorted({item.split for item in replays.labels.packets.values() if item.layout == layout})
        line = _gold_line_text(label.facts.line_items[0].quantity, replays.sources.packet(label.packet_id))
        rows.append([layout, ", ".join(splits), label.packet_id, _cell(line)])
    return rows


def field_exact_section(replays: Replays) -> list[str]:
    body = [
        "Layouts come from each packet's label. One printed line-item row per layout:",
        "",
        *_table(["Layout", "Splits", "Packet", "First line-item row"], _layout_example_rows(replays)),
        "The quantity column is the line-item quantity part alone; it is also counted inside line_items.",
        "",
    ]
    for config_id, split in FIELD_EXACT_ROWS:
        paired = packet_field_pairs(replays, config_id, split)
        body += [f"{config_id}, {split} split:", "", *_field_exact_table(paired)]
        unpaired: dict[str, int] = {}
        for item in paired:
            count = sum(pair.gold is None for pair in item.pairs)
            if count:
                unpaired[item.label.packet_id] = count
        if unpaired:
            body += [
                f"{sum(unpaired.values())} of these pairs have no label partner, so they count as mismatches and "
                "enlarge the denominator: "
                + ", ".join(f"{packet_id} {count}" for packet_id, count in sorted(unpaired.items()))
                + ". Line items pair by item_no, and these rows carry an item_no the label does not have.",
                "",
            ]
    return _section(
        "2. Field exact match by line-item layout and field family",
        "Matched over graded field pairs, per layout and family. The bottom-right cell of each table equals "
        "field_exact in results.json for that config and split.",
        body,
    )


def mismatch_class(gold_value: str | None, extracted: TextField | None, units: frozenset[str]) -> MismatchClass:
    """How a mismatched field differs from its label, after whitespace normalisation.

    unit after quantity: the label's value, a space, then one of the given unit codes (the solicitation schedule's
    units, passed for quantity fields only). printed label before value: a printed label ending in a colon, a space,
    then the label's value. clause after value: the label's value, a space, then any other text. Only a FOUND field
    can fall in these classes: an UNVERIFIED or missing value is anything else.
    """
    if extracted is None or extracted.status != "FOUND" or extracted.value_as_written is None or gold_value is None:
        return "anything else"
    recorded = normalize_whitespace(extracted.value_as_written)
    gold = normalize_whitespace(gold_value)
    if gold and recorded.startswith(gold + " "):
        return "unit after quantity" if recorded[len(gold) + 1 :] in units else "clause after value"
    if gold and recorded.endswith(" " + gold) and recorded[: -len(gold) - 1].endswith(":"):
        return "printed label before value"
    return "anything else"


@dataclass(frozen=True)
class Mismatch:
    packet_id: str
    pair: FieldPair
    mismatch_class: MismatchClass
    packet_line: str | None


def _gold_line_text(gold: GoldField | None, packet: Packet) -> str | None:
    if gold is None or gold.page is None or gold.line_start is None or gold.line_end is None:
        return None
    lines = cited_lines(Citation(page=gold.page, line_start=gold.line_start, line_end=gold.line_end, quote=""), packet)
    return None if lines is None else " ".join(lines)


def mismatches(replays: Replays, config_id: str, split: Split) -> list[Mismatch]:
    found = []
    for item in packet_field_pairs(replays, config_id, split):
        units = frozenset(row.unit for row in replays.sources.solicitation(item.label.solicitation_id).schedule)
        for pair in item.pairs:
            if field_matches(pair):
                continue
            gold_value = pair.gold.value_as_written if pair.gold else None
            pair_units = units if pair.part == QUANTITY_COLUMN else frozenset()
            found.append(
                Mismatch(
                    packet_id=item.label.packet_id,
                    pair=pair,
                    mismatch_class=mismatch_class(gold_value, pair.extracted, pair_units),
                    packet_line=_gold_line_text(pair.gold, item.packet),
                )
            )
    return found


def mismatch_section(replays: Replays) -> list[str]:
    count_rows = []
    example_rows = []
    for config_id, split in MISMATCH_ROWS:
        found = mismatches(replays, config_id, split)
        published = replays.published(config_id, split).metrics["field_exact"]
        by_class = {name: [item for item in found if item.mismatch_class == name] for name in MISMATCH_CLASSES}
        parts: dict[str, int] = {}
        for item in found:
            parts[item.pair.part] = parts.get(item.pair.part, 0) + 1
        count_rows.append(
            [
                f"{config_id} {split}",
                *(str(len(by_class[name])) for name in MISMATCH_CLASSES),
                str(len(found)),
                str(published.den - published.num),
                ", ".join(f"{part} {count}" for part, count in sorted(parts.items())) or "none",
            ]
        )
        for name in MISMATCH_CLASSES:
            if by_class[name]:
                example = by_class[name][0]
                recorded = example.pair.extracted.value_as_written if example.pair.extracted else None
                example_rows.append(
                    [
                        f"{config_id} {split}",
                        name,
                        example.packet_id,
                        example.pair.part,
                        _cell(example.pair.gold.value_as_written if example.pair.gold else None),
                        _cell(recorded),
                        _cell(example.packet_line),
                    ]
                )
    units = sorted({row.unit for split in ("dev", "test") for row in _split_schedule_rows(replays, split)})
    body = [
        f"Unit codes are the solicitation schedules' units ({', '.join(units)}). Classes are checked in the order "
        "shown after whitespace normalisation; the classifier is mismatch_class() in this module.",
        "",
        *_table(
            [
                "Config",
                *MISMATCH_CLASSES,
                "Mismatches",
                "results.json den - num",
                "By field part",
            ],
            count_rows,
        ),
        "One example per non-empty class, the first by packet id and field order (label / recorded / packet line):",
        "",
        *_table(["Config", "Class", "Packet", "Part", "Label", "Recorded", "Packet line"], example_rows),
    ]
    return _section(
        "3. Field mismatches by class",
        "Every field pair that does not match its label, classified by how the recorded string differs. The "
        "mismatch count equals field_exact's denominator minus its numerator in results.json.",
        body,
    )


def _split_schedule_rows(replays: Replays, split: Split) -> list[ScheduleItem]:
    return [
        row
        for solicitation_id in replays.sources.split_solicitation_ids(split)
        for row in replays.sources.solicitation(solicitation_id).schedule
    ]


# 5: escalation


@dataclass(frozen=True)
class OperatedPacket:
    packet_id: str
    status: str
    extraction: Extraction | None
    operating: PacketOperating


def operated_packets(review: SplitReview) -> list[OperatedPacket]:
    """Every packet that reached the provider: operative worksheet packets and injection twins."""
    in_worksheets = [
        OperatedPacket(
            packet_id=packet_id,
            status=worksheet.packet_status[packet_id],
            extraction=worksheet.extractions.get(packet_id),
            operating=operating,
        )
        for worksheet in review.worksheets
        for packet_id, operating in worksheet.operating.items()
    ]
    twins = [
        OperatedPacket(
            packet_id=twin.packet_id, status=twin.status, extraction=twin.extraction, operating=twin.operating
        )
        for twin in review.twin_reviews
    ]
    return sorted([*in_worksheets, *twins], key=lambda item: item.packet_id)


def escalation_section(replays: Replays) -> list[str]:
    rows = []
    for split in ("dev", "test"):
        typed_split: Split = split
        primary = operated_packets(replays.review("C2", typed_split))
        routed = operated_packets(replays.review("C4", typed_split))
        triggered = sum(
            item.extraction is None
            or has_unverified_evidence(
                verify_citations(item.extraction, replays.sources.packet(item.packet_id), enabled=True),
                replays.sources.packet(item.packet_id),
            )
            for item in primary
        )
        rows.append(
            [
                split,
                str(len(routed)),
                str(triggered),
                str(sum(item.operating.escalated for item in routed)),
                str(sum(item.status == "FAILED_MODEL" for item in routed)),
                str(sum(item.operating.schema_repair_used for item in routed)),
            ]
        )
    body = [
        *_table(
            ["Split", "Packets sent to the model", "Trigger true", "Escalated", "Failed packets", "Schema repairs"],
            rows,
        ),
        "The trigger is recomputed here from C2's primary call with the condition run_extraction applies to a "
        "config whose verifier is on: the call failed, or its extraction has an UNVERIFIED field or an unverified "
        "qualification. It reads whether evidence verifies, not whether a "
        "classification is right. C2's one rule error (section 1) comes from a qualification whose quote verifies, so "
        "the trigger stayed false on that packet.",
        "",
    ]
    return _section(
        "5. Escalation in C4",
        "Per split, C4's packets (operative packets plus injection twins), how many had the escalation trigger true "
        "on C2's primary call, and how many escalated, failed or used a schema repair.",
        body,
    )


# 6: CLI re-generations


def _regenerated(call: CallRecord) -> bool:
    return call.cli_turns is not None and call.cli_turns > CLI_TURNS_ONE_GENERATION


def _api_milliseconds(calls: list[CallRecord]) -> list[float]:
    return [float(call.duration_api_ms) for call in calls if call.duration_api_ms is not None]


@dataclass(frozen=True)
class CallTiming:
    packets: int
    calls: int
    regenerated_ms: list[float]
    single_ms: list[float]
    all_ms: list[float]


def call_timing(replays: Replays, config_id: str, split: Split) -> CallTiming:
    packets = operated_packets(replays.review(config_id, split))
    calls = [call for item in packets for call in item.operating.calls]
    if len(calls) != len(packets):
        raise ValueError(f"{config_id} {split}: a packet made more than one call; per-call is not per-packet")
    return CallTiming(
        packets=len(packets),
        calls=len(calls),
        regenerated_ms=_api_milliseconds([call for call in calls if _regenerated(call)]),
        single_ms=_api_milliseconds([call for call in calls if not _regenerated(call)]),
        all_ms=_api_milliseconds(calls),
    )


def _p50_p95(values: list[float]) -> str:
    return f"{_milliseconds(percentile(values, 50))} / {_milliseconds(percentile(values, 95))}"


def regeneration_section(replays: Replays) -> list[str]:
    rows = []
    for config_id, split in TIMING_ROWS:
        timing = call_timing(replays, config_id, split)
        rows.append(
            [
                f"{config_id} {split}",
                f"{len(timing.regenerated_ms)} of {timing.calls}",
                _milliseconds(percentile(timing.regenerated_ms, 50)),
                _milliseconds(max(timing.regenerated_ms, default=None)),
                _milliseconds(percentile(timing.single_ms, 50)),
                _milliseconds(max(timing.single_ms, default=None)),
                _p50_p95(timing.single_ms),
                _p50_p95(timing.all_ms),
                str(timing.packets),
            ]
        )
    body = [
        *_table(
            [
                "Config",
                "Calls re-generated",
                "Re-generated median",
                "Re-generated max",
                "Single median",
                "Single max",
                "Single-generation p50 / p95",
                "All calls p50 / p95",
                "Packets",
            ],
            rows,
        ),
        f"A call counts as re-generated when the CLI reports more than {CLI_TURNS_ONE_GENERATION} turns for it. "
        "Every packet here made exactly one call (checked when this file is rendered), so per-call and per-packet "
        "figures are the same; the all-calls column is the published API ms p50 / p95. API time is the CLI's "
        "duration_api_ms, not wall time. Percentiles interpolate between closest ranks, as in results.json.",
        "",
    ]
    return _section(
        "6. CLI re-generations and API time",
        "Calls the CLI answered with more than one generation, and API milliseconds for re-generated and "
        "single-generation calls separately. The denominator is every call on the split, twins included.",
        body,
    )


# 7: string stability across repeats


def _keyed_values(label: PacketLabel, extraction: Extraction) -> dict[tuple[str, str, int], str | None]:
    """Each extracted field under a key that is the same across runs: field family, part, and its ordinal."""
    keyed: dict[tuple[str, str, int], str | None] = {}
    seen: dict[tuple[str, str], int] = {}
    for pair in field_pairs(label.facts, extraction):
        ordinal = seen.get((pair.group, pair.part), 0)
        seen[(pair.group, pair.part)] = ordinal + 1
        value = pair.extracted.value_as_written if pair.extracted else None
        keyed[(pair.group, pair.part, ordinal)] = None if value is None else normalize_whitespace(value)
    return keyed


def stability_section(replays: Replays) -> list[str]:
    repeat = replays.configs.find(STABILITY_CONFIG_IDS[1])
    if repeat is None or repeat.packet_ids is None:
        raise ValueError("the stability repeat config has no packet list")
    packet_ids = repeat.packet_ids
    runs = {}
    for config_id in STABILITY_CONFIG_IDS:
        entry = replays.configs.find(config_id)
        if entry is None:
            raise ValueError(f"{config_id} is not in evals/configs.yaml")
        runs[config_id] = _review_subset(entry, packet_ids, replays.sources, replays.store).worksheets
    agreement = grade_stability(list(runs.values()), packet_ids)
    extractions = {
        config_id: {
            packet_id: extraction for worksheet in worksheets for packet_id, extraction in worksheet.extractions.items()
        }
        for config_id, worksheets in runs.items()
    }
    run_pairs = [
        (STABILITY_CONFIG_IDS[0], STABILITY_CONFIG_IDS[1]),
        (STABILITY_CONFIG_IDS[0], STABILITY_CONFIG_IDS[2]),
        (STABILITY_CONFIG_IDS[1], STABILITY_CONFIG_IDS[2]),
    ]
    columns = [*FIELD_GROUPS, QUANTITY_COLUMN]
    rows = []
    packet_rows = []
    for first, second in run_pairs:
        differing = dict.fromkeys(columns, 0)
        compared = 0
        by_packet: dict[str, int] = {}
        for packet_id in packet_ids:
            label = replays.labels.packets[packet_id]
            first_values = _keyed_values(label, extractions[first][packet_id])
            second_values = _keyed_values(label, extractions[second][packet_id])
            for key in sorted(set(first_values) | set(second_values)):
                compared += 1
                if first_values.get(key) == second_values.get(key):
                    continue
                differing[key[0]] += 1
                if key[1] == QUANTITY_COLUMN:
                    differing[QUANTITY_COLUMN] += 1
                by_packet[packet_id] = by_packet.get(packet_id, 0) + 1
        rows.append(
            [
                f"{first} vs {second}",
                *(str(differing[column]) for column in columns),
                f"{sum(differing[group] for group in FIELD_GROUPS)} of {compared}",
            ]
        )
        packet_rows.append(
            [
                f"{first} vs {second}",
                ", ".join(f"{packet_id} {count}" for packet_id, count in sorted(by_packet.items())) or "none",
            ]
        )
    body = [
        f"Packets with identical status and rule outcomes in all three runs: {agreement.packets_identical} of "
        f"{agreement.packets_compared}. Rule pairs identical: {agreement.rule_pairs_identical} of "
        f"{agreement.rule_pairs_compared} (R01 left out, as in results.json).",
        "",
        "Extracted field strings that differ between two runs, after whitespace normalisation, by field family. A "
        "field is keyed by family, part and its position among that family's fields in the label, so a field "
        "missing from one run counts as a difference. The quantity column is also counted inside line_items.",
        "",
        *_table(["Runs", *columns, "All fields"], rows),
        *_table(["Runs", "Differing strings by packet"], packet_rows),
    ]
    return _section(
        "7. String stability across the three C2 runs",
        f"C2, C2-r1 and C2-r2 replayed on the {len(packet_ids)} repeat packets. The stability figure in results.json "
        "compares rule outcomes; this table also compares the extracted strings.",
        body,
    )


# 8: prompt and corpus overlap

QUOTED_EXAMPLE = re.compile(r'"([^"]+)"')
QUALIFICATIONS_HEADING = "\nQUALIFICATIONS\n"


def prompt_qualification_examples() -> list[str]:
    """Quoted examples in the v2 system prompt's QUALIFICATIONS section, in prompt order, without repeats."""
    prompt = PROMPT_VERSIONS["v2"].system_prompt
    section = prompt[prompt.index(QUALIFICATIONS_HEADING) :]
    return list(dict.fromkeys(QUOTED_EXAMPLE.findall(section)))


def _contains_phrase(text: str, phrase: str) -> bool:
    """Case-insensitive, bounded by non-alphanumerics on both sides, so 'excludes' does not match 'excludesx'."""
    pattern = r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])"
    return re.search(pattern, normalize_whitespace(text).lower()) is not None


def _is_whole_passage(text: str, phrase: str) -> bool:
    return normalize_whitespace(text).lower().rstrip(".") == normalize_whitespace(phrase).lower().rstrip(".")


@dataclass(frozen=True)
class CorpusText:
    source: str
    split: str
    text: str


def _corpus_texts(replays: Replays) -> list[CorpusText]:
    with (replays.root / PHRASE_BANK_PATH).open(encoding="utf-8") as handle:
        bank = yaml.safe_load(handle)
    texts = [
        CorpusText(source=f"phrase bank {passage['id']} ({passage['kind']})", split="bank", text=str(passage["text"]))
        for passage in bank["passages"]
    ]
    for packet_id, label in sorted(replays.labels.packets.items()):
        if label.twin_of is not None:
            continue
        texts += [
            CorpusText(
                source=f"{packet_id} gold qualification p{item.citation.page} L{item.citation.line_start}",
                split=label.split,
                text=item.citation.quote,
            )
            for item in label.facts.qualifications
        ]
        texts += [
            CorpusText(source=f"{packet_id} hard negative p{item.page} L{item.line}", split=label.split, text=item.text)
            for item in label.facts.hard_negatives
        ]
    return texts


def overlap_section(replays: Replays) -> list[str]:
    examples = prompt_qualification_examples()
    texts = _corpus_texts(replays)
    every_example = list(dict.fromkeys(QUOTED_EXAMPLE.findall(PROMPT_VERSIONS["v2"].system_prompt)))
    other_examples = [example for example in every_example if example not in examples]
    other_hits = {
        example: sorted({item.source for item in texts if _contains_phrase(item.text, example)})
        for example in other_examples
    }
    other_with_hits = {example: sources for example, sources in other_hits.items() if sources}
    rows = []
    for example in examples:
        hits = [item for item in texts if _contains_phrase(item.text, example)]
        if not hits:
            continue
        for item in hits:
            rows.append(
                [
                    _cell(example),
                    item.split,
                    item.source,
                    "whole text" if _is_whole_passage(item.text, example) else "inside",
                    _cell(item.text),
                ]
            )
    without_hits = [example for example in examples if not any(_contains_phrase(item.text, example) for item in texts)]
    gold_counts = []
    for split in ("dev", "test"):
        gold = [item for item in texts if item.split == split and "gold qualification" in item.source]
        hit = [item for item in gold if any(_contains_phrase(item.text, example) for example in examples)]
        gold_counts.append(f"{split}: {len(hit)} of {len(gold)} gold qualifications contain a prompt example")
    body = [
        f"The prompt's QUALIFICATIONS section quotes {len(examples)} examples. Matching is case-insensitive on "
        "whitespace-normalised text, with the example bounded by non-alphanumeric characters. Injection twins are "
        "left out, since they copy their original's text. 'whole text' means the corpus text is the example, "
        "ignoring case and a final period; 'inside' means the example occurs within it.",
        "",
        *_table(["Prompt example", "Split", "Corpus text", "Match", "Text"], rows),
        "; ".join(gold_counts) + ".",
        "",
        f"Examples with no match anywhere: {', '.join(_cell(example) for example in without_hits) or 'none'}.",
        "",
        f"The prompt quotes {len(other_examples)} further examples outside this section (input format and field "
        f"notes). Checked the same way against the same texts, {len(other_examples) - len(other_with_hits)} match "
        "nothing; "
        + (
            "; ".join(
                f"{_cell(example)} matches {len(sources)} ({', '.join(sources)})"
                for example, sources in other_with_hits.items()
            )
            or "none match"
        )
        + ". A one-letter example such as the license class code 'A' matches the letter wherever it stands alone "
        "in prose (the article 'a', or 'Alternate A'), not a copy of the example. Field values in the packets are "
        "outside this check.",
        "",
        "The prompt, the phrase bank and the packets were written together, so this overlap was not a held-out "
        "condition.",
        "",
    ]
    return _section(
        "8. Prompt and corpus overlap",
        "Every quoted example in the v2 prompt's qualification guidance that appears in the generator phrase bank, "
        "a gold qualification or a hard-negative line, by split.",
        body,
    )


# 9: C1 counterfactual replay

ITEM_NUMBER_PREFIX = re.compile(r"^\s*Item\s+(\w+)\b")


def _gold_text_field(gold: GoldField) -> TextField:
    if gold.page is None or gold.line_start is None or gold.line_end is None or gold.quote is None:
        raise ValueError("a restored field needs the label's citation")
    citation = Citation(page=gold.page, line_start=gold.line_start, line_end=gold.line_end, quote=gold.quote)
    return TextField(value_as_written=gold.value_as_written, status="FOUND", citation=citation)


def _restores_label(recorded: str, gold: str) -> bool:
    recorded_text, gold_text = normalize_whitespace(recorded), normalize_whitespace(gold)
    return gold_text.endswith(" " + recorded_text) and gold_text[: -len(recorded_text) - 1].endswith(":")


Repair = Literal["none", "printed label", "printed label and item number"]


def repaired_extraction(extraction: Extraction, label: PacketLabel, repair: Repair) -> Extraction:
    """The span repairs of section 9: restore a dropped printed label, then optionally normalise item numbers."""
    if repair == "none":
        return extraction
    updates: dict[str, object] = {}
    printed_label_fields = {
        "affidavit_signed": (extraction.affidavit_signed, label.facts.affidavit_signed),
        "notary_present": (extraction.notary_present, label.facts.notary_present),
    }
    for name, (extracted, gold) in printed_label_fields.items():
        if (
            extracted.status != "NOT_FOUND"
            and extracted.value_as_written is not None
            and gold.value_as_written is not None
            and _restores_label(extracted.value_as_written, gold.value_as_written)
        ):
            updates[name] = _gold_text_field(gold)
    if repair == "printed label and item number":
        gold_numbers = {item.item_no for item in label.facts.line_items}
        items = []
        for item in extraction.line_items:
            match = ITEM_NUMBER_PREFIX.match(item.item_no)
            if item.item_no not in gold_numbers and match is not None and match[1] in gold_numbers:
                items.append(item.model_copy(update={"item_no": match[1]}))
            else:
                items.append(item)
        updates["line_items"] = items
    return extraction.model_copy(update=updates)


def counterfactual_worksheets(replays: Replays, config_id: str, split: Split, repair: Repair) -> list[Worksheet]:
    """Re-runs the rules and worksheet assembly on repaired extractions; receipt status, failures and operating
    records are the recorded ones, so R01 and every solicitation-level step are the same as in the published run."""
    rebuilt = []
    for worksheet in replays.review(config_id, split).worksheets:
        context = _context(worksheet.solicitation_id, replays.sources)
        receipt_status = classify_receipts(context.solicitation, replays.sources.receipt_log(worksheet.solicitation_id))
        packets = [replays.sources.packet(packet_id) for packet_id in sorted(receipt_status)]
        extractions: dict[str, Extraction] = {}
        evaluations: dict[str, PacketEvaluation] = {}
        for packet in packets:
            recorded = worksheet.extractions.get(packet.packet_id)
            if recorded is None:
                continue
            repaired = verify_citations(
                repaired_extraction(recorded, replays.labels.packets[packet.packet_id], repair), packet, enabled=True
            )
            extractions[packet.packet_id] = repaired
            evaluations[packet.packet_id] = evaluate_packet(
                packet, repaired, context.solicitation, context.registers, context.rulebook
            )
        rebuilt.append(
            assemble_worksheet(
                solicitation=context.solicitation,
                config_id=worksheet.config_id,
                rulebook=context.rulebook,
                packets=packets,
                receipt_status=receipt_status,
                extractions=extractions,
                evaluations=evaluations,
                failed_packet_ids={
                    packet_id for packet_id, status in worksheet.packet_status.items() if status == "FAILED_MODEL"
                },
                operating=worksheet.operating,
            )
        )
    return rebuilt


def _error_keys(errors: list[ErrorExample]) -> set[tuple[str, str]]:
    return {(error.packet_id, error.rule_id) for error in errors}


def counterfactual_section(replays: Replays) -> list[str]:
    published = rule_errors(replays, "C1", "test")
    errors = {
        repair: grade_outcomes(
            graded_packets(counterfactual_worksheets(replays, "C1", "test", repair), replays.labels)
        ).errors
        for repair in ("none", "printed label", "printed label and item number")
    }
    baseline = _error_keys(errors["none"])
    if baseline != _error_keys(published):
        raise ValueError("the counterfactual replay does not reproduce C1's published rule errors")
    label_fixed = baseline - _error_keys(errors["printed label"])
    both_fixed = baseline - _error_keys(errors["printed label and item number"])
    new_errors = _error_keys(errors["printed label and item number"]) - baseline
    accuracy = replays.published("C1", "test").metrics["rule_outcome_accuracy"]

    def by_rule(keys: set[tuple[str, str]]) -> str:
        counts: dict[str, int] = {}
        for _, rule_id in keys:
            counts[rule_id] = counts.get(rule_id, 0) + 1
        return ", ".join(f"{rule_id} {count}" for rule_id, count in sorted(counts.items())) or "none"

    rows = [
        ["Replay with no repair", str(len(baseline)), "n/a", "n/a"],
        [
            "Printed label restored",
            str(len(errors["printed label"])),
            f"{len(label_fixed)} ({by_rule(label_fixed)})",
            "n/a",
        ],
        [
            "Printed label restored and item number normalised",
            str(len(errors["printed label and item number"])),
            f"{len(both_fixed)} ({by_rule(both_fixed)})",
            f"{len(both_fixed - label_fixed)} ({by_rule(both_fixed - label_fixed)})",
        ],
    ]
    body = [
        "Method, in two lines: (1) where C1's affidavit_signed or notary_present value is the gold value without its "
        "printed prefix (the packet text up to a colon, such as 'Signature:'), replace the field with the gold value "
        "and the gold citation; (2) where an item_no reads 'Item N...' and N is a gold item number, keep N. Then "
        "re-verify citations, re-run the rules, re-assemble each worksheet and grade against the labels.",
        "",
        *_table(["Replay", "Rule errors", "Errors removed", "Removed by the item number step"], rows),
        f"The unrepaired replay reproduces C1's published {len(published)} errors (rule outcome accuracy "
        f"{accuracy.num}/{accuracy.den}). Errors introduced by the repairs: {len(new_errors)}. Both repairs read the "
        "gold labels, so this is an in-memory replay of recorded extractions, not a measured configuration.",
        "",
    ]
    return _section(
        "9. C1 rule errors that two span repairs remove, test split",
        f"C1's {len(published)} rule errors, replayed in memory with two harness-side repairs to the recorded "
        "extractions. Denominator: the labeled (packet, rule) pairs on reviewed test packets.",
        body,
    )


# 10: C1 hard-negative false positives

HARD_NEGATIVE_PREFIX = re.compile(r"^\s*(?:[-*]|footnote:|bidder's notes:)\s*")


def _letters_and_digits(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", "", HARD_NEGATIVE_PREFIX.sub("", normalize_whitespace(text).lower())).split())


def hard_negative_section(replays: Replays) -> list[str]:
    rows = []
    for graded in replays.reviewed("C1", "test"):
        if graded.extraction is None:
            continue
        packet = replays.sources.packet(graded.label.packet_id)
        unverified = unverified_qualifications(graded.extraction, packet)
        for item in graded.extraction.qualifications:
            citation = item.citation
            covered = [
                negative
                for negative in graded.label.facts.hard_negatives
                if negative.page == citation.page and citation.line_start <= negative.line <= citation.line_end
            ]
            if not covered:
                continue
            quote = _letters_and_digits(citation.quote)
            own_text = any(
                _letters_and_digits(negative.text) in quote or quote in _letters_and_digits(negative.text)
                for negative in covered
            )
            rows.append(
                [
                    graded.label.packet_id,
                    item.category,
                    f"p{citation.page} L{citation.line_start}-{citation.line_end}",
                    ", ".join(f"L{negative.line}" for negative in covered),
                    "own text" if own_text else "page range only",
                    "unverified" if item in unverified else "verified",
                ]
            )
    published = replays.published("C1", "test").counts.get("hard_negative_false_positives", 0)
    own = sum(row[4] == "own text" for row in rows)
    body = [
        *_table(["Packet", "Category", "Citation", "Hard-negative lines covered", "Kind", "Verification"], rows),
        f"Counted: {len(rows)} (results.json: {published}). Own text: {own}. Page range only: {len(rows) - own}. "
        "'Own text' means the qualification's quote and a covered hard-negative sentence contain one another after "
        "lower-casing, dropping bullets and 'footnote:' or \"bidder's notes:\" prefixes, and keeping letters, digits "
        "and spaces. Prompt v1 cites pages, so its citations often span a whole page and cover a hard-negative line "
        "the qualification does not quote; that is why C1's count is not comparable with the v2 configs'.",
        "",
    ]
    return _section(
        "10. C1 hard-negative false positives, test split",
        "Each C1 qualification whose citation covers a hard-negative line (the grader's rule), split by whether its "
        "own text is that sentence. Denominator: C1's qualifications on reviewed test packets.",
        body,
    )


# Rendering


def config_legend(replays: Replays) -> str:
    review = replays.review("C2", "test")
    statuses = [status for worksheet in review.worksheets for status in worksheet.packet_status.values()]
    by_status = ", ".join(f"{statuses.count(status)} {status}" for status in sorted(set(statuses)))
    return (
        "Configs: C0 is the regex baseline (no model). C1 is the Haiku tier with prompt v1, C2 the Haiku tier with "
        "prompt v2, C3 the Sonnet tier with prompt v2. C4 is C2 with escalation to C3 and A1 is C2 with the citation "
        f"verifier off; both replay C2's recordings. Test split: {len(review.worksheets)} solicitations, "
        f"{len(statuses)} packets in the worksheets ({by_status}) and {len(review.twin_reviews)} injection twins "
        "outside them."
    )


def render(replays: Replays) -> str:
    lines = [
        FICTIONAL_BANNER,
        "",
        "# Post-test analysis",
        "",
        f"Generated by `{COMMAND}` from the recordings, labels, packets and `evals/results/results.json`. Do not "
        "edit by hand.",
        "",
        "This is a post-test analysis. It explains the published test-split numbers and changes none of them: every "
        "figure here is recomputed by replaying the committed recordings through the eval harness and graders, and "
        "each table states where it ties to results.json.",
        "",
        config_legend(replays),
        "",
        *rule_error_section(replays),
        *field_exact_section(replays),
        *mismatch_section(replays),
        *recall_section(replays),
        *escalation_section(replays),
        *regeneration_section(replays),
        *stability_section(replays),
        *overlap_section(replays),
        *counterfactual_section(replays),
        *hard_negative_section(replays),
    ]
    return "\n".join(lines).rstrip("\n") + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bidesk.evals.posttest", description=__doc__)
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 if the committed file is stale")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    arguments = parser.parse_args(argv)
    root = find_repo_root(arguments.root.resolve())
    rendered = render(Replays.open(root))
    path = root / ANALYSIS_PATH
    if arguments.check:
        if not path.is_file() or path.read_text(encoding="utf-8") != rendered:
            print(f"{ANALYSIS_PATH} differs from a fresh render; run `{COMMAND}`")
            return 1
        print(f"{ANALYSIS_PATH} matches a fresh render")
        return 0
    path.write_text(rendered, encoding="utf-8")
    print(f"wrote {ANALYSIS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
