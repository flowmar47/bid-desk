import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from bidesk.contracts.base import GENESIS_HASH
from bidesk.contracts.results import DecisionInput, StaleWorksheet, decision_digest
from bidesk.core.decisions import DecisionLog, DecisionLogCorrupt, InvalidDecision, current_decisions
from tests.core_decisions.decision_builders import (
    NOTARY_BLUEFIN,
    NOTARY_GRANITE,
    OFFICER,
    PRINCIPAL_BLUEFIN,
    VALIDITY_GRANITE,
    WAIVER_CLAUSE,
    decide,
    review_worksheet,
)

TS = datetime(2026, 3, 12, 9, 30, 15, 123456, tzinfo=timezone(timedelta(hours=-7)))


def test_review_worksheet_has_the_expected_findings() -> None:
    assert [finding.finding_id for finding in review_worksheet().findings] == [
        PRINCIPAL_BLUEFIN,
        NOTARY_BLUEFIN,
        NOTARY_GRANITE,
        VALIDITY_GRANITE,
    ]


def test_append_chains_hashes_and_round_trips(tmp_path: Path) -> None:
    worksheet = review_worksheet()
    log = DecisionLog(tmp_path / "nested" / "decisions.jsonl")
    first = log.append(worksheet, decide(VALIDITY_GRANITE), ts=TS)
    second = log.append(
        worksheet, decide(NOTARY_GRANITE, "waive", clause=WAIVER_CLAUSE, reason="Notarized copy on file.")
    )
    assert first.prev_hash == GENESIS_HASH
    assert second.prev_hash == first.hash
    assert first.hash == decision_digest(first.model_dump(mode="json", exclude={"hash"}))
    assert first.worksheet_hash == worksheet.worksheet_hash
    assert second.ts.tzinfo is not None
    reopened = DecisionLog(log.path)
    assert reopened.entries() == [first, second]
    assert reopened.entries()[0].ts == TS
    assert reopened.verify_chain()
    assert len(log.path.read_text().splitlines()) == 2


def test_empty_log_verifies(tmp_path: Path) -> None:
    log = DecisionLog(tmp_path / "decisions.jsonl")
    assert log.entries() == []
    assert log.verify_chain()


def three_entry_log(tmp_path: Path) -> DecisionLog:
    worksheet = review_worksheet()
    log = DecisionLog(tmp_path / "decisions.jsonl")
    log.append(worksheet, decide(VALIDITY_GRANITE), ts=TS)
    log.append(worksheet, decide(PRINCIPAL_BLUEFIN, "override", reason="Same entity, trade name."), ts=TS)
    log.append(worksheet, decide(NOTARY_GRANITE, "confirm"), ts=TS)
    return log


def test_chain_detects_an_edited_entry(tmp_path: Path) -> None:
    log = three_entry_log(tmp_path)
    lines = log.path.read_text().splitlines()
    edited = json.loads(lines[1])
    edited["reason"] = "Approved by phone."
    log.path.write_text("\n".join([lines[0], json.dumps(edited), lines[2]]) + "\n")
    assert not log.verify_chain()


def test_chain_detects_reordered_entries(tmp_path: Path) -> None:
    log = three_entry_log(tmp_path)
    first, second, third = log.path.read_text().splitlines()
    log.path.write_text("\n".join([first, third, second]) + "\n")
    assert not log.verify_chain()


def test_chain_detects_a_forged_prev_hash_with_a_recomputed_hash(tmp_path: Path) -> None:
    log = three_entry_log(tmp_path)
    lines = log.path.read_text().splitlines()
    forged = json.loads(lines[2])
    forged["prev_hash"] = "f" * 64
    forged["hash"] = decision_digest({key: value for key, value in forged.items() if key != "hash"})
    log.path.write_text("\n".join([*lines[:2], json.dumps(forged)]) + "\n")
    assert not log.verify_chain()


def test_chain_rejects_a_malformed_line_and_append_refuses(tmp_path: Path) -> None:
    log = three_entry_log(tmp_path)
    with log.path.open("a") as handle:
        handle.write("{not json\n")
    assert not log.verify_chain()
    with pytest.raises(DecisionLogCorrupt):
        log.entries()
    with pytest.raises(DecisionLogCorrupt):
        log.append(review_worksheet(), decide(NOTARY_BLUEFIN))


def test_append_refuses_a_broken_chain(tmp_path: Path) -> None:
    log = three_entry_log(tmp_path)
    first, _dropped, third = log.path.read_text().splitlines()
    log.path.write_text("\n".join([first, third]) + "\n")
    with pytest.raises(DecisionLogCorrupt):
        log.append(review_worksheet(), decide(NOTARY_BLUEFIN))


INVALID = [
    (decide("P-GRANITE/R99/NOPE"), "no finding"),
    (decide(VALIDITY_GRANITE, "waive", clause=WAIVER_CLAUSE, reason="Short is fine."), "only a MINOR_IRREGULARITY"),
    (decide(NOTARY_GRANITE, "waive", clause="QPC-8.1", reason="Copy on file."), "must cite clause QPC-9.2"),
    (decide(NOTARY_GRANITE, "waive", reason="Copy on file."), "must cite clause QPC-9.2"),
    (decide(NOTARY_GRANITE, "waive", clause=WAIVER_CLAUSE), "requires a reason"),
    (decide(NOTARY_GRANITE, "waive", clause=WAIVER_CLAUSE, reason="   "), "requires a reason"),
    (decide(PRINCIPAL_BLUEFIN, "override"), "requires a reason"),
    (decide(VALIDITY_GRANITE, officer_id="ada.lindqvist"), "officer_id must start"),
    (decide(VALIDITY_GRANITE, officer_id="officer:  "), "officer_id must start"),
    (decide(VALIDITY_GRANITE, proposer_id=OFFICER), "cannot also be the proposer"),
    (decide(VALIDITY_GRANITE, proposer_id="human:bob"), "proposer_id must be"),
    (decide(VALIDITY_GRANITE, proposer_id="assistant:"), "proposer_id must be"),
]


@pytest.mark.parametrize(("decision", "message"), INVALID)
def test_invalid_decisions_are_refused_and_not_logged(tmp_path: Path, decision: DecisionInput, message: str) -> None:
    log = DecisionLog(tmp_path / "decisions.jsonl")
    with pytest.raises(InvalidDecision, match=message):
        log.append(review_worksheet(), decision)
    assert log.entries() == []


def test_a_naive_timestamp_is_refused(tmp_path: Path) -> None:
    with pytest.raises(InvalidDecision, match="UTC offset"):
        DecisionLog(tmp_path / "decisions.jsonl").append(
            review_worksheet(), decide(VALIDITY_GRANITE), ts=datetime(2026, 3, 12)
        )


def test_assistant_proposals_are_accepted(tmp_path: Path) -> None:
    decision = DecisionLog(tmp_path / "decisions.jsonl").append(
        review_worksheet(), decide(VALIDITY_GRANITE, proposer_id="assistant:claude")
    )
    assert decision.proposer_id == "assistant:claude"


def test_appending_against_a_superseded_worksheet_is_stale(tmp_path: Path) -> None:
    original = review_worksheet("recording-1")
    rerun = review_worksheet("recording-2")
    log = DecisionLog(tmp_path / "decisions.jsonl")
    log.append(original, decide(VALIDITY_GRANITE))
    log.append(rerun, decide(VALIDITY_GRANITE, worksheet_hash=rerun.worksheet_hash))
    with pytest.raises(StaleWorksheet):
        log.append(original, decide(NOTARY_GRANITE))
    assert [entry.worksheet_hash for entry in log.entries()] == [original.worksheet_hash, rerun.worksheet_hash]
    assert [entry.finding_id for entry in log.for_worksheet(rerun.worksheet_hash)] == [VALIDITY_GRANITE]


def test_current_decisions_take_the_latest_per_finding_for_the_current_hash(tmp_path: Path) -> None:
    original = review_worksheet("recording-1")
    rerun = review_worksheet("recording-2")
    log = DecisionLog(tmp_path / "decisions.jsonl")
    log.append(original, decide(NOTARY_GRANITE))
    log.append(rerun, decide(VALIDITY_GRANITE, worksheet_hash=rerun.worksheet_hash))
    latest = log.append(
        rerun,
        decide(
            VALIDITY_GRANITE, "override", reason="Validity extended by letter.", worksheet_hash=rerun.worksheet_hash
        ),
    )
    current = current_decisions(rerun, log.entries())
    assert current == {VALIDITY_GRANITE: latest}
    assert current_decisions(original, log.entries()).keys() == {NOTARY_GRANITE}


def test_decision_timestamps_default_to_now_in_utc(tmp_path: Path) -> None:
    before = datetime.now(UTC)
    decision = DecisionLog(tmp_path / "decisions.jsonl").append(review_worksheet(), decide(VALIDITY_GRANITE))
    assert before <= decision.ts <= datetime.now(UTC)


def test_a_decision_made_from_another_worksheet_is_stale_even_on_an_empty_log(tmp_path: Path) -> None:
    reviewed = review_worksheet("recording-1")
    current = review_worksheet("recording-2")
    log = DecisionLog(tmp_path / "decisions.jsonl")
    with pytest.raises(StaleWorksheet, match="made from worksheet"):
        log.append(current, decide(VALIDITY_GRANITE, worksheet_hash=reviewed.worksheet_hash))
    assert log.entries() == []
