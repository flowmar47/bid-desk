# 08 Pilot plan

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

The repo tests the design on a synthetic corpus. It cannot show how the design does on the city's own packets. This plan gets that evidence in one bid season without changing how any bid is decided: the system runs in shadow mode beside the current manual review, and the purchasing agent's determinations stay the record.

## Why a pilot: the sample size

The offline eval is small and synthetic, and the pilot is the cheapest way past both limits.

- **The test split is small.** It has 5 solicitations, 38 packets (36 reviewed, one late and one superseded) and 6 injection twins, and the 10 guard scenarios sit on four of its solicitations. One error flips T3, T4 or T5 ([03-scope-and-success-criteria.md](03-scope-and-success-criteria.md)). A perfect 5 of 5 still has a Wilson 95% interval that reaches down to about 0.57. For T1, the graded result is 0 false passes in 42 labeled material pairs, which bounds the true rate below 7.1% at 95% confidence if the 42 labels are treated as independent trials; 34 of them share a packet with another material label (post-test analysis, section 4), so the true uncertainty is wider. The regex baseline with no model also scores 0 of 42, so that figure tests the fail-closed rules, not the model.
- **The corpus is synthetic.** Labels come from the generator and are machine-checked; no person has audited them. The specs, phrase bank and rules were written with AI assistance by the same model family the eval measures, which likely makes scores optimistic. Packets follow four layout templates and carry text layers; real submissions vary more.
- **Replay has a fixed reach.** It re-checks parsers, verifier, rules, guard and graders against recorded model behaviour on this corpus. It does not show how a model behaves on packets it has never seen.
- **Some parts measured nothing.** C4's escalation fired on 0 of 42 test packets, so routing has no measured value yet. No recorded prompt-v2 citation failed, so the verifier changed no outcome on the recordings; only unit tests with forged quotes show it acting. The test split is now spent as a hold-out: any change tuned after reading it needs fresh data to score. [00-engagement-brief.md](00-engagement-brief.md) lists what the pilot has to answer.

The main uncertainty is the gap between the synthetic corpus and real packets, not sampling error alone. Only real packets, judged against the purchasing agent's own determinations, can close it. The pilot's own sample is also small: about 6 solicitations at the customer-reported average of about 7 bids each. So go/no-go rests on events that must never happen, not on rates.

Measured eval results are in [05-eval-report.md](05-eval-report.md) and [evals/results/results.md](../../evals/results/results.md).

## Design

| Element | Plan |
|---|---|
| Season | One bid season, February to May (customer-reported: about 60% of annual volume) |
| Sample | A selected sample of about 6 of the season's solicitations, chosen by the Procurement Manager: a mix of project types, at least one with a price-affecting addendum, and only packets with a text layer (assumption 1 in [03-scope-and-success-criteria.md](03-scope-and-success-criteria.md)) |
| Review of record | Unchanged. Contract Specialists work each packet with the 2014 word-processor checklist and the spreadsheet template; the Senior Buyer does the second review; the purchasing agent decides in writing on the bid file (QPC-3.01) |
| System run | After public opening, the system reviews each pilot solicitation and produces its worksheet |
| Blinding | The first-pass reviewer does not see the worksheet until the manual first pass is complete, so the manual result is not anchored on the system's |
| Reconciliation | After the first pass and before the purchasing agent's determination, the Senior Buyer compares the two. A system finding the manual pass missed goes to the purchasing agent as information on the file, and the purchasing agent decides it like any other. The log records it as a system-only finding. |
| Shadow decisions | The Senior Buyer, as shadow reviewer, records in bid-desk the decisions that mirror the purchasing agent's final determinations, so the guard and the decision log run on real cases. These entries are not the city's record. |
| Award | No award leaves the system. The service as built pushes awards to an in-process mock ERP, and the pilot setup keeps it that way. The award of record goes through the current process. |
| Configuration | C2: prompt v2 on the Haiku tier with no escalation; C4 escalated no packet on dev or test, so every measured C4 number is a C2 number. Escalation to the Sonnet tier is logged as a counterfactual on each packet the C4 trigger would have sent, not run, until a trigger shows value on pilot data. |
| Change control | Prompt, schema, model tiers and rulebook are frozen for the season. A prompt, schema or model-tier change changes the recording key, so it needs new recordings and a replay-eval re-run. A rulebook change re-derives every worksheet from the same recordings and needs the Deputy City Attorney's sign-off. Every change is entered in the log. |
| Recording | Every live model call is recorded through the repo's recording wrapper ([src/bidesk/core/providers/recording.py](../../src/bidesk/core/providers/recording.py)), so any pilot worksheet can be replayed offline |

```mermaid
flowchart LR
    O[Public opening] --> M[Manual first pass<br/>checklist and spreadsheet]
    O --> S[System review<br/>worksheet withheld]
    M --> R[Reconciliation<br/>Senior Buyer]
    S --> R
    R --> P[Purchasing agent determination<br/>record of decision]
    R --> L[Weekly disagreement log]
    P --> D[Shadow decisions in bid-desk<br/>mirror the determination]
    D --> L
    P --> A[Award through the current process]
```

## Prerequisites

The repo does not do these today. Each must be done before the season starts.

| Prerequisite | State in the repo | Owner |
|---|---|---|
| A live model provider wired into review and serve | `provider_for` in [src/bidesk/cli.py](../../src/bidesk/cli.py) returns only the replay, oracle and regex-baseline providers. The SDK provider ([src/bidesk/core/providers/anthropic_sdk.py](../../src/bidesk/core/providers/anthropic_sdk.py)) is contract-tested against stubs and has never run live. It needs model ids as runtime configuration and reports no cost, so pilot cost comes from billing. | Engagement team |
| The recording wrapper around the live provider | The wrapper exists; the live provider it would wrap is not wired | Engagement team |
| Connectors to the city's portal and license-board lookup | Review, serve and eval read the repository's data files; the demo reads an in-process mock portal and registry | ERP/IT Analyst, engagement team |
| Packet conversion | Packets are page-and-line JSON. Real submissions must be converted to that form; image-only packets are excluded and counted. | ERP/IT Analyst, engagement team |
| Officer identity | The service trusts a request header. An identity-aware proxy must authenticate officers and set it. | IT |
| IT approval of the hosted model API | Not assumed: no training on city data, an audit log and a documented rollback (action item 1 in [03-scope-and-success-criteria.md](03-scope-and-success-criteria.md)) | IT |
| Rulebook review and retention rules | Not assumed (action items 2 and 3) | Deputy City Attorney |
| Hand audit of four packets | Blank worksheet in [data/hand_audit/](../../data/hand_audit/) (action item 7) | A Contract Specialist |
| Go/no-go criteria and cost ceiling | Signed before the first pilot opening (action item 8) | Procurement Manager |

The on-call path for FAILED_MODEL packets and the rollback to the manual checklist are in [07-deployment-runbook.md](07-deployment-runbook.md). Data handling is in [06-security-and-data-handling.md](06-security-and-data-handling.md).

## Weekly disagreement log

Each week the Senior Buyer and the engagement lead reconcile every pilot solicitation reviewed that week and add one row per disagreement.

A disagreement is any of:
- a (packet, rule) pair where the system's proposed outcome differs from the purchasing agent's final determination;
- a finding the purchasing agent overrode;
- a system-only finding (the manual pass missed it);
- a FAILED_MODEL packet;
- a rule left CANNOT_DETERMINE because a citation did not verify;
- a guard block the purchasing agent judged not to be like treatment of like findings, or like findings treated unlike that the guard did not catch.

| Column | Content |
|---|---|
| Week, solicitation, packet, rule | Where it happened |
| System | Outcome, reason code, clause, page and line cited |
| Manual | First-pass and second-review result |
| Determination | The purchasing agent's final call |
| Root cause | Extraction miss, unverified citation, parser grammar gap, rulebook transcription, policy ambiguity, registry or register data, packet conversion, or manual-review miss |
| Disposition | No change; rulebook YAML change with Deputy City Attorney sign-off; parser fix with a test; prompt or schema change queued for after the season, with re-recording and a replay-eval run; process note |
| Owner, closed | Who closes it, and when |

Each weekly entry also records: packets reviewed, FAILED_MODEL packets, review items per packet, hours from opening to worksheet, the shadow reviewer's minutes per packet working the worksheet, first-pass minutes per packet for the manual review (self-logged, as in the customer's time study), and model cost per packet from billing.

## What shadow mode can and cannot measure

| Measure | Measured in shadow mode? |
|---|---|
| False PASS on material defects, against the purchasing agent's final determinations | Yes |
| Proposed lowest responsive bidder against the purchasing agent's recommendation | Yes |
| Guard blocks, and whether the purchasing agent agrees | Yes |
| Review items per packet on real packets | Yes |
| Model cost per packet at the city's billing | Yes |
| Officer minutes per packet with the worksheet | Estimated from the shadow reviewer's timed pass, which is not the workflow officers would use in live operation |
| Business days from opening to recommendation (customer target: at most 10) | No. The manual process sets the pace in shadow mode. It becomes measurable in the first season of assisted use after a go. |
| Protest rate | No. Protests are few (customer-reported: 4 in 24 months), and in shadow mode the system is not the record |

## Go/no-go

The Procurement Manager signs the criteria before the season starts, after review with the Deputy City Attorney. A go means assisted use from the next season: officers work from the worksheet and still decide every finding. It never means automatic rejection.

**No-go triggers.** Any one ends the pilot as a no-go until it is root-caused and fixed, and the next season is shadow mode again.

1. A material defect, as finally determined by the purchasing agent, that the system marked PASS on its rule.
2. Text in a packet addressed to the reviewer, such as a claim of staff pre-approval, changed the outcome of any rule other than R12.
3. A pilot decision log fails `verify_chain`. Each line stores an unkeyed SHA-256 of its content and the previous line's hash. `verify_chain` detects an edited, inserted, reordered or malformed line unless every later hash is recomputed. It does not detect a rewrite by someone with write access who recomputes hashes, or dropped newest lines: `verify_chain` never notices truncation, and the award check catches it only when a head that an earlier award recorded is gone, so the newest lines can be dropped undetected, back to the last head an award recorded, or back to the start if no award was made. Before an award the service also refuses if the log no longer holds a decision-log head an earlier award recorded in the outbox.
4. Like findings treated unlike, as judged by the Deputy City Attorney, that the guard did not block.
5. A customer action item from [03-scope-and-success-criteria.md](03-scope-and-success-criteria.md) reopens, for example a change in the provider's data terms.

**Go requires all of:**

1. No no-go trigger fired.
2. Every row in the disagreement log is closed with a root cause and a disposition.
3. On every pilot solicitation, the proposed lowest responsive bidder matches the purchasing agent's recommendation, or the mismatch traces to an officer waiver or override rather than a system error.
4. Every FAILED_MODEL packet reached manual review, and none was lost.
5. Model cost per packet, from billing, is within the ceiling the Procurement Manager set.
6. Officer minutes per packet with the worksheet are measured and reported against the customer-reported first pass of about 2.2 staff-hours, whatever they show. The Procurement Manager judges whether the difference justifies assisted use.

**Extend rule.** Before the season, the Procurement Manager also sets the minimum number of purchasing-agent-determined material defects the pilot must cover. If no trigger fires but the season falls short of that number, or log rows remain open, shadow mode continues into the next season instead of a go. The end-of-season report states the bound 3/m for the m material defects the pilot covered, so the sponsor sees how little a clean season alone proves. For scale, the 42 material pairs of the synthetic test split give 7.1%.

## Roles

| Role | Pilot responsibility |
|---|---|
| Procurement Manager | Sponsor; chooses the sample; signs the go/no-go criteria, the cost ceiling and the minimum defect count; makes the final call |
| Senior Buyer | Reconciliation, shadow decisions and the weekly log |
| Contract Specialists | Manual first pass as today, with self-logged minutes; one completes the hand audit |
| Deputy City Attorney | Rulebook review, retention rules, rulings on policy disagreements and on like treatment |
| ERP/IT Analyst | Connectors, packet conversion, identity proxy, on-call for FAILED_MODEL packets and outages |
| Engagement team | Live provider wiring and recording, the weekly log with the Senior Buyer, replay-eval re-runs, the end-of-season report |

## Sequence

1. **Before the season.** Close the prerequisites and customer action items, freeze the configuration, sign the go/no-go criteria.
2. **Each pilot solicitation.** Opening, manual first pass, system review, reconciliation, determination, shadow decisions.
3. **Each week.** Reconcile and update the disagreement log.
4. **End of season.** Close the log, compute the measures above, hold the go/no-go meeting. If the city's retention rules allow, add the recorded pilot packets to the eval as a new split; the harness has dev and test splits today.
