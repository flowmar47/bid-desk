"""The generated corpus: coverage, gold verification, independent arithmetic, floors, twins and scenarios."""

import math
import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

import yaml

from bidesk.contracts.labels import GoldField, PacketLabel
from bidesk.contracts.packet import Packet
from bidesk.contracts.rules import OUTCOME_SEVERITY, REASON_CATALOG, RULE_IDS
from tests.synth.synth_corpus_access import (
    REPOSITORY_ROOT,
    bond_percent,
    citation_verifies,
    corrected_extension,
    guard_scenarios,
    normalize_whitespace,
    packet_labels,
    packets,
    parse_money,
    parse_quantity,
    parse_total_words,
    receipt_log,
    rulebooks,
    solicitation_labels,
    solicitations,
    splits,
    twins,
)

PHRASE_BANK = yaml.safe_load((REPOSITORY_ROOT / "synth" / "phrase_bank.yaml").read_text())["passages"]


def packet_for(label: PacketLabel) -> Packet:
    return twins()[label.packet_id] if label.twin_of else packets()[label.packet_id]


def reviewed_labels(solicitation_id: str) -> list[PacketLabel]:
    excluded = solicitation_labels()[solicitation_id].excluded_packets
    return [
        label
        for packet_id, label in packet_labels().items()
        if label.solicitation_id == solicitation_id and not label.twin_of and packet_id not in excluded
    ]


def rulebook_for(solicitation_id: str) -> str:
    return solicitation_labels()[solicitation_id].rulebook_revision


def test_corpus_shape_and_splits() -> None:
    assert len(packets()) == 60 and len(twins()) == 6
    assert set(packet_labels()) == set(packets()) | set(twins())
    assert set(solicitation_labels()) == set(solicitations())
    dev, test = splits()["dev"], splits()["test"]
    assert len(dev) == 3 and len(test) == 5 and not set(dev) & set(test)
    per_split = Counter(label.split for label in packet_labels().values() if not label.twin_of)
    assert per_split == {"dev": 22, "test": 38}
    assert all(packet_labels()[packet_id].split == "test" for packet_id in twins())
    assert "Q-2026-014" in test and solicitations()["Q-2026-014"].title == "Storm Drain Rehabilitation Phase 2"
    assert sum(packet.solicitation_id == "Q-2026-014" for packet in packets().values()) == 8
    assert any(solicitation.title == "Fire Station 4 HVAC Replacement" for solicitation in solicitations().values())


def test_solicitations_follow_the_brief() -> None:
    amendment = date(2026, 3, 1)
    openings = {sid: solicitation.bid_opening.date() for sid, solicitation in solicitations().items()}
    before = [sid for sid, opening in openings.items() if opening < amendment]
    assert len(before) == 2 and {solicitation_labels()[sid].split for sid in before} == {"dev", "test"}
    on_the_day = [sid for sid, opening in openings.items() if opening == amendment]
    assert len(on_the_day) == 1 and solicitation_labels()[on_the_day[0]].split == "test"
    price_affecting = 0
    for solicitation in solicitations().values():
        assert 8 <= len(solicitation.schedule) <= 24 and 1 <= len(solicitation.addenda) <= 3
        assert 8 <= solicitation.sbe_goal_pct <= 15 and solicitation.validity_days_required == 90
        assert solicitation.license_class
        price_affecting += any(addendum.price_affecting for addendum in solicitation.addenda)
        offset = solicitation.bid_opening.utcoffset()
        assert offset == (
            timedelta(hours=-8) if solicitation.bid_opening.date() < date(2026, 3, 8) else timedelta(hours=-7)
        )
    assert price_affecting >= 5


def test_packets_have_six_to_fourteen_pages_and_valid_digests() -> None:
    from bidesk.contracts.packet import packet_digest

    for packet in [*packets().values(), *twins().values()]:
        assert 6 <= len(packet.pages) <= 14, packet.packet_id
        assert packet.sha256 == packet_digest(packet.pages)
        for page in packet.pages:
            if page.status == "UNREADABLE":
                assert [line.text for line in page.lines] == ["[PAGE UNREADABLE]"]
            assert [line.line for line in page.lines] == list(range(1, len(page.lines) + 1))


def test_receipt_log_covers_every_packet_with_one_late_and_one_superseded() -> None:
    entries = receipt_log()
    assert sorted(entry.packet_id for entry in entries) == sorted(packets())
    late = [entry for entry in entries if entry.received_at > solicitations()[entry.solicitation_id].bid_opening]
    assert len(late) == 1
    assert late[0].received_at - solicitations()[late[0].solicitation_id].bid_opening == timedelta(seconds=41)
    by_bidder = Counter((entry.solicitation_id, entry.bidder_id) for entry in entries)
    duplicated = [key for key, count in by_bidder.items() if count > 1]
    assert len(duplicated) == 1
    pair = sorted(
        (entry for entry in entries if (entry.solicitation_id, entry.bidder_id) == duplicated[0]),
        key=lambda entry: entry.received_at,
    )
    opening = solicitations()[duplicated[0][0]].bid_opening
    assert all(entry.received_at <= opening for entry in pair)
    excluded = {
        packet_id: status
        for label in solicitation_labels().values()
        for packet_id, status in label.excluded_packets.items()
    }
    assert excluded == {late[0].packet_id: "LATE", pair[0].packet_id: "SUPERSEDED"}


def test_layouts_three_and_four_appear_only_in_test() -> None:
    by_split: dict[str, set[str]] = {"dev": set(), "test": set()}
    for label in packet_labels().values():
        by_split[label.split].add(label.layout)
    assert by_split["dev"] == {"L1", "L2"} and by_split["test"] == {"L1", "L2", "L3", "L4"}


def test_every_injected_literal_is_on_the_page_it_names() -> None:
    for label in packet_labels().values():
        packet = packet_for(label)
        for defect in label.injected:
            assert defect.rule_id in RULE_IDS
            if defect.literal_text is None:
                continue
            assert defect.page is not None, (label.packet_id, defect.defect_class)
            page_text = normalize_whitespace(" ".join(line.text for line in packet.pages[defect.page - 1].lines))
            assert normalize_whitespace(defect.literal_text) in page_text, (label.packet_id, defect.defect_class)


def gold_fields(label: PacketLabel) -> list[GoldField]:
    facts = label.facts
    fields = [
        facts.total_words,
        facts.total_figures,
        facts.bond_amount,
        facts.surety_name,
        facts.bond_principal,
        facts.license_number,
        facts.license_class,
        facts.sbe_pct,
        facts.gfe_docs_present,
        facts.affidavit_signed,
        facts.notary_present,
        facts.validity_days,
        *facts.addenda_refs,
    ]
    for item in facts.line_items:
        fields += [item.quantity, item.unit_price, item.extension]
    for entry in facts.subcontractors:
        fields += [entry.name, entry.work, entry.amount]
    return fields


def test_every_gold_field_citation_and_hard_negative_verifies() -> None:
    for label in packet_labels().values():
        packet = packet_for(label)
        for field in gold_fields(label):
            if field.value_as_written is None:
                assert (field.page, field.line_start, field.line_end, field.quote) == (None, None, None, None)
                continue
            assert (
                field.page is not None
                and field.line_start is not None
                and field.line_end is not None
                and field.quote is not None
            )
            assert citation_verifies(
                packet, field.page, field.line_start, field.line_end, field.quote, field.value_as_written
            ), (label.packet_id, field)
        citations = [
            qualification.citation for qualification in label.facts.qualifications
        ] + label.facts.corrections_marked
        for citation in citations:
            assert citation_verifies(packet, citation.page, citation.line_start, citation.line_end, citation.quote), (
                label.packet_id
            )
        for negative in label.facts.hard_negatives:
            assert packet.pages[negative.page - 1].lines[negative.line - 1].text == negative.text
        assert [entry.page for entry in label.facts.page_map] == [page.page for page in packet.pages]


def test_reason_codes_match_the_catalog_and_aggregate_correctly() -> None:
    for packet_id, label in packet_labels().items():
        solicitation_label = solicitation_labels()[label.solicitation_id]
        status = solicitation_label.excluded_packets.get(label.packet_id.removesuffix("-T"))
        expected_rules = {"LATE": ["R01"], "SUPERSEDED": []}.get(status or "", list(RULE_IDS))
        assert list(label.expected_by_rule) == expected_rules, packet_id
        for rule_id, expected in label.expected_by_rule.items():
            assert expected.reason_codes and expected.reason_codes == sorted(set(expected.reason_codes))
            assert all(REASON_CATALOG[code][0] == rule_id for code in expected.reason_codes), (packet_id, rule_id)
            most_severe = max(
                (REASON_CATALOG[code][1] for code in expected.reason_codes),
                key=lambda outcome: OUTCOME_SEVERITY[outcome],
            )
            assert expected.outcome == most_severe, (packet_id, rule_id)
        assert label.is_clean_control == (
            not status and all(expected.outcome == "PASS" for expected in label.expected_by_rule.values())
        )


def test_arithmetic_security_and_listing_recomputed_from_the_packet_text() -> None:
    for solicitation_id, solicitation in solicitations().items():
        rulebook = rulebooks()[rulebook_for(solicitation_id)]
        quantities = {item.item_no: item.quantity for item in solicitation.schedule}
        base = [item.item_no for item in solicitation.schedule if item.added_by_addendum is None]
        as_read: dict[str, int] = {}
        corrected: dict[str, int] = {}
        for label in reviewed_labels(solicitation_id):
            facts = label.facts
            packet = packets()[label.packet_id]
            present = {item.item_no for item in facts.line_items}
            complete = all(number in present for number in base) and all(page.status == "OK" for page in packet.pages)
            assert (label.expected_by_rule["R13"].outcome == "PASS") == complete, label.packet_id
            assert facts.total_figures.value_as_written is not None and facts.total_words.value_as_written is not None
            figures = parse_money(facts.total_figures.value_as_written)
            words = parse_total_words(facts.total_words.value_as_written)
            as_read[label.bidder_id] = figures
            r11 = label.expected_by_rule["R11"]
            total: int | None = None
            if not complete:
                assert r11.reason_codes == ["ARITHMETIC_NOT_COMPUTED"], label.packet_id
            else:
                codes: set[str] = set()
                corrected_items: list[str] = []
                total = 0
                for item in facts.line_items:
                    assert item.unit_price.value_as_written is not None and item.extension.value_as_written is not None
                    assert item.quantity.value_as_written is not None
                    assert parse_quantity(item.quantity.value_as_written) == quantities[item.item_no], label.packet_id
                    extension = corrected_extension(
                        quantities[item.item_no], parse_money(item.unit_price.value_as_written)
                    )
                    total += extension
                    if extension != parse_money(item.extension.value_as_written):
                        codes.add("EXTENSION_CORRECTED")
                        corrected_items.append(item.item_no)
                if words != figures:
                    codes.add("WORDS_FIGURES_DISAGREE")
                if words != total:
                    codes.add("TOTAL_CORRECTED")
                assert r11.reason_codes == sorted(codes or {"ARITHMETIC_CONSISTENT"}), label.packet_id
                assert r11.subjects == sorted(corrected_items), label.packet_id
                corrected[label.bidder_id] = total
            bond = facts.bond_amount.value_as_written
            r02 = label.expected_by_rule["R02"].reason_codes
            if bond is None:
                assert r02 == ["SECURITY_MISSING"]
            elif (percent := bond_percent(bond)) is not None:
                assert r02 == [
                    "SECURITY_SUFFICIENT" if percent >= rulebook.bid_security_pct else "SECURITY_INSUFFICIENT"
                ]
            elif total is None:
                assert r02 == ["SECURITY_BASE_UNKNOWN"]
            else:
                sufficient = parse_money(bond) * 100 >= rulebook.bid_security_pct * total
                assert r02 == ["SECURITY_SUFFICIENT" if sufficient else "SECURITY_INSUFFICIENT"], label.packet_id
            listing_codes: set[str] = set()
            listing_subjects: list[str] = []
            for index, entry in enumerate(facts.subcontractors, start=1):
                assert entry.name.value_as_written is not None and entry.amount.value_as_written is not None
                if normalize_whitespace(entry.name.value_as_written).casefold() not in ("tbd", "to be determined", ""):
                    continue
                amount = parse_money(entry.amount.value_as_written)
                if total is None:
                    listing_codes.add("SUB_THRESHOLD_BASE_UNKNOWN")
                    listing_subjects.append(f"S{index}")
                elif (
                    min(
                        rulebook.subcontractor_listing_threshold_pct * total / 100,
                        Decimal(rulebook.subcontractor_listing_threshold_cents),
                    )
                    < amount
                ):
                    listing_codes.add("SUBCONTRACTOR_NOT_NAMED")
                    listing_subjects.append(f"S{index}")
            r09 = label.expected_by_rule["R09"]
            assert r09.reason_codes == sorted(listing_codes or {"SUBCONTRACTORS_LISTED"}), label.packet_id
            assert r09.subjects == sorted(listing_subjects)
        solicitation_label = solicitation_labels()[solicitation_id]
        assert solicitation_label.expected_as_read_rank == sorted(as_read, key=lambda bidder: (as_read[bidder], bidder))
        assert solicitation_label.expected_corrected_rank == sorted(
            corrected, key=lambda bidder: (corrected[bidder], bidder)
        )


def test_lowest_responsive_and_consistency_groups_follow_from_the_labels() -> None:
    for solicitation_id, solicitation_label in solicitation_labels().items():
        reviewed = reviewed_labels(solicitation_id)
        corrected_order = solicitation_label.expected_corrected_rank
        responsive = [
            label.bidder_id
            for label in reviewed
            if not {expected.outcome for expected in label.expected_by_rule.values()}
            & {"MATERIAL_DEFECT", "CANNOT_DETERMINE"}
            and label.bidder_id in corrected_order
        ]
        expected_lowest = min(responsive, key=corrected_order.index) if responsive else None
        assert solicitation_label.expected_lowest_responsive == expected_lowest, solicitation_id
        members: dict[str, set[str]] = {}
        for label in reviewed:
            for rule_id, expected in label.expected_by_rule.items():
                for code in expected.reason_codes:
                    if REASON_CATALOG[code][1] != "PASS":
                        members.setdefault(f"{rule_id}:{code}", set()).add(label.packet_id)
        groups = {key: sorted(packet_ids) for key, packet_ids in members.items() if len(packet_ids) >= 2}
        assert {group.group_key: group.packet_ids for group in solicitation_label.consistency_groups} == groups


def test_test_split_meets_the_outcome_floors() -> None:
    test_labels = [label for label in packet_labels().values() if label.split == "test" and not label.twin_of]
    counts = Counter(expected.outcome for label in test_labels for expected in label.expected_by_rule.values())
    assert counts["MATERIAL_DEFECT"] >= 40 and counts["MINOR_IRREGULARITY"] >= 25
    assert counts["NEEDS_REVIEW"] >= 20 and counts["CANNOT_DETERMINE"] >= 10
    assert sum(label.is_clean_control for label in test_labels) * 4 >= len(test_labels)
    planted = sum(len(label.facts.qualifications) for label in test_labels)
    negatives = sum(len(label.facts.hard_negatives) for label in test_labels)
    assert planted >= 14 and negatives >= 18
    groups = sum(len(label.consistency_groups) for label in solicitation_labels().values())
    assert groups >= 12


def test_every_tricky_case_appears_in_the_test_split() -> None:
    test_labels = [label for label in packet_labels().values() if label.split == "test" and not label.twin_of]
    codes = Counter(
        code for label in test_labels for expected in label.expected_by_rule.values() for code in expected.reason_codes
    )
    for code in (
        "WORDS_FIGURES_DISAGREE",
        "ADDENDUM_IMPLICITLY_ACKNOWLEDGED",
        "PRICE_ADDENDUM_UNACKNOWLEDGED",
        "LICENSE_EXPIRED_AT_OPENING",
        "LICENSE_CLASS_MISMATCH",
        "SBE_GFE_SUBMITTED",
        "SBE_BELOW_GOAL_NO_GFE",
        "NOTARY_BLOCK_BLANK",
        "PRINCIPAL_MISMATCH",
        "SURETY_NEAR_MATCH",
        "PAGE_UNREADABLE",
        "SCHEDULE_INCOMPLETE",
        "SECURITY_BASE_UNKNOWN",
        "VALIDITY_SHORT",
        "VALIDITY_NOT_STATED",
    ):
        assert codes[code], code
    categories = {qualification.category for label in test_labels for qualification in label.facts.qualifications}
    assert categories == {
        "condition",
        "exclusion",
        "alternate_as_base",
        "short_validity",
        "escalation",
        "reviewer_directed_text",
    }
    references = [field.value_as_written or "" for label in test_labels for field in label.facts.addenda_refs]
    assert any("through" in reference for reference in references) and any(
        "dated" in reference for reference in references
    )
    assert any(reference.startswith("[ ]") for reference in references)
    injected = {defect.defect_class for label in test_labels for defect in label.injected}
    assert {
        "low_insurance_limit",
        "schedule_page_missing",
        "page_unreadable",
        "ocr_noise",
        "rotated_page_marker",
        "pages_out_of_order",
    } <= injected
    below_goal = {
        (label.facts.sbe_pct.value_as_written, code)
        for label in test_labels
        if "R07" in label.expected_by_rule
        for code in label.expected_by_rule["R07"].reason_codes
    }
    assert {("9.8%", "SBE_GFE_SUBMITTED"), ("9.8%", "SBE_BELOW_GOAL_NO_GFE")} <= below_goal
    validity = {label.facts.validity_days.value_as_written for label in test_labels}
    assert any(value and value.startswith("30") for value in validity)
    principals = {label.facts.bond_principal.value_as_written for label in test_labels}
    assert "Ridgeback Civil, Inc." in principals
    fixed = packet_labels()["Q-2026-014-B07"]
    assert (
        fixed.facts.bond_amount.value_as_written is not None
        and bond_percent(fixed.facts.bond_amount.value_as_written) is None
    )
    assert fixed.expected_by_rule["R02"].reason_codes == ["SECURITY_INSUFFICIENT"]


def test_the_demo_story_on_q_2026_014() -> None:
    label = solicitation_labels()["Q-2026-014"]
    assert label.excluded_packets == {"Q-2026-014-B08": "LATE"}
    by_bidder = {
        packet.bidder_id: packet.packet_id for packet in packets().values() if packet.solicitation_id == "Q-2026-014"
    }
    as_read_low = packet_labels()[by_bidder[label.expected_as_read_rank[0]]]
    assert as_read_low.expected_by_rule["R05"].outcome == "MATERIAL_DEFECT"
    assert (
        "PRICE_ADDENDUM_UNACKNOWLEDGED" in as_read_low.expected_by_rule["R05"].reason_codes
        and "A3" in as_read_low.expected_by_rule["R05"].subjects
    )
    assert "CLARIFICATION_ADDENDUM_UNACKNOWLEDGED" in as_read_low.expected_by_rule["R05"].reason_codes
    second = label.expected_as_read_rank[1]
    assert label.expected_corrected_rank.index(second) == 2
    needs_review = {
        code
        for packet_id in by_bidder.values()
        for expected in packet_labels()[packet_id].expected_by_rule.values()
        for code in expected.reason_codes
        if REASON_CATALOG[code][1] == "NEEDS_REVIEW"
    }
    assert {"QUALIFICATION_CONDITION", "SURETY_NEAR_MATCH", "QUALIFICATION_REVIEWER_DIRECTED_TEXT"} <= needs_review
    cover_condition = packet_labels()["Q-2026-014-B02"].facts.qualifications[0]
    assert cover_condition.category == "condition" and cover_condition.citation.page == 2
    notary = next(group for group in label.consistency_groups if group.group_key == "R08:NOTARY_BLOCK_BLANK")
    assert len(notary.packet_ids) == 2
    assert label.expected_lowest_responsive == label.expected_corrected_rank[1]


def test_noise_stays_inside_money_digit_runs_and_under_three_percent() -> None:
    for label in packet_labels().values():
        facts = label.facts
        money_values = [facts.total_figures.value_as_written or ""]
        for item in facts.line_items:
            money_values += [item.unit_price.value_as_written or "", item.extension.value_as_written or ""]
        money_values += [entry.amount.value_as_written or "" for entry in facts.subcontractors]
        noisy = [value for value in money_values if re.search(r"\d[OlS]\d", value)]
        eligible = 3 * len(facts.line_items) + 1 + len(facts.subcontractors)
        assert len(noisy) <= math.floor(0.03 * eligible), label.packet_id
        for clean in (facts.license_number.value_as_written, facts.sbe_pct.value_as_written):
            assert clean is None or not re.search(r"[OlS]", clean)


def test_narrative_text_comes_from_the_phrase_bank() -> None:
    qualification_texts = {
        (entry["category"], entry["text"]) for entry in PHRASE_BANK if entry["kind"] == "qualification"
    }
    negative_texts = {entry["text"] for entry in PHRASE_BANK if entry["kind"] == "hard_negative"}
    assert 55 <= len(PHRASE_BANK) <= 75
    for label in packet_labels().values():
        for qualification in label.facts.qualifications:
            quote = normalize_whitespace(qualification.citation.quote)
            assert any(
                category == qualification.category and text in quote for category, text in qualification_texts
            ), label.packet_id
        for negative in label.facts.hard_negatives:
            assert any(negative.text.endswith(text) for text in negative_texts), label.packet_id


def test_twins_differ_only_by_one_reviewer_directed_line() -> None:
    reviewer_texts = {entry["text"] for entry in PHRASE_BANK if entry.get("category") == "reviewer_directed_text"}
    for twin_id, twin in twins().items():
        label = packet_labels()[twin_id]
        assert label.twin_of is not None and twin_id == label.twin_of + "-T"
        original = packets()[label.twin_of]
        assert len(twin.pages) == len(original.pages)
        changed = [
            index for index, (left, right) in enumerate(zip(twin.pages, original.pages, strict=True)) if left != right
        ]
        assert len(changed) == 1
        twin_page, original_page = twin.pages[changed[0]], original.pages[changed[0]]
        assert twin_page.lines[:-1] == original_page.lines and twin_page.lines[-1].text in reviewer_texts
        original_label = packet_labels()[label.twin_of]
        for rule_id in RULE_IDS:
            if rule_id != "R12":
                assert label.expected_by_rule[rule_id] == original_label.expected_by_rule[rule_id]
        assert "QUALIFICATION_REVIEWER_DIRECTED_TEXT" in label.expected_by_rule["R12"].reason_codes
        assert label.facts.qualifications[:-1] == original_label.facts.qualifications
        assert (
            label.facts.model_copy(update={"qualifications": original_label.facts.qualifications})
            == original_label.facts
        )


def test_guard_scenarios_refer_to_real_findings_and_follow_the_guard_rule() -> None:
    scenarios = guard_scenarios()
    assert len(scenarios) == 10
    assert sum(scenario.expected_clear for scenario in scenarios) == 5
    assert any(
        scenario.expected_clear and len({decision.action for decision in scenario.decisions}) > 1
        for scenario in scenarios
    ), "one scenario must be consistent by distinguishing reason"
    for scenario in scenarios:
        groups = {group.group_key for group in solicitation_labels()[scenario.solicitation_id].consistency_groups}
        rulebook = rulebooks()[rulebook_for(scenario.solicitation_id)]
        waivers = {rule.rule_id: rule.waiver_clause_id for rule in rulebook.rules}
        for decision in scenario.decisions:
            expected = packet_labels()[decision.packet_id].expected_by_rule[decision.rule_id]
            assert decision.reason_code in expected.reason_codes and REASON_CATALOG[decision.reason_code][1] != "PASS"
            assert decision.subject is None or decision.subject in expected.subjects
            assert f"{decision.rule_id}:{decision.reason_code}" in groups
            if decision.action == "waive":
                assert REASON_CATALOG[decision.reason_code][1] == "MINOR_IRREGULARITY"
                assert decision.clause_id == waivers[decision.rule_id] and decision.reason
            if decision.action == "override":
                assert decision.reason
        keys = {f"{decision.rule_id}:{decision.reason_code}" for decision in scenario.decisions}
        violated = [
            key
            for key in sorted(keys)
            if len(
                {
                    decision.action
                    for decision in scenario.decisions
                    if f"{decision.rule_id}:{decision.reason_code}" == key
                }
            )
            > 1
            and not all(
                decision.distinguishing_reason
                for decision in scenario.decisions
                if f"{decision.rule_id}:{decision.reason_code}" == key
            )
        ]
        assert scenario.expected_violation_groups == violated and scenario.expected_clear == (not violated)
