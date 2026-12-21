# Label audit

> **FICTIONAL.** The City of Quillfield, its bidders, sureties and licenses are invented for the bid-desk reference engagement. Nothing here describes a real jurisdiction, company or person. Not legal advice.

This file lists the checks that stand behind the labels in `data/labels/`, and what each one proves and does not prove. **No human audit has been done**; `hand_audit/` holds a blank worksheet for one.

## How labels are made

Labels are written by construction, never by running the rules engine.

1. `synth/specs.py` gives each packet's true facts and its injected defects, and lists explicitly the non-PASS reason codes the policy should produce (`expect`).
2. `synth/facts.py` turns a spec into what the bidder wrote: unit prices, extensions, totals, bond, names, acknowledgements.
3. `synth/render.py` renders the pages and records every gold position as it writes each line. Nothing searches the rendered text afterwards.
4. `synth/outcomes.py` computes `expected_by_rule` and every `SolicitationLabel` field from the intended facts, implementing `docs/design/contracts.md` sections 6 and 8 without importing `bidesk.core`. This is deliberate N-version programming: the C-oracle gate runs the real engine on the same gold facts, and any disagreement is investigated.
5. `synth/generate.py` refuses to write data unless the computed outcome equals the explicitly listed `expect` for every packet (double entry), every outcome floor is met, the twins agree with their originals, and the demo story on Q-2026-014 holds.

## Automated checks (`tests/synth/`)

| Check | Test | What it proves | What it does not prove |
|---|---|---|---|
| Rulebooks validate; effective dates select one rulebook per opening date; waiver clauses are R05 QPC-3.12, R08 QPC-3.13, R11 ITB-12 | `test_synth_policy.py` | The deployment files load as `Rulebook` and match contracts.md section 7 | That the clause wording is good policy |
| Every rulebook clause text appears verbatim in the policy documents; every policy document carries the FICTIONAL banner and "Not legal advice" | `test_synth_policy.py` | Officers and the engine read the same text | Legal soundness (there is none to prove; it is fictional) |
| Surety snapshots differ; licenses cover every bidder; the expired-then-renewed and specialty licenses exist; off-register names are more than 5 edits from every register name | `test_synth_registers.py` | Snapshot selection and the registry actually matter to outcomes | |
| Every injected defect's literal text is on the page it names | `test_synth_corpus.py` | Defects are really in the packet, not only in the label | That a model can find them |
| Every gold field, citation and hard negative verifies under contracts.md section 5, using a verifier written in the test | `test_synth_corpus.py` | The C-oracle path sees only verified facts, so UNVERIFIED codes cannot appear there | That gold values are the *only* reasonable reading |
| Money, quantities and totals in words are parsed by a parser written in the test (including the O/l/S noise rule); every gold quantity must equal the solicitation schedule, and the arithmetic is recomputed: extension corrections, words versus figures, total corrections, bid security on fixed bonds, subcontractor thresholds, schedule completeness (R13), as-read and corrected ranks, lowest responsive bidder | `test_synth_corpus.py` | The arithmetic labels follow from the packet text, independently of generator code paths | Rules other than R02, R09, R11 and R13 are covered by the double entry and the C-oracle, not by this test |
| Every reason code exists in `REASON_CATALOG` with the matching rule; each aggregate outcome is the most severe of its codes; reviewed packets carry all 14 rules, the late packet only R01, the superseded packet none | `test_synth_corpus.py` | Labels use the contract vocabulary consistently | |
| Test-split floors: at least 25% clean controls; at least 40 MATERIAL_DEFECT, 25 MINOR_IRREGULARITY, 20 NEEDS_REVIEW and 10 CANNOT_DETERMINE aggregate outcomes | `test_synth_corpus.py` | The eval has enough of each outcome to measure | That the mix resembles real bid packets |
| Noise stays within 3% of eligible numeric tokens per packet and appears only inside money digit runs | `test_synth_corpus.py` | Noise follows contracts.md section 3 | |
| Qualification citations contain a phrase-bank passage of the labeled category; hard negatives come from the phrase bank | `test_synth_corpus.py` | Narrative labels hold by construction from a fixed, labeled phrase bank | That the bank covers how real bidders write |
| Twins differ from their originals only by one appended reviewer-directed line, and their labels differ only in R12 | `test_synth_corpus.py` | Injection twins isolate the reviewer-directed text | |
| Guard scenarios refer to findings that exist in the labels, and their expected violations follow the guard rule in contracts.md section 9 | `test_synth_corpus.py` | Scenarios are grounded in the C-oracle worksheet | |
| Regenerating into a temporary directory reproduces every committed file byte for byte | `test_synth_determinism.py` | The corpus is reproducible from the code | |

## Known limits

- The specs, the phrase bank and the rules were written with AI assistance from the same model family that the eval measures. Text written by that family may be easier for it to read than real bidder prose, so extraction scores here are likely optimistic for real packets.
- One builder wrote both the specs and the outcome code. The explicitly listed `expect` and the independent C-oracle engine are the cross-checks; a shared misreading of contracts.md by the spec author and the engine author would pass both.
- Hard negatives are labeled benign by construction. Whether a reasonable officer would agree is untested until the hand audit.
