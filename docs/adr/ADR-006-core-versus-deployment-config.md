# ADR-006: Core versus deployment configuration

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

**Status:** Accepted.

## Context

The purchasing code changes. The fictional amendment effective March 1, 2026 ([`deployments/quillfield/policy/amendment_2026-04.md`](../../deployments/quillfield/policy/amendment_2026-04.md)) raised bid security from 5% to 10% and lowered the subcontractor listing threshold. Solicitations that opened before that date are still reviewed, and protested, under the old text. So two rulebooks are in force at once, selected by opening date. City staff own policy values and clause text. Rule logic needs engineering review and tests.

## Decision

Parameters and text live in [`deployments/quillfield/`](../../deployments/quillfield/). Logic lives in `src/bidesk/`.

| Deployment configuration | Core code |
|---|---|
| `rules/effective_dates.yaml`: revision, file, `effective_from`, `effective_to` | Rules R01–R14 ([`src/bidesk/core/rules/`](../../src/bidesk/core/rules/)) |
| One YAML per revision: `bid_security_pct`, `subcontractor_listing_threshold_pct`, `subcontractor_listing_threshold_cents`, `surety_near_match_max_distance`, clause text, each rule's clause id and waiver clause id | `REASON_CATALOG`: reason code to rule and outcome ([`src/bidesk/contracts/rules.py`](../../src/bidesk/contracts/rules.py)) |
| `registers/`: dated surety register snapshots with an index, and the license file | Explanation templates ([`src/bidesk/templates/explanations.yaml`](../../src/bidesk/templates/explanations.yaml)) |
| `policy/`: the prose the clause texts quote | Parsers, citation verifier, guard, memo, prompts and extraction schema |

**Selection** ([`src/bidesk/core/rulebook.py`](../../src/bidesk/core/rulebook.py)). `load_rulebook` picks the entries whose `effective_from` is on or before the opening date and whose `effective_to` is empty or on or after it. Both bounds are inclusive. Zero matches, or overlapping matches, raise `NoRulebookInEffect`; there is no fallback. The selected file's `revision` must equal the table's, or loading raises. The file's own dates are not compared with the table. The surety snapshot in effect is the one with the latest `effective_from` on or before the opening date; with none, loading raises `NoSuretySnapshotInEffect`. A license date outside every period reads as EXPIRED.

**Strict contract.** The `Rulebook` model forbids unknown keys. Percentages are decimals in percent units, written as quoted strings. A rule with no spec in the rulebook raises an error when a result is built.

**Per-solicitation parameters** live in `data/solicitations/<id>.json`, not in the rulebook: the schedule, addenda, SBE goal, license class and required validity days ([`src/bidesk/contracts/packet.py`](../../src/bidesk/contracts/packet.py)).

**Traceability.** Each worksheet records its rulebook revision, and the memo refuses a rulebook with a different revision. `results.json` carries a rule-inputs digest over every file under `deployments/quillfield/`, the solicitations and the receipt log, and `evals/baseline.json` freezes it.

## Consequences

- A threshold or clause-text change is a new rulebook revision and a new row in the effective-date table, with no change under `src/`. The procedure is in [09-handoff.md](../engagement/09-handoff.md).
- [`tests/synth/test_synth_policy.py`](../../tests/synth/test_synth_policy.py) pins the Quillfield values: both revisions' dates and thresholds, the rule list, the waiver map, the clause count, the number of policy documents, and verbatim clause text in the policy prose. A YAML change fails `make check` until an engineer updates those tests and contracts.md section 7. This is the review gate.
- The rulebook is not in the prompt, so a rulebook change by itself does not invalidate recordings. In this repo's synthetic corpus, though, the generator writes bid-security amounts from the rulebook in effect, so a change that covers an existing solicitation's opening date can rewrite its packets and make their recordings stale. A rulebook change can also change outcomes. Either way it changes the frozen rule-inputs digest, so `bidesk eval --gate` fails until someone reviews the moved numbers and re-freezes the baseline on purpose.
- This is not multi-tenant. The deployment name `quillfield` is hard-coded in [`src/bidesk/core/sources.py`](../../src/bidesk/core/sources.py). Reason codes, outcomes and explanation text are core. A second city with different rules needs code.
- Making a rule waivable is not a YAML change in practice. `waive` applies only to MINOR_IRREGULARITY outcomes, and outcomes come from `REASON_CATALOG`.
- In this repository the registers and `data/` are generator output from `synth/`. A determinism test fails on hand edits. In a real deployment the city would maintain the registers, and the license check would call the state board.

## Alternatives considered

- **Thresholds as Python constants.** Rejected. Every amendment would need a code release, and staff could not read or propose values without an engineer.
- **One rulebook edited in place.** Rejected. Solicitations opened before the amendment must still be reviewed under the old revision.
- **Rule logic in YAML.** Rejected; see [ADR-001](ADR-001-rules-in-code.md).
- **Configuration in a database edited through a UI.** Out of scope. Git history and pull-request review already give a change record.
