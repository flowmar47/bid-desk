"""Builds every RuleResult: rule and outcome from REASON_CATALOG, clauses from the rulebook, text from templates."""

from collections.abc import Iterable
from functools import cache
from importlib.resources import files

import yaml
from jinja2 import Environment, StrictUndefined, Template
from pydantic import TypeAdapter

from bidesk.contracts.extraction import Citation
from bidesk.contracts.results import RuleResult
from bidesk.contracts.rules import REASON_CATALOG, Rulebook


@cache
def explanation_templates() -> dict[str, Template]:
    source = files("bidesk").joinpath("templates/explanations.yaml").read_text(encoding="utf-8")
    texts = TypeAdapter(dict[str, str]).validate_python(yaml.safe_load(source))
    environment = Environment(undefined=StrictUndefined, autoescape=False)
    return {reason_code: environment.from_string(text) for reason_code, text in texts.items()}


class ResultFactory:
    def __init__(self, rulebook: Rulebook) -> None:
        self._specs = {spec.rule_id: spec for spec in rulebook.rules}

    def result(
        self,
        reason_code: str,
        *,
        subject: str | None = None,
        evidence: Iterable[Citation] = (),
        **facts: str | None,
    ) -> RuleResult:
        rule_id, outcome = REASON_CATALOG[reason_code]
        spec = self._specs.get(rule_id)
        if spec is None:
            raise ValueError(f"the rulebook has no rule spec for {rule_id}")
        waiver_clause_id = spec.waiver_clause_id if outcome == "MINOR_IRREGULARITY" else None
        rendered = explanation_templates()[reason_code].render(
            clause=spec.clause_id, waiver_clause=waiver_clause_id, **facts
        )
        return RuleResult(
            rule_id=rule_id,
            clause_id=spec.clause_id,
            outcome=outcome,
            reason_code=reason_code,
            subject=subject,
            evidence=list(dict.fromkeys(evidence)),
            explanation=" ".join(rendered.split()),
            waiver_clause_id=waiver_clause_id,
        )
