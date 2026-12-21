# 00 Engagement brief

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

## Customer and problem

The City of Quillfield's procurement division reviews about 840 construction bid packets a year, at about 2.2 staff-hours per first pass, most of it spent finding pages and copying figures. Opening to award takes a median of 18 business days against a 10-day target. The one sustained protest in 24 months came from a rule applied two ways. All figures are customer-reported ([01-discovery-notes.md](01-discovery-notes.md)).

## Re-scope

The ask was to auto-reject non-responsive bids. Under the purchasing code every responsiveness call and waiver is the purchasing agent's discretionary act, and an automated rejection would be a protest ground of its own. The build became an evidence-first review desk where rules decide and an officer approves. One model call per packet transcribes cited facts, code verifies each quote and applies rules R01 to R14, an officer decides every finding, and an equal-treatment guard blocks the memo while like findings carry unlike decisions ([ADR-001](../adr/ADR-001-rules-in-code.md), [ADR-003](../adr/ADR-003-never-auto-reject.md), [ADR-004](../adr/ADR-004-solicitation-as-unit-and-equal-treatment-guard.md)). It is deploy-ready, not deployed.

## Results on the held-out test split

5 solicitations, 36 reviewed packets and 6 injection twins, graded once. C0 is a regex baseline with no model; C1 is the Haiku tier on prompt v1; C2 the Haiku tier on prompt v2; C3 the Sonnet tier on prompt v2. Cost is a list-price estimate. API time is the provider's time, not wall time.

| Test split | C0 | C1 | C2 | C3 |
|---|---|---|---|---|
| False PASS on material defects | 0 / 42 | 0 / 42 | 0 / 42 | 0 / 42 |
| Material-defect recall | 38 / 42 | 35 / 42 | 42 / 42 | 42 / 42 |
| Lowest responsive bidder | 1 / 5 | 0 / 5 | 5 / 5 | 5 / 5 |
| Rule outcomes | 458 / 504 | 440 / 504 | 503 / 504 | 504 / 504 |
| Review items per packet | 1.94 | 3.33 | 1.11 | 1.08 |
| Clean controls flagged | 5 / 10 | 10 / 10 | 1 / 10 | 0 / 10 |
| Cost per packet | none | $0.0035 | $0.0080 | $0.1075 |
| API time p50 / p95 | none | 15.8 / 21.6 s | 31.5 / 56.7 s | 29.5 / 37.1 s |

Limits that go with the table:

- **0 / 42 comes from the rules, not the model.** A missing or unverifiable fact cannot produce PASS, so the no-model baseline scores 0 too. It bounds the true rate below 7.1% at 95% confidence if the 42 labels are treated as independent trials; 34 of them share a packet with another, so the true uncertainty is wider. It still leans on the model: a verbatim quote from the wrong line verifies.
- **Routing and the verifier measured nothing.** C4, C2 plus escalation to C3 when evidence fails to verify, escalated 0 packets on dev and test, so every C4 number is a C2 number. With the verifier off (A1) results equal C2's, because no recorded prompt-v2 citation failed.
- **C2's one error** is a false R12 review item on a clean control, Q-2026-006-B01: a plain sentence about traffic control recorded as a condition, in 4 of 4 calls containing it. The quote verifies, so no check catches it. It moves several published figures, review items per packet among them. C3 gets it right at about 13 times the cost per packet.
- **Field exact match** fell from 1,180 of 1,182 on dev to 2,141 of 2,391. All 250 misses are spans, none a wrong number: 246 units kept after a correct quantity, all on two layouts dev never contained, and 4 printed labels on addenda lines, a pattern dev showed twice. No rule reads the extracted quantity.
- **Latency.** 7 of 42 C2 calls were generated more than once inside one CLI call and set the p95. Single-generation calls run 30.2 s at p50 and 37.0 s at p95.
- **The eval itself.** The v2 prompt's condition example is word for word a phrase-bank entry that appears inside a test gold qualification; prompt, phrase bank and packets were written together. C0's first keyword list held phrases that matched only test lines and was replaced before grading, and C0 and C-oracle test rows were computed on every development eval, so they were never blind. Corpus, rules and labels are synthetic, generator-labelled, audited by no person, and written with AI assistance from the same model family the eval measures. n is small and the test split is now spent as a hold-out. The v1-to-v2 comparison changes prompt, schema and citation format at once; 19 of C1's 64 rule errors disappear under harness-side normalisation in an in-memory replay. C1's hard-negative count is not comparable, because its page-only citations span whole pages. The twin metric excludes R12. The code, corpus and documents were built with AI coding agents and reviewed by independent agent passes; those review reports are not in this repository.

## Recommendation

The recommended configuration stays C4: it was pre-registered on dev before any test recording, and changing it after reading the test split would be tuning. The measured numbers are C2's. A new deployment should start from C2 and add routing only when a trigger shows value on fresh data.

## What the pilot must answer

1. Does false PASS stay at 0 against the purchasing agent's determinations on real packets, and over how many material defects?
2. Does any escalation trigger catch an error C2 makes?
3. How often do look-alike sentences become review items, and what does each cost an officer?
4. Does a written span rule for units and labels hold on real layouts and across repeats?
5. What does an officer spend per packet with the worksheet, against the reported 2.2 staff-hours?

Targets, the effort rule and C4 were fixed before the test split was recorded, under a committed protocol: 146 calls, no failures, an estimated $5.15 ([evals/recording-log.md](../../evals/recording-log.md)).

## Links

[08-pilot-plan.md](08-pilot-plan.md) · [05-eval-report.md](05-eval-report.md) · [post-test analysis](../../evals/results/post-test-analysis.md) · [09-handoff.md](09-handoff.md) · [10-field-feedback.md](10-field-feedback.md) · [contracts.md](../design/contracts.md)
