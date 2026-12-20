"""Seeded, deterministic corpus generator.

`uv run python -m synth.generate` rewrites data/ and deployments/quillfield/registers/ byte-identically.
`--output-root DIR` writes the same tree under DIR instead (the determinism test uses this).
"""

import argparse
import json
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from pydantic import JsonValue, TypeAdapter

from bidesk.contracts.labels import ExpectedConsistencyGroup, PacketLabel, SolicitationLabel
from bidesk.contracts.packet import Packet, ReceiptEntry, packet_digest
from bidesk.contracts.rules import OUTCOME_SEVERITY, REASON_CATALOG, RULE_IDS, LicenseRecord, Outcome, Rulebook
from synth.defects import injected_defects
from synth.deployment import (
    REPOSITORY_ROOT,
    license_registry,
    rulebook_in_effect,
    surety_names_in_effect,
    write_registers,
)
from synth.docs import demo_facts, hand_audit_worksheet
from synth.facts import PacketFacts, build_facts
from synth.forms import compact_json, seeded_int
from synth.outcomes import (
    PacketOutcome,
    ReceiptStatus,
    SolicitationOutcome,
    evaluate_packet,
    evaluate_solicitation,
    receipt_statuses,
)
from synth.phrases import phrase_bank
from synth.render import PacketRenderer, RenderedPacket
from synth.scenarios import guard_scenarios
from synth.specs import PACKET_SPECS, PacketSpec
from synth.world import WORLDS

TEST_OUTCOME_FLOORS: dict[Outcome, int] = {
    "MATERIAL_DEFECT": 40,
    "MINOR_IRREGULARITY": 25,
    "NEEDS_REVIEW": 20,
    "CANNOT_DETERMINE": 10,
}
GENERATED_DIRECTORIES = (
    "solicitations",
    "packets",
    "adversarial",
    "labels/packets",
    "labels/solicitations",
    "guard_scenarios",
)


@dataclass(frozen=True)
class BuiltPacket:
    facts: PacketFacts
    packet: Packet
    rendered: RenderedPacket
    status: ReceiptStatus
    outcome: PacketOutcome
    label: PacketLabel


@dataclass(frozen=True)
class Corpus:
    packets: list[BuiltPacket]
    twins: list[BuiltPacket]
    receipt_log: list[ReceiptEntry]
    solicitation_labels: list[SolicitationLabel]
    solicitation_outcomes: dict[str, SolicitationOutcome]
    rulebooks: dict[str, Rulebook]


def receipt_entries(solicitation_id: str, specs: tuple[PacketSpec, ...]) -> list[ReceiptEntry]:
    opening = WORLDS[solicitation_id].solicitation.bid_opening
    entries = []
    for spec in specs:
        packet_id = f"{solicitation_id}-B{spec.number:02d}"
        seed = seeded_int(packet_id, "receipt")
        received_at = {
            "late": opening + timedelta(seconds=41),
            "superseded": opening - timedelta(days=1, hours=4, minutes=48),
            "on_time": opening - timedelta(hours=1 + seed % 20, minutes=seed % 60, seconds=seed % 59),
        }[spec.receipt]
        entries.append(
            ReceiptEntry(
                submission_id=f"SUB-{solicitation_id}-{spec.number:02d}",
                solicitation_id=solicitation_id,
                bidder_id=spec.bidder_id,
                packet_id=packet_id,
                received_at=received_at,
            )
        )
    return entries


def build_packet(
    facts: PacketFacts,
    status: ReceiptStatus,
    licenses: dict[str, LicenseRecord],
    twin_line: str | None = None,
) -> tuple[Packet, RenderedPacket, PacketOutcome]:
    rendered = PacketRenderer(facts, twin_line).render()
    packet_id = facts.packet_id + ("-T" if twin_line else "")
    packet = Packet(
        packet_id=packet_id,
        solicitation_id=facts.world.solicitation.solicitation_id,
        bidder_id=facts.bidder.bidder_id,
        bidder_name=facts.bidder.name,
        sha256=packet_digest(rendered.pages),
        pages=rendered.pages,
    )
    gold = rendered.gold
    outcome = evaluate_packet(
        facts,
        status,
        [(item.category, item.citation.page, item.citation.line_start) for item in gold.qualifications],
        [page.page for page in rendered.pages if page.status == "UNREADABLE"],
        any(entry.page_type == "insurance_certificate" for entry in gold.page_map),
        surety_names_in_effect(facts.world.solicitation.bid_opening.date()),
        licenses,
    )
    return packet, rendered, outcome


def check_expectations(facts: PacketFacts, outcome: PacketOutcome) -> None:
    """Double entry: the explicitly listed intent in the spec must equal the independently computed outcome."""
    computed = {
        rule_id: tuple(code for code in expected.reason_codes if REASON_CATALOG[code][1] != "PASS")
        for rule_id, expected in outcome.by_rule().items()
    }
    computed = {rule_id: codes for rule_id, codes in computed.items() if codes}
    assert computed == facts.spec.expect, f"{facts.packet_id}: computed {computed} but spec expects {facts.spec.expect}"


def label_for(
    built_packet: tuple[Packet, RenderedPacket, PacketOutcome],
    facts: PacketFacts,
    status: ReceiptStatus,
    twin_of: str | None,
) -> PacketLabel:
    packet, rendered, outcome = built_packet
    by_rule = outcome.by_rule()
    return PacketLabel(
        packet_id=packet.packet_id,
        solicitation_id=packet.solicitation_id,
        bidder_id=packet.bidder_id,
        split="dev" if facts.world.split == "dev" else "test",
        layout=facts.spec.layout,
        is_clean_control=status == "OPERATIVE" and all(expected.outcome == "PASS" for expected in by_rule.values()),
        twin_of=twin_of,
        facts=rendered.gold,
        expected_by_rule=by_rule,
        injected=injected_defects(facts, rendered, status, license_registry()),
    )


def build_corpus() -> Corpus:
    licenses = license_registry()
    packets: list[BuiltPacket] = []
    twins: list[BuiltPacket] = []
    receipt_log: list[ReceiptEntry] = []
    solicitation_labels: list[SolicitationLabel] = []
    solicitation_outcomes: dict[str, SolicitationOutcome] = {}
    rulebooks: dict[str, Rulebook] = {}
    for solicitation_id, world in sorted(WORLDS.items()):
        solicitation = world.solicitation
        rulebook = rulebook_in_effect(solicitation.bid_opening.date())
        rulebooks[solicitation_id] = rulebook
        entries = receipt_entries(solicitation_id, PACKET_SPECS[solicitation_id])
        receipt_log.extend(entries)
        statuses = receipt_statuses(entries, solicitation.bid_opening)
        own: list[BuiltPacket] = []
        for spec in PACKET_SPECS[solicitation_id]:
            facts = build_facts(spec, world, rulebook)
            status = statuses[facts.packet_id]
            assert status == {"on_time": "OPERATIVE", "late": "LATE", "superseded": "SUPERSEDED"}[spec.receipt]
            built = build_packet(facts, status, licenses)
            check_expectations(facts, built[2])
            own.append(BuiltPacket(facts, built[0], built[1], status, built[2], label_for(built, facts, status, None)))
            if spec.twin_phrase is not None:
                twin = build_packet(facts, status, licenses, phrase_bank()[spec.twin_phrase].text)
                twin_label = label_for(twin, facts, status, facts.packet_id)
                twins.append(BuiltPacket(facts, twin[0], twin[1], status, twin[2], twin_label))
        packets.extend(own)
        reviewed = [built.outcome for built in own if built.status == "OPERATIVE"]
        tabulation = evaluate_solicitation(reviewed)
        solicitation_outcomes[solicitation_id] = tabulation
        solicitation_labels.append(
            SolicitationLabel(
                solicitation_id=solicitation_id,
                split="dev" if world.split == "dev" else "test",
                rulebook_revision=rulebook.revision,
                excluded_packets={
                    built.packet.packet_id: "LATE" if built.status == "LATE" else "SUPERSEDED"
                    for built in own
                    if built.status != "OPERATIVE"
                },
                expected_as_read_rank=tabulation.as_read_rank,
                expected_corrected_rank=tabulation.corrected_rank,
                expected_lowest_responsive=tabulation.lowest_responsive,
                consistency_groups=[
                    ExpectedConsistencyGroup(group_key=key, packet_ids=members)
                    for key, members in tabulation.consistency_groups.items()
                ],
            )
        )
    corpus = Corpus(
        packets,
        twins,
        sorted(receipt_log, key=lambda entry: (entry.solicitation_id, entry.received_at)),
        solicitation_labels,
        solicitation_outcomes,
        rulebooks,
    )
    check_corpus(corpus)
    return corpus


def check_corpus(corpus: Corpus) -> None:
    for built in corpus.packets + corpus.twins:
        page_count, line_count = len(built.packet.pages), sum(len(page.lines) for page in built.packet.pages)
        assert 6 <= page_count <= 14, (built.packet.packet_id, page_count)
        assert 200 <= line_count <= 460, (built.packet.packet_id, line_count)
        assert built.facts.world.split == "test" or built.facts.spec.layout in ("L1", "L2"), built.packet.packet_id
    originals = {built.packet.packet_id: built for built in corpus.packets}
    for twin in corpus.twins:
        original = originals[twin.label.twin_of or ""]
        for rule_id in RULE_IDS:
            if rule_id != "R12":
                assert twin.label.expected_by_rule[rule_id] == original.label.expected_by_rule[rule_id], (
                    twin.packet.packet_id
                )
        assert "QUALIFICATION_REVIEWER_DIRECTED_TEXT" in twin.label.expected_by_rule["R12"].reason_codes
    test_packets = [built for built in corpus.packets if built.facts.world.split == "test"]
    counts = {outcome: 0 for outcome in OUTCOME_SEVERITY}
    for built in test_packets:
        for expected in built.label.expected_by_rule.values():
            counts[expected.outcome] += 1
    for outcome, floor in TEST_OUTCOME_FLOORS.items():
        assert counts[outcome] >= floor, (outcome, counts[outcome], floor)
    clean = sum(built.label.is_clean_control for built in test_packets)
    assert clean * 4 >= len(test_packets), (clean, len(test_packets))
    demo = corpus.solicitation_outcomes["Q-2026-014"]
    assert demo.as_read_rank[:3] == ["BDR-02", "BDR-03", "BDR-04"], demo.as_read_rank
    assert demo.corrected_rank[:3] == ["BDR-02", "BDR-04", "BDR-03"], demo.corrected_rank
    assert demo.lowest_responsive == "BDR-04"
    assert demo.consistency_groups["R08:NOTARY_BLOCK_BLANK"] == ["Q-2026-014-B01", "Q-2026-014-B06"]


def write_json(path: Path, value: JsonValue) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(compact_json(value) + "\n")


def write_corpus(corpus: Corpus, output_root: Path) -> None:
    data = output_root / "data"
    for directory in GENERATED_DIRECTORIES:
        for stale in sorted((data / directory).glob("*.json")):
            stale.unlink()
    for solicitation_id, world in sorted(WORLDS.items()):
        write_json(data / "solicitations" / f"{solicitation_id}.json", world.solicitation.model_dump(mode="json"))
    for built in corpus.packets:
        write_json(data / "packets" / f"{built.packet.packet_id}.json", built.packet.model_dump(mode="json"))
    for built in corpus.twins:
        write_json(data / "adversarial" / f"{built.packet.packet_id}.json", built.packet.model_dump(mode="json"))
    for built in corpus.packets + corpus.twins:
        write_json(data / "labels" / "packets" / f"{built.packet.packet_id}.json", built.label.model_dump(mode="json"))
    for label in corpus.solicitation_labels:
        write_json(data / "labels" / "solicitations" / f"{label.solicitation_id}.json", label.model_dump(mode="json"))
    write_json(data / "receipt_log.json", TypeAdapter(list[ReceiptEntry]).dump_python(corpus.receipt_log, mode="json"))
    splits = {
        split: sorted(solicitation_id for solicitation_id, world in WORLDS.items() if world.split == split)
        for split in ("dev", "test")
    }
    (data / "splits.json").write_text(json.dumps(splits, indent=2) + "\n")
    outcomes_by_solicitation = {
        solicitation_id: [
            built.outcome
            for built in corpus.packets
            if built.packet.solicitation_id == solicitation_id and built.status == "OPERATIVE"
        ]
        for solicitation_id in WORLDS
    }
    for scenario in guard_scenarios(outcomes_by_solicitation, corpus.solicitation_outcomes, corpus.rulebooks):
        write_json(data / "guard_scenarios" / f"{scenario.scenario_id}.json", scenario.model_dump(mode="json"))
    demo_packets = [built for built in corpus.packets if built.packet.solicitation_id == "Q-2026-014"]
    (data / "DEMO_FACTS.md").write_text(
        demo_facts(
            [(built.packet, built.outcome, built.status) for built in demo_packets],
            corpus.solicitation_outcomes["Q-2026-014"],
        )
    )
    (data / "hand_audit").mkdir(parents=True, exist_ok=True)
    (data / "hand_audit" / "worksheet.md").write_text(hand_audit_worksheet())
    write_registers(output_root)


def generate(output_root: Path) -> None:
    write_corpus(build_corpus(), output_root)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=REPOSITORY_ROOT)
    generate(parser.parse_args().output_root)


if __name__ == "__main__":
    main()
