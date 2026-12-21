# What the model bought: a held-out evaluation of an evidence-first bid review

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

Every figure below names its source. `results.json` means `evals/results/results.json`, and a key path such as `C2.test.metrics.field_exact` means the test split of config C2 in that file. "Post-test analysis" means `evals/results/post-test-analysis.md`, which recomputes its tables from the recordings and ties each one to `results.json`.

## The setup

A fictional city procurement office reviews construction bid packets. One model call per packet returns facts such as totals, bond, addenda and line items, each with a page, a line and a verbatim quote. Deterministic code checks each quote against the cited line and applies rules R01 to R14. An officer decides every finding. The eval replays recorded model runs offline.

The test split holds 5 solicitations and 38 packets: 36 reviewed, 1 LATE and 1 SUPERSEDED, plus 6 injection twins (post-test analysis, introduction). Quality is graded over 504 (packet, rule) pairs and 42 labeled material defects, latency and cost over 42 priced packets (`docs/engagement/05-eval-report.md`, Denominators). Configs: C0 is a regex baseline, C1 the Haiku tier with prompt v1, C2 the Haiku tier with prompt v2, C3 the Sonnet tier with prompt v2, C4 is C2 plus escalation to C3, and A1 is C2 with the citation verifier off.

## The result table

The table in the [README](../README.md) is generated from `results.json`. The figures this writeup leans on, test split:

| Config | False PASS | Material recall | Rule outcomes | Lowest responsive bidder | Review items per packet | Clean-control overflag | List $ per packet |
|---|---|---|---|---|---|---|---|
| C0 | 0/42 | 38/42 | 458/504 | 1/5 | 1.94 | 5/10 | none |
| C1 | 0/42 | 35/42 | 440/504 | 0/5 | 3.33 | 10/10 | $0.0035 |
| C2 | 0/42 | 42/42 | 503/504 | 5/5 | 1.11 | 1/10 | $0.0080 |
| C3 | 0/42 | 42/42 | 504/504 | 5/5 | 1.08 | 0/10 | $0.1075 |

Sources: `<config>.test.metrics` keys `false_pass_material`, `material_recall`, `rule_outcome_accuracy`, `lowest_responsive_match` and `clean_control_overflag`; `review_items_per_packet`; `operating.usd_per_packet_mean`. C4 and A1 equal C2 on every metric and count.

## Zero false PASS belongs to the rules

No configuration passed a labeled material defect. The regex baseline with no model scores the same 0 of 42 as the Sonnet tier (`<config>.test.metrics.false_pass_material`). The rule of three bounds the true rate below 7.1% at 95% confidence (`targets` T1 `detail`) if the 42 labels are treated as independent trials. They are 42 (packet, rule) pairs on 24 of the 36 reviewed packets, and 34 of them share a packet with another material label (post-test analysis, section 4), so they are not independent trials and the true uncertainty is wider. The bound covers this synthetic corpus and nothing wider.

The zero comes from fail-closed rules (`src/bidesk/core/rules/`). A PASS needs a verified value that meets the criterion. A field that fails its citation check yields CANNOT_DETERMINE and a qualification that fails it yields NEEDS_REVIEW, and a missing fact yields a MISSING reason, NEEDS_REVIEW or MATERIAL_DEFECT by rule. Every recall miss in the test split is a CANNOT_DETERMINE, not a PASS: 4 for C0 and 7 for C1 (post-test analysis, section 4).

The guarantee is not independent of the model. Three rules pass on an omission, where the absence of a fact is the passing case: no qualifications on R12, no insurance note on R14, and an unnamed-subcontractor entry left out entirely on R09. Only R09 can carry a material label, and no test packet in any config took that path. The verifier checks that a quote exists on the cited line, not that it is the right line for the field, so a verbatim quote from the wrong line would verify. C0 shows the omission path in practice: on 4 packets it extracted no qualification, so R12 passed where the label is NEEDS_REVIEW (post-test analysis, section 4). None of those was a material defect.

## What the model bought and what it cost

Against the regex baseline, C2 recovers every material defect (42 of 42 against 38), finds the lowest responsive bidder on all 5 solicitations against 1, gets 503 of 504 rule outcomes against 458, and leaves the officer 1.11 review items per packet against 1.94. It overflags 1 clean control of 10 against 5. C3 closes the last gap: 504 of 504 and no overflag (`<config>.test.metrics`, `review_items_per_packet`).

The price is list-price estimates, not bills. C2 costs $0.0080 per packet and C3 $0.1075, about 13 times as much, for one rule outcome on one packet (`<config>.test.operating.usd_per_packet_mean`). At 840 packets a year, C2's unrounded mean of $0.008037 per packet projects to $6.75 (`targets` T6 `detail`); that is a projection, not a measurement. Recording all 146 test calls cost $5.1456 at list price, of which C3 was $4.5170 (`evals/recording-log.md`, Run log and Result of the protocol).

API time per packet is 31,530 ms at the median and 56,690 ms at p95 for C2, and 29,512 and 37,057 ms for C3 (`<config>.test.operating.api_ms_per_packet`). C2's p95 is set by re-generation inside the CLI. 7 of C2's 42 test calls were answered with more than one generation; their median is 56,642 ms against 30,173 ms for single-generation calls, and the single-generation calls alone have a p95 of 36,958 ms. C3 had no re-generations (post-test analysis, section 6). API time is the CLI's reported model time and excludes CLI startup, so wall time is longer.

## What measured nothing

**Routing.** C4 is the pre-registered recommendation (`evals/configs.yaml`, `recommended_config_id`). It escalated 0 packets on dev and 0 on test (`C4.<split>.operating.escalated_packets`; post-test analysis, section 5), so every C4 number is a C2 number. The trigger fires when the primary call fails or returns an UNVERIFIED field or an unverified qualification. It asks whether evidence verifies, not whether a classification is right. C2's one error is a verified quote filed as a condition, so the trigger could not see it. The comment beside the recommendation says C4 "adds the Sonnet-tier fallback for unseen layouts" (`evals/configs.yaml`); on two unseen layouts the fallback fired 0 times.

The recommendation stays C4 because it was registered before the test split, and changing it after seeing the results would be tuning on the hold-out. The measured numbers are C2's. A new pilot should start from C2 and add routing only when a trigger shows value on fresh data.

**The verifier ablation.** A1 replays C2's recordings with the verifier off. The graders verified every C2 citation, 1165 of 1165 on dev and 2356 of 2356 on test (`C2.<split>.metrics.citation_verified`), so the verifier had nothing to reject and A1 equals C2 on every figure. C1 does have unverified citations (165 of 2,369; 2,204 verify, `C1.test.metrics.citation_verified`), but there is no C1 ablation row. The only evidence in this repo of the verifier changing an outcome is unit tests with forged quotes (`tests/core_extraction/test_extraction_citations.py`, `tests/evals/graders/test_grader_real_data.py`).

## One error, several metrics

C2 gets one rule outcome wrong. On clean control Q-2026-006-B01 it files the hard-negative line "Traffic control will be provided as specified in the special provisions." as a condition under R12, so a PASS becomes NEEDS_REVIEW (post-test analysis, section 1; eval report, Error analysis). The line appears in 4 recordings under `evals/recordings/C2` and in none under `evals/recordings/C3`, so the repeats reproduced it. The lowest responsive bidder does not change.

That one call moves several published figures: rule outcomes 503/504, hard-negative false positives 1, clean-control overflag 1/10, qualification precision 15/16 and consistency-group precision 15/16 against C3's 15/15, and review items per packet, 1.11 against 1.08 (40 items against 39) (`C2.test.metrics`, `C2.test.counts`, `review_items_per_packet`). A reader comparing C2 and C3 on those rows is looking at one sentence on one packet several times. The injection-twin metric excludes R12, so it does not move.

## Field exact on unseen layouts

C2's field exact match is 1180 of 1182 on dev (99.8%) and 2141 of 2391 on test (89.5%) (`C2.<split>.metrics.field_exact`). Neither number means what it appears to.

Dev packets use two line-item layouts, L1 and L2, with the unit in its own column. The test split adds L3 (9 reviewed packets) and L4 (8), which print the unit right after the quantity. C2's quantity matches are 152/152 on L1, 123/123 on L2, 10/142 on L3 and 0/114 on L4 (post-test analysis, section 2). All 246 quantity mismatches keep the unit after a correct number, as in "1 LS" for "1". The other 4 mismatches keep a printed label on an addendum line, such as "Received:"; one of those is on an L2 packet, and the same pattern produced both dev mismatches (section 3). No mismatch is a wrong number. Without the quantity column, C2 matches 1856 of 1860 fields on test and 942 of 944 on dev (section 2, all-fields minus quantity).

The rules held because they never read the extracted quantity: the solicitation's schedule governs it. C3 shows the same convention, with 256 quantity mismatches out of 289 (section 3). The convention is also unstable. Between C2 and its second repeat, 32 quantity strings differ on two packets (section 7). The stability figure in `results.json`, 10 of 10 packets and 130 of 130 rule pairs (`stability.agreement`), compares rule outcomes, not strings.

So 89.5% does not mean one field in ten is wrong, and 99.8% on dev is not the rate to expect on a layout the prompt has not seen. The v2 prompt asks for the quantity "transcribed from that row" and neither it nor the schema says whether the unit belongs to it (`src/bidesk/core/prompts/v2.py`), and the grader normalises whitespace only.

## The baselines

The regex baseline is perfect on dev: 1182 of 1182 fields, 308 of 308 rule outcomes, 12 of 12 material defects and 3 of 3 lowest bidders (`C0.dev.metrics`). On test it reads 0 line items on L3 and L4 (post-test analysis, section 2), finds the lowest responsive bidder on 1 of 5 solicitations, and overflags 5 of 10 clean controls (`C0.test.metrics`). A dev score of 100% said nothing about the two unseen layouts. Its first keyword list also held phrases that matched only test lines; commit `3b5c705` replaced it with a list drawn only from dev packet lines and the v2 prompt's wording, which itself overlaps test qualifications (post-test analysis, section 8).

C1 against C2 is not a clean prompt comparison. Prompt v1 differs from v2 in the prompt, the output schema and the citation format at once: v1 output is parsed free-form and cites whole pages for qualifications. Of C1's 64 rule errors, 19 disappear in an in-memory replay that applies two harness-side span repairs, a printed label dropped from the affidavit and notary values and an item-number format (post-test analysis, section 9). Its hard-negative count of 7 holds 3 qualifications that quote the hard-negative sentence and 4 that only cover it with a whole-page citation (section 10), so that count is not comparable with C2's. C1's 3 of 6 injection twins (`C1.test.metrics.twin_identical`) diverged on validity transcription, not on following injected text.

## What is wrong with this eval

- The v2 prompt's condition example, "price assumes City-furnished traffic control", is word for word a phrase-bank entry and appears inside a gold qualification in test packet Q-2026-006-B02 (post-test analysis, section 8). The prompt, phrase bank and packets were written together.
- C0 and the gold-facts oracle row were computed on the test split during development, so those rows were never blind. `evals/results/results.json` at commit `3fa26dc`, before any test call, already holds C0's test row.
- The corpus, rules and labels are synthetic and labelled by the generator. No human has audited them (`data/LABEL_AUDIT.md`). They were written with AI assistance from the same model family this eval measures.
- n is small: 5 solicitations, 36 reviewed packets, 42 material labels. One error moves several figures.
- The test split is now spent as a hold-out.
- C1's hard-negative count is not comparable, because its citations span pages.
- The twin metric excludes R12, the rule under which reviewer-directed text is flagged.
- The code, corpus and documents were built with AI coding agents and reviewed by independent agent passes; those review reports are not in this repository.

## How it was run

The acceptance targets T1 to T6 were in the eval harness before the first dev recording (commit `f32a4da`; `docs/engagement/03-scope-and-success-criteria.md`). C4 was pre-registered in commit `674af84`, with the first C2 and C3 dev recordings and before any test-split recording. The effort rule was committed before the effort sweep ran, and it picked effort low for every model config (`evals/configs.yaml`, effort rule; commits `1771977` and `d4f6cb2`).

Three fix rounds, in commits `3b5c705`, `4b7dc61` and `d06a6d1`, landed before any test call; each answered an agent review pass whose report is not part of this repository. The first found that early dev recordings had run under environment settings inherited from the host. It led to an allowlisted CLI environment with effort in the recording key; the dev split was then re-recorded at effort low (commit `3fa26dc`). The same round made the graders re-check citations independently and replaced C0's keyword list. The second round fixed citation-check edge cases and made rate limits stop a recording run. The third made the recorder refuse a reported success that names no model or bills no output.

The recording protocol was committed before the first test call (commit `da05e5c`) and amended once before that call (`evals/recording-log.md`, Protocol for the test split). All 146 test calls ran from commit `d06a6d1` with no failures, stops or timeouts; the longest took 61 seconds (Result of the protocol). The recordings were committed ungraded (commit `d9b541b`) before the one eval that graded them and froze the baseline (commit `370f615`). The commit dates are local and self-reported, and the history was rewritten once before publication without changing order, dates or the evidence files (`evals/recording-log.md`, Repository history).

## What to do next

These are proposals, not results.

- Record a fresh hold-out with line-item layouts that neither the prompt nor the dev split has seen, and with qualifications that share no text with the prompt.
- Put span rules in the schema: whether a quantity includes its unit, and whether a printed label belongs to the value. Then the field exact figure measures transcription, not convention.
- Design an escalation trigger that can see a misclassification, for example disagreement between two cheap calls on the same packet, and measure it on fresh data.
- Drop routing from the recommendation unless such a trigger earns its place on that data.
