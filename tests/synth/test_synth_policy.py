"""The hand-written Quillfield policy documents and rulebooks."""

from datetime import date
from decimal import Decimal

from bidesk.contracts.rules import RULE_IDS
from tests.synth.synth_corpus_access import (
    DEPLOYMENT,
    effective_dates,
    normalize_whitespace,
    rulebooks,
    solicitation_labels,
    solicitations,
)

POLICY_DOCUMENTS = sorted((DEPLOYMENT / "policy").glob("*.md"))


def test_rulebooks_match_contracts_section_7() -> None:
    early, late = rulebooks()["QPC-2025-11"], rulebooks()["QPC-2026-03"]
    assert (early.effective_from, early.effective_to) == (date(2025, 11, 1), date(2026, 2, 28))
    assert (late.effective_from, late.effective_to) == (date(2026, 3, 1), None)
    assert (early.bid_security_pct, late.bid_security_pct) == (Decimal(5), Decimal(10))
    assert (early.subcontractor_listing_threshold_pct, early.subcontractor_listing_threshold_cents) == (
        Decimal(2),
        5_000_000,
    )
    assert (late.subcontractor_listing_threshold_pct, late.subcontractor_listing_threshold_cents) == (
        Decimal(1),
        2_500_000,
    )
    assert early.surety_near_match_max_distance == late.surety_near_match_max_distance == 5


def test_every_rule_cites_an_existing_clause_and_only_three_rules_are_waivable() -> None:
    for rulebook in rulebooks().values():
        clause_ids = {clause.clause_id for clause in rulebook.clauses}
        assert [rule.rule_id for rule in rulebook.rules] == list(RULE_IDS)
        assert all(rule.clause_id in clause_ids for rule in rulebook.rules)
        waivers = {rule.rule_id: rule.waiver_clause_id for rule in rulebook.rules if rule.waiver_clause_id}
        assert waivers == {"R05": "QPC-3.12", "R08": "QPC-3.13", "R11": "ITB-12"}
        assert all(waiver in clause_ids for waiver in waivers.values())
        assert len([clause_id for clause_id in clause_ids if clause_id.startswith("QPC-")]) == 14


def test_exactly_one_rulebook_is_in_effect_for_each_opening() -> None:
    for solicitation_id, solicitation in solicitations().items():
        opening = solicitation.bid_opening.date()
        matching = [
            entry
            for entry in effective_dates()
            if entry.effective_from <= opening and (entry.effective_to is None or entry.effective_to >= opening)
        ]
        assert len(matching) == 1, solicitation_id
        assert solicitation_labels()[solicitation_id].rulebook_revision == matching[0].revision


def test_every_clause_text_appears_verbatim_in_the_policy_documents() -> None:
    documents = normalize_whitespace(" ".join(path.read_text() for path in POLICY_DOCUMENTS))
    for rulebook in rulebooks().values():
        for clause in rulebook.clauses:
            assert normalize_whitespace(clause.text) in documents, (rulebook.revision, clause.clause_id)


def test_policy_documents_are_marked_fictional_and_not_legal_advice() -> None:
    assert len(POLICY_DOCUMENTS) == 3
    for path in POLICY_DOCUMENTS:
        text = path.read_text()
        assert "FICTIONAL" in text and "not legal advice" in text.lower(), path.name


def test_amendment_changes_security_and_listing_from_march_first() -> None:
    amendment = (DEPLOYMENT / "policy" / "amendment_2026-04.md").read_text()
    assert "March 1, 2026" in amendment
    for phrase in ("ten percent (10%)", "one percent (1%)", "twenty-five thousand dollars ($25,000)"):
        assert phrase in amendment


def test_itb_12_states_the_arithmetic_precedence_of_rule_r11() -> None:
    itb_12 = next(clause.text for clause in rulebooks()["QPC-2026-03"].clauses if clause.clause_id == "ITB-12")
    for phrase in (
        "the unit price governs",
        "rounded half up",
        "the words govern",
        "including items added by addendum",
        "the corrected total governs tabulation, award",
        "not binding",
    ):
        assert phrase in itb_12


def test_policy_and_narrative_text_stay_inside_the_fiction() -> None:
    texts = [path.read_text().lower() for path in POLICY_DOCUMENTS]
    texts.append((DEPLOYMENT.parent.parent / "synth" / "phrase_bank.yaml").read_text().lower())
    for text in texts:
        for banned in ("solar", "photovoltaic", "job application"):
            assert banned not in text
