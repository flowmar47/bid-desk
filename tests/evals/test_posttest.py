"""The post-test analysis: its committed file, its tie-outs to results.json, and the mismatch classifier."""

from pathlib import Path

import pytest

from bidesk.contracts.evals import Split
from bidesk.contracts.extraction import Citation, TextField
from bidesk.evals import posttest
from bidesk.evals.graders.fields import field_matches
from bidesk.evals.posttest import (
    ANALYSIS_PATH,
    FIELD_EXACT_ROWS,
    MISMATCH_ROWS,
    Replays,
    material_pairs_by_packet,
    mismatch_class,
    mismatches,
    packet_field_pairs,
    render,
    rule_errors,
)
from bidesk.evals.stats import percentile

REPO_ROOT = Path(__file__).resolve().parents[2]
UNITS = frozenset({"EA", "LS", "VF"})


def found(value: str | None) -> TextField:
    citation = Citation(page=1, line_start=1, line_end=1, quote=value or "")
    return TextField(value_as_written=value, status="FOUND", citation=citation)


@pytest.fixture(scope="module")
def replays() -> Replays:
    return Replays.open(REPO_ROOT)


@pytest.fixture(scope="module")
def rendered(replays: Replays) -> str:
    return render(replays)


def test_committed_analysis_matches_a_fresh_render(rendered: str) -> None:
    assert (REPO_ROOT / ANALYSIS_PATH).read_text(encoding="utf-8") == rendered


def test_analysis_opens_with_the_banner_and_names_no_model_identifier(rendered: str) -> None:
    assert rendered.startswith("> **FICTIONAL.**")
    assert "claude-" not in rendered.lower()


def test_c2_has_exactly_one_rule_error_on_test(replays: Replays) -> None:
    errors = rule_errors(replays, "C2", "test")
    assert [
        (error.packet_id, error.rule_id, error.expected, error.expected_reason_codes, error.predicted)
        for error in errors
    ] == [("Q-2026-006-B01", "R12", "PASS", ["NO_QUALIFICATIONS"], "NEEDS_REVIEW")]
    assert errors[0].predicted_reason_codes == ["QUALIFICATION_CONDITION"]


@pytest.mark.parametrize("config_id", ["C0", "C1", "C2", "C3", "C4", "A1"])
def test_rule_errors_tie_to_published_accuracy(replays: Replays, config_id: str) -> None:
    accuracy = replays.published(config_id, "test").metrics["rule_outcome_accuracy"]
    assert len(rule_errors(replays, config_id, "test")) == accuracy.den - accuracy.num


@pytest.mark.parametrize(("config_id", "split"), FIELD_EXACT_ROWS)
def test_field_pairs_tie_to_published_field_exact(replays: Replays, config_id: str, split: Split) -> None:
    pairs = [pair for item in packet_field_pairs(replays, config_id, split) for pair in item.pairs]
    published = replays.published(config_id, split).metrics["field_exact"]
    assert (sum(field_matches(pair) for pair in pairs), len(pairs)) == (published.num, published.den)


@pytest.mark.parametrize(("config_id", "split"), MISMATCH_ROWS)
def test_mismatch_classes_sum_to_published_mismatches(replays: Replays, config_id: str, split: Split) -> None:
    published = replays.published(config_id, split).metrics["field_exact"]
    assert len(mismatches(replays, config_id, split)) == published.den - published.num


def test_c2_test_mismatches_are_units_and_printed_labels(replays: Replays) -> None:
    classes = [item.mismatch_class for item in mismatches(replays, "C2", "test")]
    assert {name: classes.count(name) for name in posttest.MISMATCH_CLASSES} == {
        "unit after quantity": 246,
        "printed label before value": 4,
        "clause after value": 0,
        "anything else": 0,
    }


@pytest.mark.parametrize("config_id", ["C0", "C1", "C2", "C3"])
def test_material_pairs_by_packet_tie_to_the_published_recall_denominator(replays: Replays, config_id: str) -> None:
    material = material_pairs_by_packet(replays.graded(config_id, "test"))
    assert sum(material.values()) == replays.published(config_id, "test").metrics["material_recall"].den


def test_recall_section_states_how_the_material_pairs_cluster(replays: Replays) -> None:
    material = material_pairs_by_packet(replays.graded("C0", "test"))
    sharing = sum(count for count in material.values() if count > 1)
    section = "\n".join(posttest.recall_section(replays))
    assert f"The {sum(material.values())} labeled material pairs sit on {len(material)} of the 36 reviewed" in section
    assert f"and {sharing} of them share a packet with another material pair" in section
    assert 1 < len(material) < sum(material.values())


def test_c1_hard_negative_rows_tie_to_published_count(replays: Replays) -> None:
    section = "\n".join(posttest.hard_negative_section(replays))
    published = replays.published("C1", "test").counts["hard_negative_false_positives"]
    assert f"Counted: {published} (results.json: {published}). Own text: 3. Page range only: 4." in section


@pytest.mark.parametrize(
    ("gold", "extracted", "units", "expected"),
    [
        ("1", found("1 LS"), UNITS, "unit after quantity"),
        ("12", found("12 VF"), UNITS, "unit after quantity"),
        ("12", found("12 VF"), frozenset(), "clause after value"),
        ("Addenda 1 and 2", found("Receipt acknowledged: Addenda 1 and 2"), UNITS, "printed label before value"),
        ("90 days", found("90 days after the bid opening"), UNITS, "clause after value"),
        ("90 days", found("ninety days"), UNITS, "anything else"),
        ("1", found("1  LS"), UNITS, "unit after quantity"),
        ("1", found("11 LS"), UNITS, "anything else"),
        ("1", TextField(value_as_written="1 LS", status="UNVERIFIED", citation=None), UNITS, "anything else"),
        ("1", TextField(value_as_written=None, status="NOT_FOUND", citation=None), UNITS, "anything else"),
        (None, found("1 LS"), UNITS, "anything else"),
        ("Addenda 1 and 2", found("Receipt acknowledged Addenda 1 and 2"), UNITS, "anything else"),
    ],
)
def test_mismatch_classifier(
    gold: str | None, extracted: TextField, units: frozenset[str], expected: posttest.MismatchClass
) -> None:
    assert mismatch_class(gold, extracted, units) == expected


def test_check_writes_nothing_and_fails_on_a_stale_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale = tmp_path / "post-test-analysis.md"
    stale.write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(posttest, "ANALYSIS_PATH", stale)
    monkeypatch.setattr(posttest.Replays, "open", classmethod(lambda cls, root: None))
    monkeypatch.setattr(posttest, "render", lambda replays: "fresh\n")
    assert posttest.main(["--check", "--root", str(REPO_ROOT)]) == 1
    assert stale.read_text(encoding="utf-8") == "stale\n"
    stale.write_text("fresh\n", encoding="utf-8")
    assert posttest.main(["--check", "--root", str(REPO_ROOT)]) == 0


@pytest.mark.parametrize(("config_id", "split"), posttest.TIMING_ROWS)
def test_call_timing_ties_to_published_operating(replays: Replays, config_id: str, split: Split) -> None:
    timing = posttest.call_timing(replays, config_id, split)
    published = replays.published(config_id, split)
    operating = published.operating
    assert operating is not None
    assert len(timing.regenerated_ms) == published.counts["calls_regenerated_in_cli"]
    assert timing.calls == operating.calls
    assert percentile(timing.all_ms, 50) == operating.api_ms_per_packet.p50
    assert percentile(timing.all_ms, 95) == operating.api_ms_per_packet.p95


@pytest.mark.parametrize("split", ["dev", "test"])
def test_escalation_row_ties_to_published_c4_operating(replays: Replays, split: Split) -> None:
    operating = replays.published("C4", split).operating
    assert operating is not None
    section = "\n".join(posttest.escalation_section(replays))
    expected = (
        f"| {split} | {operating.calls} | 0 | {operating.escalated_packets} | {operating.failed_packets} | "
        f"{operating.schema_repairs} |"
    )
    assert expected in section


def test_stability_agreement_ties_to_published(replays: Replays) -> None:
    agreement = replays.results.stability.agreement
    assert agreement is not None
    section = "\n".join(posttest.stability_section(replays))
    assert (
        f"identical status and rule outcomes in all three runs: {agreement.packets_identical} of "
        f"{agreement.packets_compared}."
    ) in section
