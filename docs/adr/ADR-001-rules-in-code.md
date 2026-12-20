# ADR-001: Rules in code, not the model

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

**Status:** Accepted.

## Context

The Procurement Manager first asked for a system that auto-rejects non-responsive bids. Discovery ([01-discovery-notes.md](../engagement/01-discovery-notes.md)) turned up three constraints. All three are customer-reported:

- Under the fictional Quillfield Purchasing Code (QPC-3.01), each responsiveness determination and each waiver is a discretionary act of the purchasing agent. Each one must be reproducible at a protest hearing.
- The one sustained protest in the file came from a rule applied two ways. Arithmetic correction was done differently for two bidders.
- Finding pages took more review time than judging them.

A model that reads a packet and returns "responsive" can answer differently on another run. It cannot show which clause produced the answer. It cannot be re-run at a hearing and give the same result.

## Decision

The model transcribes. Code decides what the transcription means under the rules.

| Step | Code | What it does |
|---|---|---|
| Extraction | [`src/bidesk/core/extract.py`](../../src/bidesk/core/extract.py), [`src/bidesk/core/prompts/`](../../src/bidesk/core/prompts/) | One structured call per operative packet, with at most one schema-repair retry. Each field comes back as written, with page, line range and verbatim quote. Conditional language comes back as qualifications. |
| Citation check | [`src/bidesk/core/citations.py`](../../src/bidesk/core/citations.py) | A FOUND field whose quote does not check out becomes UNVERIFIED ([ADR-002](ADR-002-citations-by-exact-substring.md)). |
| Parsing | [`src/bidesk/core/parsers.py`](../../src/bidesk/core/parsers.py) | Turns written money, percentages, days and totals in words into values. A value that does not parse is unverified for the rule that reads it. |
| Rules R01–R14 | [`src/bidesk/core/rules/engine.py`](../../src/bidesk/core/rules/engine.py) | Pure Python functions. Each result carries one reason code. |
| Reason codes | `REASON_CATALOG` in [`src/bidesk/contracts/rules.py`](../../src/bidesk/contracts/rules.py) | Each code maps to exactly one rule and one outcome. |
| Clauses and thresholds | [`deployments/quillfield/rules/`](../../deployments/quillfield/rules/) | Clause id, waiver clause id, bid security percent, subcontractor listing thresholds and surety near-match distance, per rulebook revision ([ADR-006](ADR-006-core-versus-deployment-config.md)). |
| Explanations | [`src/bidesk/templates/explanations.yaml`](../../src/bidesk/templates/explanations.yaml) | One template per reason code. An undefined template variable raises an error. |
| Tabulation | [`src/bidesk/core/assembly.py`](../../src/bidesk/core/assembly.py) | As-read and corrected totals and ranks. R11 applies the arithmetic precedence of ITB-12 one way for every bidder. |

The five outcomes are PASS, MATERIAL_DEFECT, MINOR_IRREGULARITY, NEEDS_REVIEW and CANNOT_DETERMINE. NOT_FOUND means the model says the item is absent. UNVERIFIED means the evidence could not be checked. The two lead to different outcomes, and neither can produce PASS on its own rule ([contracts.md](../design/contracts.md) section 5).

The prompt contains no rulebook and asks for no judgment. The model sees the packet text plus the solicitation's title, addenda and schedule item numbers ([`src/bidesk/core/prompts/context.py`](../../src/bidesk/core/prompts/context.py)).

## Consequences

- Every finding traces from rule to clause to cited line to the recording that supplied the quote. Re-running the rules on the same transcription gives the same outcomes.
- The C-oracle configuration runs gold facts through the same engine. This tests the rules apart from extraction.
- A wrong transcription becomes a wrong outcome, so extraction quality is what the eval measures. Results are in [05-eval-report.md](../engagement/05-eval-report.md).
- A rule change is a code change with tests. It cannot be made by editing a prompt.
- The rules cover what R01–R14 encode. Anything else reaches the officer only as a qualification under R12, or not at all.

## Alternatives considered

- **The model returns outcomes.** Rejected for the reasons in Context. Its answers would also be the thing a protest attacks.
- **The model proposes outcomes and code checks them.** Rejected. Code that can check an outcome can compute it, and two sources of outcomes would need a tie-break.
- **Rules in a configurable expression language.** Rejected. Logic such as ITB-12 arithmetic precedence and duplicate-row agreement would become untyped, lightly tested code in YAML. Only parameters and clause text live in YAML.
