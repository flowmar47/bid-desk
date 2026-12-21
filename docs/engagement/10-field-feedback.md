# 10 Field feedback

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

To the platform team, from the bid-desk engagement. Sources: [contracts.md](../design/contracts.md), [evals/recording-log.md](../../evals/recording-log.md), [05-eval-report.md](05-eval-report.md) and the git history.

## What should become a platform primitive

**Fail-closed three-valued outcomes. Earned.** Rules separate absent (NOT_FOUND), unchecked (UNVERIFIED) and PASS, and only a verified value reaches PASS. False PASS on material defects was 0 of 42 for every graded configuration, the regex baseline with no model and the gold-facts oracle included. Limits: an omission still reads as PASS in three places (an omitted qualification, an absent insurance note, an unnamed subcontractor left out entirely), and a verbatim quote from the wrong line verifies.

**Exact-substring citation checks. Not yet earned by measurement.** It is deterministic and cheap. But no recorded prompt-v2 citation failed: 2,356 of 2,356 verify, and switching the verifier off left every C2 outcome unchanged. Only unit tests with forged quotes show it changing an outcome. It also passes over-wide spans: 250 test values carrying a unit or a printed label all verified.

**The equal-treatment guard. Earned on scripted cases only.** It blocks the award memo while like findings, keyed by rule and reason code, carry unlike decisions without a reason. It is correct on 10 of 10 scripted scenarios. It checks that a reason exists, not that it is good, and has met no real officer's decisions.

**Keyed replay with a recording identity. Earned.** The key covers config, prompt, schema, packet, repeat and effort. Each recordings directory holds one resolved model and one CLI version. CI rebuilds every published number offline and fails on drift. When effort became part of the key, recordings made under an unknown effort could no longer replay as low-effort ones; dev was re-recorded instead (commit 3fa26dc).

**A recording run that stops on infrastructure failures. Earned by design, not yet exercised.** A rate limit, an unreadable CLI version, or a success that names no model stops the run unsaved, with exit 3. Timeouts and schema give-ups are recorded as final model results. All 146 test-split calls succeeded, so no stop fired during the graded recording.

## Where the tooling and the model made the work harder

**1. Structured output re-generates inside one call.**
Observation: a schema call can be generated more than once inside a single CLI invocation. The result shows only a turn count.
Evidence: 7 of 42 graded Haiku-tier calls on prompt v2 did this. Their median API time was 56.6 s against 30.2 s for the other 35 (post-test analysis, section 6), and they set the p95 at 56.7 s. The Sonnet tier did it on none.
Request: report each generation, why it re-generated, and its tokens and time, or offer a mode that fails instead of retrying silently.

**2. Effort inherited from the host environment.**
Observation: the first dev recordings passed the parent environment to the CLI, and effort was neither pinned nor recorded.
Evidence: commit fdeb548 added effort to the recording key, and commit 3b5c705, later in the same round of fixes, introduced an allowlisted environment and passed effort to the CLI. Commit 1771977 dropped a probe "recorded under the inherited environment". No recording made before that round of fixes was keyed by effort, and no recording, then or now, echoes the effective effort in its result object. Effort matters: the dev sweep runs at 28.2 s p50 at low effort and 50.0 s at the highest.
Request: echo the effective effort, and every other setting that changes generation, in the result object. Make environment-driven defaults opt-in for headless runs.

**3. No documented headless shape for a usage-limit rejection.**
Observation: the recorder must tell a quota rejection from a model answer, and the headless shape is undocumented.
Evidence: during recorder review the account hit a usage limit in another tool, reported as HTTP 429. The CLI's shape was never observed, so every plausible shape was traced. One, a success frame carrying the notice as its reply, would have been saved as a schema failure. Fix round 3 closed it. The structured-output give-up subtype is still unverified.
Request: document the result frames for quota exhaustion, rate limiting and structured-output give-up, with stable subtypes.

**4. A CLI that can update mid-run.**
Observation: another process can replace the installed binary during a run, whatever the child's autoupdater setting.
Evidence: the recorder reads the version before every call and refuses to mix versions in one directory. The graded run stayed on one version; the guard has not fired.
Request: a way to pin the binary for a session, and the version in every result frame.

**5. "As written" is ambiguous about spans.**
Observation: the prompt asks for values as written and is silent on units and printed labels. Dev never forced the unit question.
Evidence: on two test layouts dev lacked, the model kept a unit after 246 correct quantities. It kept a printed label on 4 addenda lines, as it had twice on dev. In one stability repeat, 32 quantity strings on two packets differed from the first run (post-test analysis, section 7). Outcomes held only because no rule reads that quantity.
Request: schema-level span conventions per field (value only, unit excluded, label excluded) that the model follows consistently.

**6. One stable misclassification that verification cannot catch.**
Observation: the Haiku tier records a plain sentence about traffic control as a qualification condition on one clean packet, Q-2026-006-B01.
Evidence: 4 of 4 calls containing that line. The prompt's own condition example is also about traffic control; whether that caused the error is not measured. The quote verifies, so an escalation trigger built on verification never fires. The Sonnet tier gets it right at about 13 times the cost per packet.
Request: routing keyed on output class, for example every reported qualification, not only on verification failures.
