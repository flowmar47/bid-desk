# ADR-002: Citations verified by exact substring

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

**Status:** Accepted.

## Context

The model's only job is transcription ([ADR-001](ADR-001-rules-in-code.md)). Every rule outcome rests on a transcribed value, so a value the model invented or paraphrased would become a finding, or a PASS, with nothing behind it. The officer has to be able to open the packet at the cited line and read the same words. The check must run without a second model call and must give the same answer every time.

The renderer gives the model line-anchored text, one `p03 L17 | text` line per packet line ([`src/bidesk/core/render.py`](../../src/bidesk/core/render.py)). An unreadable page appears as a single marker line. The prompt tells the model to copy quotes verbatim and never repair them.

## Decision

[`src/bidesk/core/citations.py`](../../src/bidesk/core/citations.py) checks every FOUND field and every qualification against the packet:

1. The cited page exists and has status `OK`.
2. `1 <= line_start <= line_end <=` the number of lines on the page.
3. The cited lines are joined with single spaces. After whitespace normalization of both sides (runs collapsed to one space, ends stripped), the quote is a substring of that text.
4. For a field, the normalized `value_as_written` is a substring of the normalized quote.
5. For `affidavit_signed` and `notary_present`, the citation is one line and the value is a signature line inside the section 3 grammar.

Whitespace is the only normalization. There is no case folding, character substitution or edit-distance tolerance. The code is one step tighter than [contracts.md](../design/contracts.md) section 5: an empty quote, or a FOUND field with no value or no citation, fails instead of passing as a trivial substring. Where the two differ, the code governs.

A FOUND field that fails becomes UNVERIFIED. The quote is left as the model wrote it. Rules read UNVERIFIED as "the evidence could not be checked" and return an `*_UNVERIFIED` reason code: CANNOT_DETERMINE for a field, NEEDS_REVIEW for a qualification. Never PASS. One more check lives where the rules read fields ([`src/bidesk/core/rules/evidence.py`](../../src/bidesk/core/rules/evidence.py)): a value that does not parse is unverified for the rule that reads it.

Qualifications carry no status field. R12 always checks their citations, even when the verifier is switched off, so reviewer-directed text cannot enter the record unchecked. The A1 configuration switches the verifier off for fields only, as an ablation. Under the routed C4 configuration, any UNVERIFIED field or unverified qualification sends the packet to the escalation tier ([`src/bidesk/core/extract.py`](../../src/bidesk/core/extract.py)). The eval graders re-check every citation themselves, so a configuration with the verifier off is graded on the same footing.

## What the recordings measured

- No recorded call on prompt v2 or its dev variant left a field or qualification unverified: C2, C3, the stability repeats and every dev iteration. C2's 2,356 of 2,356 test citations verify. So A1 equals C2 on all 22 dev and 44 test packets, and C4's trigger was false on 22 of 22 dev and 42 of 42 test packets. On these recordings the verifier changed no outcome and routed nothing.
- On prompt v1 (C1), 162 fields and 3 qualifications are unverified on the 36 reviewed test packets. Most come from the v1 parser, which anchors each v1 value to the first line of its page that holds it and marks the field unverified when it finds no such line, or, for addenda, affidavit and notary values, more than one. That accounts for 120 of the fields, and the A1 switch does not control it. The verifier adds 42: affidavit and notary values with the printed label dropped, which fail the single-line grammar. R08's own parser enforces the same grammar, so switching the verifier off changes 0 of C1's rule results on either split.
- The only evidence of the verifier changing an outcome is unit tests with forged quotes, for example a fabricated total of `1,418,434.14` on dev packet Q-2026-003-B02, which becomes UNVERIFIED under C2 and stays FOUND under A1.
- An over-wide span verifies. On the test split C2 kept a unit token after 246 correct quantities and a printed label on 4 addenda references; every one verified, and each counts only as a field-exact miss. A verbatim quote from the wrong line would verify too.

## Consequences

- A verified field proves the quoted words sit on the cited lines and contain the value. It does not prove the model chose the right line for the field. That residual error shows up as a field-exact miss against the labels. Results are in [05-eval-report.md](../engagement/05-eval-report.md).
- A model that silently fixes a character, such as a letter standing in for a digit, fails verification. The field reaches the officer as a CANNOT_DETERMINE item instead of a quiet PASS. Strictness costs review items, not false passes.
- An unreadable page cannot be cited. R13 raises a PAGE_UNREADABLE finding (CANNOT_DETERMINE) for each one, so the officer sees the gap even when every other rule passes.
- The check is cheap and deterministic, so replay re-runs it on recorded output ([ADR-005](ADR-005-keyed-replay-and-recording-backend.md)).
- Because it checks whether evidence is on the page, not whether a classification is right, it cannot catch a correct quote put to the wrong use. C2's one test error is that case: a verified sentence about traffic control on a clean control, Q-2026-006-B01, recorded as a qualification condition. It is also why an escalation trigger built on verification could not route that packet.

## Alternatives considered

- **Fuzzy matching within an edit distance.** Rejected. "Verified" would mean "close to the page", and the system would repair model errors without telling anyone.
- **Model-reported confidence.** Rejected. It cannot be checked against the packet and gives no line for the officer to read.
- **Extract twice and compare.** Rejected. It doubles cost, and agreement between two runs is not evidence that the text is on the page.
- **Officers check every quote by hand.** Rejected as the default. That is the page-finding work the system exists to cut. Officers still open the cited line for every finding they decide.
