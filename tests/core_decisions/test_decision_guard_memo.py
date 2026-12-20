from datetime import UTC, datetime
from pathlib import Path

import pytest

from bidesk.contracts.results import Decision, DecisionInput, GuardBlocked, Worksheet
from bidesk.core.decisions import DecisionLog
from bidesk.core.guard import guard
from bidesk.core.memo import decided_statuses, draft_memo
from bidesk.core.worksheet_html import render_worksheet_html
from tests.core_decisions.decision_builders import (
    NOT_FOUND,
    NOTARY_BLUEFIN,
    NOTARY_GRANITE,
    PRINCIPAL_BLUEFIN,
    VALIDITY_GRANITE,
    WAIVER_CLAUSE,
    Scenario,
    assemble,
    bidder_scenario,
    decide,
    found,
    make_rulebook,
    older_rulebook,
    review_worksheet,
)

SIGNOFF = "officer:ada.lindqvist"
TS = datetime(2026, 3, 12, 16, 0, tzinfo=UTC)


def logged(tmp_path: Path, worksheet: Worksheet, decisions: list[DecisionInput]) -> list[Decision]:
    log = DecisionLog(tmp_path / "decisions.jsonl")
    for decision in decisions:
        log.append(worksheet, decision, ts=TS)
    return log.entries()


def consistent_decisions() -> list[DecisionInput]:
    return [
        decide(PRINCIPAL_BLUEFIN, "override", reason="Trade name of the same entity."),
        decide(NOTARY_BLUEFIN, "waive", clause=WAIVER_CLAUSE, reason="Notarized copy on file."),
        decide(NOTARY_GRANITE, "waive", clause=WAIVER_CLAUSE, reason="Notarized copy on file."),
        decide(VALIDITY_GRANITE, "confirm"),
    ]


def test_undecided_findings_block_in_worksheet_order() -> None:
    worksheet = review_worksheet()
    result = guard(worksheet, [])
    assert not result.clear
    assert result.undecided_finding_ids == [finding.finding_id for finding in worksheet.findings]
    assert result.violations == []


def test_consistent_decisions_clear_the_guard(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    result = guard(worksheet, logged(tmp_path, worksheet, consistent_decisions()))
    assert result.clear
    assert (result.undecided_finding_ids, result.failed_packet_ids, result.violations) == ([], [], [])


def test_mixed_actions_in_a_group_are_a_violation(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[2] = decide(NOTARY_GRANITE, "confirm")
    result = guard(worksheet, logged(tmp_path, worksheet, decisions))
    assert not result.clear
    [violation] = result.violations
    assert violation.group_key == "R08:NOTARY_BLOCK_BLANK"
    assert violation.finding_ids == [NOTARY_BLUEFIN, NOTARY_GRANITE]
    assert violation.actions == ["waive", "confirm"]
    assert "R08:NOTARY_BLOCK_BLANK" in violation.message and NOTARY_GRANITE in violation.message


def test_a_distinguishing_reason_on_every_decision_resolves_the_violation(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[1] = decide(
        NOTARY_BLUEFIN,
        "waive",
        clause=WAIVER_CLAUSE,
        reason="Copy on file.",
        distinguishing_reason="Notarized copy delivered.",
    )
    decisions[2] = decide(NOTARY_GRANITE, "confirm", distinguishing_reason="No notarized copy was ever provided.")
    assert guard(worksheet, logged(tmp_path, worksheet, decisions)).clear


def test_a_distinguishing_reason_on_only_one_side_is_not_enough(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[2] = decide(NOTARY_GRANITE, "confirm", distinguishing_reason="No notarized copy was ever provided.")
    assert [
        violation.group_key for violation in guard(worksheet, logged(tmp_path, worksheet, decisions)).violations
    ] == ["R08:NOTARY_BLOCK_BLANK"]


def test_a_blank_distinguishing_reason_does_not_count(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[1] = decide(NOTARY_BLUEFIN, "waive", clause=WAIVER_CLAUSE, reason="Copy.", distinguishing_reason="  ")
    decisions[2] = decide(NOTARY_GRANITE, "confirm", distinguishing_reason="Never provided.")
    assert len(guard(worksheet, logged(tmp_path, worksheet, decisions)).violations) == 1


def test_the_latest_decision_per_finding_is_the_one_judged(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = [*consistent_decisions()[:2], decide(NOTARY_GRANITE, "confirm"), *consistent_decisions()[2:]]
    assert guard(worksheet, logged(tmp_path, worksheet, decisions)).clear


def test_decisions_bound_to_an_old_worksheet_are_ignored(tmp_path: Path) -> None:
    original = review_worksheet("C-test")
    rerun = review_worksheet("C-rerun")
    result = guard(rerun, logged(tmp_path, original, consistent_decisions()))
    assert result.undecided_finding_ids == [finding.finding_id for finding in rerun.findings]


def test_failed_packets_block_the_guard() -> None:
    clean = bidder_scenario(
        "P-GRANITE",
        "B-GRANITE",
        "Granite Ledger Co",
        total="$125,000.00",
        words="One Hundred Twenty-Five Thousand Dollars and No Cents",
    )
    failed = bidder_scenario(
        "P-DUNE", "B-DUNE", "Dune Air", total="$100,000.00", words="One Hundred Thousand Dollars and No Cents"
    )
    result = guard(assemble([clean, failed], failed=frozenset({"P-DUNE"})), [])
    assert (result.clear, result.failed_packet_ids, result.undecided_finding_ids) == (False, ["P-DUNE"], [])


# The memo.


def test_memo_is_blocked_until_the_guard_is_clear() -> None:
    with pytest.raises(GuardBlocked) as blocked:
        draft_memo(review_worksheet(), [], signoff=SIGNOFF, rulebook=make_rulebook())
    assert len(blocked.value.result.undecided_finding_ids) == 4


def test_memo_names_the_lowest_total_with_no_confirmed_finding(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = logged(tmp_path, worksheet, consistent_decisions())
    memo = draft_memo(worksheet, decisions, signoff=SIGNOFF, rulebook=make_rulebook())
    assert memo.startswith("> **FICTIONAL.**")
    assert "*FICTIONAL. Generated by bid-desk" in memo and memo.rstrip().endswith("procurement\nrecord.*")
    assert "Award to **Bluefin Mechanical** (`B-BLUEFIN`" in memo
    assert "**$120,000.00**" in memo
    for decision in consistent_decisions():
        assert f"`{decision.finding_id}`" in memo
    assert "| waive | QPC-9.2 (Waiver of minor irregularities) | Notarized copy on file." in memo
    assert "| confirm | QPC-10.1 (Rule R10) | — |" in memo
    assert f"Prepared for award by {SIGNOFF}." in memo
    assert memo == draft_memo(worksheet, decisions, signoff=SIGNOFF, rulebook=make_rulebook())


def test_a_confirmed_finding_moves_the_recommendation(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[0] = decide(PRINCIPAL_BLUEFIN, "confirm")
    memo = draft_memo(worksheet, logged(tmp_path, worksheet, decisions), signoff=SIGNOFF, rulebook=make_rulebook())
    assert "No reviewed bid is free of confirmed findings" in memo


def test_overriding_every_finding_recommends_the_lowest_bid(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[3] = decide(VALIDITY_GRANITE, "override", reason="Validity extended by letter.")
    decisions[0] = decide(PRINCIPAL_BLUEFIN, "confirm")
    memo = draft_memo(worksheet, logged(tmp_path, worksheet, decisions), signoff=SIGNOFF, rulebook=make_rulebook())
    assert "Award to **Granite Ledger Co**" in memo and "**$125,000.00**" in memo


@pytest.mark.parametrize("signoff", ["   ", "Ada Lindqvist", "officer:", "officer:ada\n## Award to someone else"])
def test_memo_needs_an_officer_signoff(tmp_path: Path, signoff: str) -> None:
    worksheet = review_worksheet()
    decisions = logged(tmp_path, worksheet, consistent_decisions())
    with pytest.raises(ValueError, match="sign-off"):
        draft_memo(worksheet, decisions, signoff=signoff, rulebook=make_rulebook())


def test_memo_tabulation_shows_the_status_after_decisions(tmp_path: Path) -> None:
    """A confirmed minor irregularity makes the packet nonresponsive; an overridden material defect does not."""
    worksheet = review_worksheet()
    decisions = [
        decide(PRINCIPAL_BLUEFIN, "override", reason="Trade name of the same entity."),
        decide(NOTARY_BLUEFIN, "confirm", distinguishing_reason="No notarized copy was ever provided."),
        decide(
            NOTARY_GRANITE,
            "waive",
            clause=WAIVER_CLAUSE,
            reason="Notarized copy on file.",
            distinguishing_reason="Notarized copy delivered before opening.",
        ),
        decide(VALIDITY_GRANITE, "override", reason="Validity extended by letter."),
    ]
    memo = draft_memo(worksheet, logged(tmp_path, worksheet, decisions), signoff=SIGNOFF, rulebook=make_rulebook())
    assert "| 1 | Bluefin Mechanical | `P-BLUEFIN` | $120,000.00 | NONRESPONSIVE |" in memo
    assert "| 2 | Granite Ledger Co | `P-GRANITE` | $125,000.00 | RESPONSIVE |" in memo
    assert "NONRESPONSIVE_PROPOSED" not in memo
    assert "Award to **Granite Ledger Co**" in memo


def test_memo_names_a_reviewed_bid_whose_corrected_total_is_unknown(tmp_path: Path) -> None:
    clean = bidder_scenario(
        "P-GRANITE",
        "B-GRANITE",
        "Granite Ledger Co",
        total="$125,000.00",
        words="One Hundred Twenty-Five Thousand Dollars and No Cents",
    )
    unpriced = bidder_scenario(
        "P-BLUEFIN", "B-BLUEFIN", "Bluefin Mechanical", total="$120,000.00", words="One Hundred Twenty Thousand"
    ).with_extraction(total_figures=NOT_FOUND, total_words=NOT_FOUND)
    worksheet = assemble([clean, unpriced])
    [finding] = worksheet.findings
    override = decide(
        finding.finding_id, "override", reason="Total confirmed by letter.", worksheet_hash=worksheet.worksheet_hash
    )
    memo = draft_memo(worksheet, logged(tmp_path, worksheet, [override]), signoff=SIGNOFF, rulebook=make_rulebook())
    assert "Award to **Granite Ledger Co**" in memo
    assert "unknown corrected total, so they were not compared" in memo
    assert "- **Bluefin Mechanical** (`B-BLUEFIN`, packet `P-BLUEFIN`)" in memo


def test_decided_statuses_exclude_late_and_superseded_and_leave_failed_unreviewed() -> None:
    def scenario(packet_id: str, bidder_id: str) -> Scenario:
        return bidder_scenario(
            packet_id, bidder_id, bidder_id, total="$100,000.00", words="One Hundred Thousand Dollars and No Cents"
        )

    worksheet = assemble(
        [scenario("P-A", "B-A"), scenario("P-B", "B-B"), scenario("P-C", "B-C"), scenario("P-D", "B-D")],
        receipt_status={"P-B": "LATE", "P-C": "SUPERSEDED"},
        failed=frozenset({"P-D"}),
    )
    assert decided_statuses(worksheet, {}) == {
        "P-A": "RESPONSIVE",
        "P-B": "EXCLUDED",
        "P-C": "EXCLUDED",
        "P-D": "NOT_REVIEWED",
    }


def test_memo_refuses_a_different_rulebook(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = logged(tmp_path, worksheet, consistent_decisions())
    with pytest.raises(ValueError, match="QPC-2026-03"):
        draft_memo(worksheet, decisions, signoff=SIGNOFF, rulebook=older_rulebook())


def test_officer_text_cannot_break_the_memo_table(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    decisions = consistent_decisions()
    decisions[0] = decide(PRINCIPAL_BLUEFIN, "override", reason="Same entity.\n\n## Award to someone else | x")
    memo = draft_memo(worksheet, logged(tmp_path, worksheet, decisions), signoff=SIGNOFF, rulebook=make_rulebook())
    assert "\n## Award to someone else" not in memo
    assert "Same entity. ## Award to someone else / x" in memo


def test_memo_with_no_findings_says_so() -> None:
    clean = bidder_scenario(
        "P-GRANITE",
        "B-GRANITE",
        "Granite Ledger Co",
        total="$125,000.00",
        words="One Hundred Twenty-Five Thousand Dollars and No Cents",
    )
    memo = draft_memo(assemble([clean]), [], signoff=SIGNOFF, rulebook=make_rulebook())
    assert "The worksheet raised no findings." in memo
    assert "Award to **Granite Ledger Co**" in memo


# The HTML worksheet.

HOSTILE = '<script>alert("x")</script> Bluefin & Sons'


def hostile_worksheet() -> Worksheet:
    hostile = bidder_scenario(
        "P-BLUEFIN",
        "B-BLUEFIN",
        "Bluefin Mechanical",
        total="$120,000.00",
        words="One Hundred Twenty Thousand Dollars and No Cents",
    ).with_extraction(bond_principal=found(HOSTILE, 9), total_figures=found("$121,000.00", 2))
    return assemble([hostile])


def test_html_escapes_hostile_evidence_text() -> None:
    worksheet = hostile_worksheet()
    html = render_worksheet_html(worksheet, [], guard(worksheet, []))
    assert "<script>" not in html
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt; Bluefin &amp; Sons" in html
    assert "page 1, line 9" in html


def test_html_shows_tabulations_findings_guard_and_footer(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    blocked = render_worksheet_html(worksheet, [], guard(worksheet, []))
    assert "Award memo blocked." in blocked and "4 undecided finding(s)" in blocked
    decisions = logged(tmp_path, worksheet, consistent_decisions())
    clear = render_worksheet_html(worksheet, decisions, guard(worksheet, decisions))
    assert "Guard clear." in clear
    assert clear.count('class="finding"') == 4
    assert "$120,000.00" in clear and "$125,000.00" in clear
    assert "NOTARY_BLOCK_BLANK" in clear and "QPC-08.1" in clear and "waivable under QPC-9.2" in clear
    assert "Decision: <strong>waive</strong>" in clear
    assert clear.count("FICTIONAL") >= 2
    assert "</footer>" in clear


def test_html_shows_as_read_and_corrected_totals_side_by_side() -> None:
    worksheet = hostile_worksheet()
    html = render_worksheet_html(worksheet, [], guard(worksheet, []))
    assert "$121,000.00" in html and "$120,000.00" in html
