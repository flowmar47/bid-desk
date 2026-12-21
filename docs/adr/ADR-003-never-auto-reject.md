# ADR-003: Never auto-reject

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

**Status:** Accepted.

## Context

The original ask was "auto-reject non-responsive bids and give us the low bidder the morning after opening." The fictional purchasing code ([`deployments/quillfield/policy/purchasing_code_excerpt.md`](../../deployments/quillfield/policy/purchasing_code_excerpt.md), QPC-3.01) makes responsiveness and waivers discretionary acts of the Purchasing Agent. Staff and any automated tool may propose findings; only the Purchasing Agent decides them. An automated rejection would be a protest ground of its own. An extraction error would become a rejection of a responsive bidder, which costs the city its low bid.

## Decision

The system proposes. A procurement officer decides every finding. The one automatic exclusion is timeliness, read from the portal receipt log.

- **Findings.** Every non-PASS rule result on a packet is a finding ([`src/bidesk/core/assembly.py`](../../src/bidesk/core/assembly.py)). The worksheet shows a proposed status per packet: RESPONSIVE, NONRESPONSIVE_PROPOSED, UNDETERMINED, NOT_REVIEWED or EXCLUDED.
- **Actions** ([contracts.md](../design/contracts.md) section 9). `confirm` upholds a finding and, for any outcome class, makes the packet nonresponsive. `waive` applies only to MINOR_IRREGULARITY, must cite the rule's waiver clause and needs a reason. `override` applies to any outcome and needs a reason. Waive and override are non-fatal.
- **Identity.** Officer ids match `^officer:[A-Za-z0-9._-]+$`. A decision's officer can never be its proposer (`system:worksheet`, or `assistant:<name>` over MCP).
- **Assistants.** The MCP server ([`src/bidesk/mcp_server/server.py`](../../src/bidesk/mcp_server/server.py)) has read tools and `propose_decision`. There is no approve tool. A proposal stays PENDING until an officer runs `bidesk decide --accept <proposal_id> --officer officer:<name> --yes`.
- **Memo.** The award memo uses decided statuses only, never proposed ones ([`src/bidesk/core/memo.py`](../../src/bidesk/core/memo.py)). It needs a clear equal-treatment guard ([ADR-004](ADR-004-solicitation-as-unit-and-equal-treatment-guard.md)) and an officer sign-off.
- **Model failures.** A packet whose model call failed is FAILED_MODEL: "not reviewed by model; manual review required." It is never partially passed. The guard stays blocked while any packet in the solicitation is FAILED_MODEL. No decision clears it; only a later review whose worksheet has no failed packet does.

Three things happen without a per-finding decision:

| What | Notes |
|---|---|
| LATE and SUPERSEDED packets are marked from the portal receipt log before any model call and tabulate as EXCLUDED. | Timeliness is a fact of the portal log, not a reading of the packet. A LATE packet carries an R01 finding that the officer must decide before the memo, but no decision returns it to the tabulation. A SUPERSEDED packet gets no finding. |
| The worksheet names a proposed lowest responsive bidder, skipping rows not proposed RESPONSIVE. | It is a proposal. The memo recomputes the bidder from decided statuses. |
| A packet whose results are all PASS has no findings and needs no per-finding decision. | The officer's sign-off on the memo covers it. This makes a false PASS the error that matters most, and the eval treats it that way. |

## Consequences

- Officer work equals the number of findings. Review items per packet is a tracked metric; results are in [05-eval-report.md](../engagement/05-eval-report.md).
- Confirming a minor finding makes the bid nonresponsive. An officer who wants to keep the bid must waive or override it and record a reason.
- No low bidder is final the morning after opening. A proposed one is on the worksheet once the review runs.
- Every decision, with its reason, is appended to the decision log. Each line stores an unkeyed SHA-256 of its content and the previous line's hash. `verify_chain` detects an edited, inserted, reordered or malformed line unless every later hash is recomputed. It does not detect a rewrite by someone with write access who recomputes the hashes, or dropped newest lines: `verify_chain` never notices truncation, and the award check catches it only when a head that an earlier award recorded is gone, so the newest lines can be dropped undetected, back to the last head an award recorded, or back to the start if no award was made. Before an award, the service also refuses if the log no longer holds a decision-log head that an earlier award recorded in the outbox.

## Alternatives considered

- **Auto-reject MATERIAL_DEFECT findings only.** Rejected. These decisions are still discretionary under QPC-3.01, and every extraction error on a material rule would become a rejection.
- **Auto-reject above a confidence threshold.** Rejected. The threshold would be the protest target, and the model is not asked for outcomes ([ADR-001](ADR-001-rules-in-code.md)).
- **An approve tool on the MCP server.** Rejected. An assistant could then decide findings under an officer's name.
