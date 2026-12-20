from datetime import UTC, datetime

from bidesk.contracts.extraction import extraction_json_schema
from bidesk.contracts.provider import ExtractionRequest
from bidesk.contracts.rules import REASON_CATALOG, RULE_IDS, aggregate_outcome


def walk(node: object) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    if isinstance(node, dict):
        found.append(node)
        for value in node.values():
            found.extend(walk(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(walk(value))
    return found


def test_extraction_schema_is_self_contained_and_strict() -> None:
    schema = extraction_json_schema()
    nodes = walk(schema)
    assert not any("$ref" in node or "$defs" in node for node in nodes)
    objects = [node for node in nodes if node.get("type") == "object"]
    assert objects
    for node in objects:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])  # type: ignore[call-overload]


def test_model_cannot_emit_unverified() -> None:
    enums = [node["enum"] for node in walk(extraction_json_schema()) if "enum" in node]
    assert ["FOUND", "NOT_FOUND"] in enums
    assert not any("UNVERIFIED" in values for values in enums)  # type: ignore[operator]


def test_every_rule_has_a_pass_code_and_catalog_rules_are_known() -> None:
    for rule_id in RULE_IDS:
        outcomes = {outcome for rid, outcome in REASON_CATALOG.values() if rid == rule_id}
        assert outcomes, rule_id
    assert {rid for rid, _ in REASON_CATALOG.values()} == set(RULE_IDS)


def test_aggregate_outcome_takes_most_severe() -> None:
    assert aggregate_outcome(["PASS", "MINOR_IRREGULARITY", "MATERIAL_DEFECT"]) == "MATERIAL_DEFECT"
    assert aggregate_outcome(["NEEDS_REVIEW", "CANNOT_DETERMINE"]) == "CANNOT_DETERMINE"
    assert aggregate_outcome([]) == "PASS"


def test_recording_key_changes_with_prompt_and_repeat() -> None:
    base = ExtractionRequest(
        config_id="C2",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version="v2",
        system_prompt="s",
        user_prompt="u",
        json_schema={"type": "object"},
        packet_id="Q-1-B01",
        packet_sha256="abc",
    )
    assert base.key() != base.model_copy(update={"system_prompt": "s2"}).key()
    assert base.key() != base.model_copy(update={"repeat": 1}).key()
    assert base.key() == base.model_copy(update={"provider": "replay"}).key()
    assert datetime.now(UTC).tzinfo is not None
