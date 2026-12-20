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

Whitespace is the only normalization. There is no case folding, character substitution or edit-distance tolerance. The code is one step tighter than [contracts.md](../design/contracts.md) section 5: an empty quote, or a FOUND field with no value or no citation, fails instead of passing as a trivial substring. Where the two differ, the code governs.

A FOUND field that fails becomes UNVERIFIED. The quote is left as the model wrote it. Rules read UNVERIFIED as "the evidence could not be checked" and return an `*_UNVERIFIED` reason code: CANNOT_DETERMINE for a field, NEEDS_REVIEW for a qualification. Never PASS. Two more checks live where the rules read fields ([`src/bidesk/core/rules/evidence.py`](../../src/bidesk/core/rules/evidence.py)): a value that does not parse is unverified, and a single-line field whose citation spans several lines is unverified.

Qualifications carry no status field. R12 always checks their citations, even when the verifier is switched off, so reviewer-directed text cannot enter the record unchecked. The A1 configuration switches the verifier off for fields only, as an ablation. Under the routed C4 configuration, any UNVERIFIED field or unverified qualification sends the packet to the escalation tier ([`src/bidesk/core/extract.py`](../../src/bidesk/core/extract.py)). The eval graders re-check every citation themselves, so a configuration with the verifier off is graded on the same footing.

## Consequences

- A verified field proves the quoted words sit on the cited lines and contain the value. It does not prove the model chose the right line for the field. That residual error shows up as a field-exact miss against the labels. Results are in [05-eval-report.md](../engagement/05-eval-report.md).
- A model that silently fixes a character, such as a letter standing in for a digit, fails verification. The field reaches the officer as a CANNOT_DETERMINE item instead of a quiet PASS. Strictness costs review items, not false passes.
- An unreadable page cannot be cited. R13 raises a PAGE_UNREADABLE finding (CANNOT_DETERMINE) for each one, so the officer sees the gap even when every other rule passes.
- The check is cheap and deterministic, so replay re-runs it on recorded output ([ADR-005](ADR-005-keyed-replay-and-recording-backend.md)).

## Alternatives considered

- **Fuzzy matching within an edit distance.** Rejected. "Verified" would mean "close to the page", and the system would repair model errors without telling anyone.
- **Model-reported confidence.** Rejected. It cannot be checked against the packet and gives no line for the officer to read.
- **Extract twice and compare.** Rejected. It doubles cost, and agreement between two runs is not evidence that the text is on the page.
- **Officers check every quote by hand.** Rejected as the default. That is the page-finding work the system exists to cut. Officers still open the cited line for every finding they decide.
