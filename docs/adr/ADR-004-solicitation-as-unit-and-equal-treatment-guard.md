# ADR-004: The solicitation as unit of review, plus the equal-treatment guard

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

**Status:** Accepted.

## Context

The sustained protest in the customer's file (customer-reported) came from unequal treatment, not a missed document. Arithmetic correction was applied two ways for two bidders, and a blank notary block was waived for one bidder but not for another. A queue that reviews one packet at a time cannot see either problem. Ranking also needs every bid at once: the lowest responsive bidder, and how arithmetic correction reorders the bids, only exist across the whole solicitation.

[ADR-001](ADR-001-rules-in-code.md) removes the arithmetic half, because R11 applies one correction rule in code for every bidder. Waivers stay discretionary ([ADR-003](ADR-003-never-auto-reject.md)), so the waiver half needs a check on decisions.

## Decision

**Unit of review.** `bidesk review <solicitation_id>` and `POST /solicitations/{id}/review` review every packet in the portal receipt log for one solicitation and assemble one worksheet ([`src/bidesk/core/pipeline.py`](../../src/bidesk/core/pipeline.py), [`src/bidesk/core/assembly.py`](../../src/bidesk/core/assembly.py)). One rulebook applies to the whole solicitation, chosen by its opening date. The worksheet holds packet statuses, rule results, findings, as-read and corrected tabulations, the proposed lowest responsive bidder and a `worksheet_hash` over all of its other content.

**Consistency groups.** A finding's group key is `R<nn>:<REASON_CODE>`, for example `R08:NOTARY_BLOCK_BLANK`. The finding joins that group when at least two distinct packets in the solicitation share the key.

**Decisions bind to a worksheet.** Each decision records the `worksheet_hash` the officer reviewed. Appending a decision for any other hash raises `StaleWorksheet`. The guard ignores decisions bound to another hash ([`src/bidesk/core/decisions.py`](../../src/bidesk/core/decisions.py)).

**The guard** ([`src/bidesk/core/guard.py`](../../src/bidesk/core/guard.py)):

```mermaid
flowchart LR
  W[Worksheet and current decisions] --> U{Any finding undecided?}
  U -- yes --> B[Blocked]
  U -- no --> F{Any packet FAILED_MODEL?}
  F -- yes --> B
  F -- no --> G{Any group with more than one action<br/>and a decision without a distinguishing reason?}
  G -- yes --> B
  G -- no --> C[Clear: memo may be drafted]
```

`draft_memo` raises `GuardBlocked` unless the guard is clear ([`src/bidesk/core/memo.py`](../../src/bidesk/core/memo.py)). It also requires an officer sign-off and the same rulebook revision as the worksheet. The award endpoint returns 409 while the guard is open.

The demo shows the guard on Q-2026-014. One officer waives `R08:NOTARY_BLOCK_BLANK` for one bidder and confirms it for another. The guard blocks with a message naming both findings. A second decision file makes the group consistent, and the guard clears.

## Consequences

- The guard is mechanical. It compares actions within one rule and reason code. It does not judge whether the facts behind two findings are alike.
- A distinguishing reason on every decision in a group clears it. The guard checks that a reason is present, not that it is good. The reason is kept in the decision log for review.
- Groups are per solicitation. Consistency across solicitations is not checked.
- Unequal treatment across different reason codes for similar facts is not caught.
- A re-review that changes any worksheet content changes the hash. Earlier decisions then stop counting, and the officer decides again.
- One FAILED_MODEL packet blocks the whole solicitation's memo. No decision clears it; only a later review whose worksheet has no failed packet does.

## Alternatives considered

- **Per-packet review queue.** Rejected. It cannot rank bids or see unequal treatment.
- **The guard as a warning.** Rejected. A warning leaves the inconsistency in the record for a protest to find. Blocking forces a consistent decision or a written reason before the memo.
- **Grouping by similarity of finding text or evidence.** Rejected. It needs a model or a tuned threshold, and the grouping itself would then need defending at a hearing. Rule plus reason code is exact and explainable.
- **A precedent store across solicitations.** Out of scope for the pilot.
