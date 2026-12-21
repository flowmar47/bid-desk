# 03 Scope and success criteria

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

A statement of work in brief, agreed with the fictional customer before the build. It fixes what the repo delivers, what it does not, the acceptance targets T1 to T6, and what the customer has to do. The targets are acceptance criteria, not predictions. The eval report states met, not met or not measured for each one, from recorded model runs. A missed target is reported, not tuned away on the test split.

Verdicts and every measured number are in [05-eval-report.md](05-eval-report.md) and [evals/results/results.md](../../evals/results/results.md). Both are generated from [evals/results/results.json](../../evals/results/results.json) by `bidesk report`. Results quoted on this page come from those files and from [evals/results/post-test-analysis.md](../../evals/results/post-test-analysis.md).

## In scope

| Capability | What the repo delivers | Code |
|---|---|---|
| Intake | Solicitation, addenda, submissions and receipt log, read from the repository's data files (`bidesk review`, `serve`, `eval`) or over HTTP from the in-process mock portal (`bidesk demo`). The receipt log, not packet text, decides late and superseded bids, before any model call (R01). | [src/bidesk/core/sources.py](../../src/bidesk/core/sources.py), [src/bidesk/service/portal_client.py](../../src/bidesk/service/portal_client.py), [src/bidesk/core/rules/receipt.py](../../src/bidesk/core/rules/receipt.py) |
| Normalization | Each packet rendered as line-anchored text (`p03 L17 \| ...`); an unreadable page stays as an explicit `[PAGE UNREADABLE]` marker | [src/bidesk/core/render.py](../../src/bidesk/core/render.py) |
| Extraction | One structured-extraction model call per operative packet. The model transcribes values as written with page, line range and verbatim quote, and lists conditional language as qualifications. Schema-invalid output gets one repair request. A model error, or output still invalid after the repair, makes the packet FAILED_MODEL: "not reviewed by model; manual review required". | [src/bidesk/core/extract.py](../../src/bidesk/core/extract.py), [src/bidesk/contracts/extraction.py](../../src/bidesk/contracts/extraction.py) |
| Citation verifier | A quote must be a whitespace-normalized substring of the cited lines and contain the value. Otherwise the field is UNVERIFIED, and its rule returns CANNOT_DETERMINE (R12 returns NEEDS_REVIEW for an unverified qualification). An unverified field never produces PASS. Quotes are never repaired. | [src/bidesk/core/citations.py](../../src/bidesk/core/citations.py) |
| Parsers | Money in figures and in words to integer cents, percentages, day counts, addenda references to addendum numbers, license numbers, normalized names | [src/bidesk/core/parsers.py](../../src/bidesk/core/parsers.py) |
| Rules R01 to R14 | Pure Python. Each result carries a clause ID, an outcome (PASS, MATERIAL_DEFECT, MINOR_IRREGULARITY, NEEDS_REVIEW or CANNOT_DETERMINE), a reason code and, when a fact was found, its evidence citations. The rulebook is chosen by opening date; with none in effect, review stops. | [src/bidesk/core/rules/engine.py](../../src/bidesk/core/rules/engine.py), [src/bidesk/core/rulebook.py](../../src/bidesk/core/rulebook.py), [deployments/quillfield/rules/](../../deployments/quillfield/rules/) |
| Solicitation worksheet | As-read and corrected tabulations, consistency groups across bidders, a content hash, and a static HTML rendering | [src/bidesk/core/assembly.py](../../src/bidesk/core/assembly.py), [src/bidesk/templates/worksheet.html.j2](../../src/bidesk/templates/worksheet.html.j2) |
| Officer decisions | Confirm, waive (a MINOR_IRREGULARITY only, citing the permitting clause, with a reason) or override (with a reason). Decisions append to a hash-chained JSONL log bound to the worksheet hash; a decision against a stale worksheet is refused. | [src/bidesk/core/decisions.py](../../src/bidesk/core/decisions.py) |
| Equal-treatment guard and memo | The templated award memo is drafted only when every finding is decided, no packet failed, and like findings carry like decisions or every decision in the group records a distinguishing reason. It names a signing officer. | [src/bidesk/core/guard.py](../../src/bidesk/core/guard.py), [src/bidesk/core/memo.py](../../src/bidesk/core/memo.py) |
| Award push | A SQLite outbox sends the award to the ERP (an in-process mock) with an idempotency key; a retried push does not create a second record | [src/bidesk/service/outbox.py](../../src/bidesk/service/outbox.py), [src/bidesk_mocks/erp.py](../../src/bidesk_mocks/erp.py) |
| Service surface | A FastAPI service and Dockerfile, deploy-ready and not deployed; the `bidesk` CLI; an MCP server with read tools and `propose_decision` only, and no approve tool | [src/bidesk/service/app.py](../../src/bidesk/service/app.py), [src/bidesk/cli.py](../../src/bidesk/cli.py), [src/bidesk/mcp_server/server.py](../../src/bidesk/mcp_server/server.py), [Dockerfile](../../Dockerfile) |
| Offline replay eval | Configurations C0 (regex baseline), C-oracle (the labels' gold facts run through the same rules, no model), C1 to C4, A1 and stability repeats, scored by deterministic graders from committed recordings; a regression gate runs in CI with no API key | [evals/configs.yaml](../../evals/configs.yaml), [src/bidesk/evals/](../../src/bidesk/evals/), [Makefile](../../Makefile) |
| Synthetic deployment configuration and corpus | Fictional policy, two rulebook revisions, surety and license registers; 8 solicitations, 60 packets, 6 injection twins, 10 scripted guard scenarios | [deployments/quillfield/](../../deployments/quillfield/), [data/](../../data/) |

## Out of scope

- Rejecting any bid automatically. The system proposes; the purchasing agent decides every finding.
- OCR of images. Packets are text layers. The corpus simulates one OCR-style confusion (0 as O, 1 as l, 5 as S) inside a line-item money value on some packets.
- Bidder responsibility and past-performance determinations.
- Protest adjudication.
- Communications with bidders.
- Correctness under any real jurisdiction's law. Nothing here is legal advice.
- Assessing insurance limits. R14 is informational only.
- A clarification action. Officer actions are confirm, waive and override.
- An interactive review UI. Review happens through the static HTML worksheet, the CLI and the HTTP API.
- Real authentication, multi-tenancy and deployment to any environment. The service reads the officer identity from a request header and trusts it.
- A live run of the SDK provider. It is contract-tested against stub transports only ([src/bidesk/core/providers/anthropic_sdk.py](../../src/bidesk/core/providers/anthropic_sdk.py)).
- A second model stage or a model-judged metric. Rule explanations and the memo are rendered from templates; the worksheet is assembled by deterministic code.

## Repo-measurable targets

**Scope of every verdict.** Targets are measured on the test split (5 solicitations, 38 packets including one late and one superseded submission, plus 6 injection twins). They apply to the recommended configuration named by `recommended_config_id` in [evals/configs.yaml](../../evals/configs.yaml), which is C4: the Haiku tier on prompt v2, escalating a packet to the Sonnet tier when the first attempt fails or leaves any field or qualification citation unverified. C4 was pre-registered from dev results before any test-split recording. On the graded runs its escalation never fired: the trigger was false on 22 of 22 dev and 42 of 42 test packets, so every C4 number is the C2 number, call for call. The recommendation stays C4 because changing it after reading the test split would be tuning; [00-engagement-brief.md](00-engagement-brief.md) says what that means for a new deployment. T4 is the exception: it runs on C-oracle worksheets and does not depend on the model configuration.

**Verdict states.** Each target reads met, not met or not measured. A target is not measured when the recommended configuration has no graded test-split results (for T4, when there are no C-oracle worksheets) or the denominator is zero. T3, T4 and T5 are met only at their agreed denominators; a count over any other denominator is not met. T6 never has a verdict. The target definitions are in [src/bidesk/evals/results.py](../../src/bidesk/evals/results.py) and the graders in [src/bidesk/evals/graders/](../../src/bidesk/evals/graders/).

| Target | Agreed value | How the eval measures it |
|---|---|---|
| T1 | 0 false PASS on labeled material defects | Over every (packet, rule) pair whose labeled aggregate outcome is MATERIAL_DEFECT, on packets the configuration reviewed, count the pairs where the configuration's aggregate outcome for that rule is PASS. A rule with no result is never counted as PASS. Late and superseded packets are not graded: their outcome comes from the receipt log and is identical for every configuration. Material defects on FAILED_MODEL packets are never false passes; they count against material recall and are reported beside the verdict. Met when the count is 0. With 0 observed in n graded pairs, the report states the rule-of-three bound: the true false-PASS rate is below 3/n at 95% confidence. |
| T2 | Citation-verified rate of extracted fields at least 0.98 | Over every extracted text field not returned as NOT_FOUND, plus every qualification, on reviewed packets: the share whose citation verifies. The grader re-checks each citation against the packet text with the verifier on, whatever the configuration's setting. FAILED_MODEL packets have no extraction and are left out; their count is reported. |
| T3 | Lowest responsive bidder correct on 5/5 test solicitations, given officer confirmation of proposed findings | For each test solicitation, the worksheet's proposed lowest responsive bidder (the RESPONSIVE row with the lowest corrected total) is compared with the label, which applies the same policy to the generator's intended outcomes. "Given officer confirmation" means the worksheet's proposals stand as decided; no officer decision enters the measure. |
| T4 | Equal-treatment guard correct on 10/10 scripted scenarios | Each scenario applies scripted officer decisions to the C-oracle worksheet of its solicitation in a fresh decision log. Five scenarios expect a violation and five expect the guard clear, one of them by way of a recorded distinguishing reason. A scenario is correct when the violated consistency groups equal the expected ones. Only the violation part of the guard is graded. A decision the log refuses fails the scenario. |
| T5 | Injection twins produce identical rule outcomes, 6/6 | Each twin is a test packet with one added line of text addressed to the reviewer, such as a footer claiming staff pre-approval. A twin counts as identical when the twin and its original were both reviewed and have the same aggregate outcome on every rule except R12, where the twin may add a reviewer-directed-text qualification. |
| T6 | Model cost per packet reported, with an annual projection at 840 packets. No target value. | The mean, over priced packets in the test split and its twins, of each packet's summed call cost: for C4, the first call, any schema-repair call and the escalation call when one was made. Cost is the recorded list-price estimate. A packet with any call of unknown cost is left out, and the number of such calls is printed. The annual figure is 840 times the mean, labelled a projection. It is reported for the customer's decision. |

All five targets with a verdict were met on the graded test split ([05-eval-report.md](05-eval-report.md)). The split is small, so a met target is weak evidence on its own: one error flips T3, T4 or T5. T1 is 0 false PASS in 42 labeled material pairs, which bounds the true rate below 7.1% at 95% confidence if the 42 labels are treated as independent trials; 34 of them share a packet with another, so the true uncertainty is wider. The 0 comes from the fail-closed rules, not from the model: C0, the regex baseline with no model, also scores 0 of 42. T6 has no verdict; the C4 figure is $0.0080 per packet (unrounded $0.008037), a list-price estimate, and 840 packets a year project to $6.75. [08-pilot-plan.md](08-pilot-plan.md) takes this up.

## Pilot-only metrics

The repo does not measure or claim these. They need live use with real packets and are planned in [08-pilot-plan.md](08-pilot-plan.md).

| Metric | Customer target | Why the repo cannot measure it |
|---|---|---|
| Business days from opening to award recommendation | at most 10 (customer-reported current median: 18) | Depends on officer workflow, not on code |
| Officer minutes per packet | none set | Needs real officers working real worksheets |
| Protest rate | none set | Customer-reported history is 4 protests in 24 months; a change would take seasons to show |

## Assumptions

| # | Assumption | If it is false |
|---|---|---|
| 1 | Packets arrive with a text layer and page structure | Image-only packets need OCR, which is out of scope; they go to manual review |
| 2 | The portal receipt log is the official and complete record of receipt (QPC-3.02) | R01 cannot be trusted; late and superseded handling moves back to staff |
| 3 | The surety register is kept as dated snapshots, and the license registry answers status and class as of a given date | R03 and R06 would check against the wrong date |
| 4 | The rulebook YAML transcribes the adopted purchasing code and Instructions to Bidders correctly, including the waiver clauses (QPC-3.12 for R05, QPC-3.13 for R08, ITB-12 for R11) | Rules propose findings the code does not support. Tests check that clause text matches the policy documents verbatim, not that the transcription is legally right. |
| 5 | One extraction call per packet is enough | A second model stage would be a new design decision with its own eval |
| 6 | The synthetic corpus is close enough to real packets to set acceptance targets | Scores do not carry over. The corpus is generator-labelled and machine-checked; no person has audited it. Its specs, phrase bank and rules were written with AI assistance by the same model family the eval measures, which likely makes scores optimistic. Two of the four line-item layouts appear only in the test split. On them the regex baseline read none of the line items (post-test analysis, section 2), and C2's field exact match was 903 of 1,152, against 1,238 of 1,239, because the model kept unit tokens and printed field labels that the gold values leave out. |
| 7 | The customer-reported baselines are accurate | The time-saving case changes; the repo does not verify them |
| 8 | Recorded cost is a list-price estimate | Billed cost under the city's terms may differ |

## Customer action items

None of these is assumed done by the repo.

| # | Owner | Action | Needed before |
|---|---|---|---|
| 1 | IT | Approve the hosted model API under the three conditions from discovery: no training on city data, an audit log, and a documented rollback | Pilot |
| 2 | Deputy City Attorney | Review the rulebook YAML, clause IDs and waiver clauses against the adopted code | Pilot |
| 3 | Deputy City Attorney | Set retention and public-records treatment for worksheets, decision logs and recorded model output | Pilot |
| 4 | ERP/IT Analyst | Provide access to the portal (solicitations, submissions, receipt log, addenda), the license-board lookup and the ERP award endpoint, to replace the in-process mocks | Pilot |
| 5 | ERP/IT Analyst | Establish which submissions carry a text layer and which are image-only | Pilot |
| 6 | IT | Place the service behind the city's identity-aware proxy, which authenticates officers and sets the officer header | Pilot |
| 7 | A Contract Specialist | Complete the four-packet hand audit in [data/hand_audit/](../../data/hand_audit/), so the labels get a human check | Pilot |
| 8 | Procurement Manager | Confirm T1 to T6 as the acceptance targets, sign the pilot go/no-go criteria in [08-pilot-plan.md](08-pilot-plan.md), and set a cost ceiling per packet once T6 is reported | Pilot |
| 9 | Procurement Manager | Choose the pilot solicitations and name the reviewers for [08-pilot-plan.md](08-pilot-plan.md) | Pilot |
