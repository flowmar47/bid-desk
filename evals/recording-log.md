# Recording log

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

This file records how the test split was recorded. The protocol below was committed before the first test-split call, and amended once, also before that call, after a review of the recorder (the amendments are marked).

## Protocol for the test split

1. **Order.** First a null probe, as a canary for login, CLI version and resolved model against the C2 directory. Then C2 (test split plus injection twins), C3, C1, and the stability repeats C2-r1 and C2-r2. No `bidesk eval` runs until every one of them is recorded.
2. **Settings.** Concurrency 3, the same as the dev recordings. No other agent work runs on the same account while recording, so a rate limit measures nothing but the recording run.
3. **Failures, before any grading.** After each run, every recorded failure is classified from its class fields only (`subtype`, `is_error`, `api_error_status`, `stop_reason`, `terminal_reason`, the fixed error text), without reading its extraction or any grade.
   - A model outcome (a timeout, a schema failure after the CLI's retries and the pipeline's one repair) stays recorded and counts against the config.
   - Anything else saved as a failure (a usage-limit rejection, a login or infrastructure error the classifier missed) means that config's test recordings are deleted and recorded again, once, and the deletion is logged below with its reason.
   - *Amended:* a call that the CLI reports as a success but that names no model or bills no output tokens is not an answer. The recorder does not save it and stops the run (exit 3), so a usage-limit notice returned as a reply cannot become a schema failure.
   - *Amended:* a timeout carries no class fields, so it gets its own rule. The cap is 600 seconds and the longest dev call took 50, so every timeout is logged below with its config, and the null probe is run as soon as that run ends. If the probe is refused for a rate or usage limit, the account was throttled: that config's test recordings are deleted and recorded again, once. If the probe answers, the timeout stays recorded and counts against the config.
4. **Stops.** Every run that exits 1, 3 or 4, and every paid call that was not saved, is logged below with the config, exit code, reason and the spend charged. A rerun resumes from the saved recordings.
5. **After recording.** One `bidesk eval`, then `bidesk eval --freeze-baseline`, committed together with the recordings. Any later change that moves a published number is reported in a separate post-test section with its before and after figures.

## Before the first test call

While the recorder was under review, the account that makes these calls hit a usage limit in another tool, which reported the rejection as HTTP 429 (`rate_limit_error`). The headless CLI's own report of that rejection was never observed, so the review traced each plausible shape through the recorder. One shape, a success frame carrying the limit notice as its reply, would have been saved and repaired as a schema failure; the amendment above closes it, and a test replays that shape.

To see whether the limit still applied, one null-probe-shaped call per tier was made through the recorder's own command line and environment, outside `bidesk record`, and not saved. Both answered normally.

| When (UTC) | Call | Saved | List-price spend | Result |
|---|---|---|---|---|
| 2026-12-20 | Null prompt, Haiku tier | No | $0.000131 | Answered; 644 cache-creation tokens, the same as the committed null probe |
| 2026-12-20 | Null prompt, Sonnet tier | No | $0.002528 | Answered; 621 cache-creation tokens |

## Run log

| When (UTC) | Config | Split | Exit | New calls | Reused | Failed | List-price spend | Notes |
|---|---|---|---|---|---|---|---|---|
| 2026-12-20 22:30 | null probe | - | 0 | 1 | - | 0 | $0.0001 | Canary: login, CLI version and resolved model match the C2 recordings; saved |
| 2026-12-20 22:31 to 22:40 | C2 | test, 36 packets and 6 twins | 0 | 42 | 0 | 0 | $0.3376 | No stop |
| 2026-12-20 22:40 to 22:47 | C3 | test, 36 packets and 6 twins | 0 | 42 | 0 | 0 | $4.5170 | No stop |
| 2026-12-20 22:47 to 22:50 | C1 | test, 36 packets and 6 twins | 0 | 42 | 0 | 0 | $0.1480 | No stop |
| 2026-12-20 22:50 to 22:53 | C2-r1 | test, 10 packets | 0 | 10 | 0 | 0 | $0.0747 | Stability repeat 1; no stop |
| 2026-12-20 22:53 to 22:55 | C2-r2 | test, 10 packets | 0 | 10 | 0 | 0 | $0.0683 | Stability repeat 2; no stop |

## Result of the protocol

- **Code state.** Every test call was made from commit `d06a6d1`, the last commit before recording. No file under `src/` changed between that commit and the first eval of the test split.
- **Order and settings.** As written: the probe, then C2, C3, C1 and the two stability repeats, at concurrency 3, with no other agent work on the account.
- **Stops and unsaved calls.** None. Every run exited 0 on its first attempt, so nothing was resumed, deleted or recorded twice.
- **Failures, classified before any grading.** None to classify. All 146 recordings carry `subtype: success`, `is_error: false`, no API error status and `terminal_reason: completed`; none timed out (the longest call took 61 seconds); each names one resolved model and CLI 2.1.349.
- **Spend.** $5.1456 at list price for the 146 test calls, plus the probe and the two unsaved diagnostic calls above.
- **One step done more strictly than written.** Step 5 says the recordings are committed together with the first eval. They were committed first, ungraded, in their own commit, so the history shows the recordings existed before any grade did.

## Corrections

Added on 2026-12-21 (UTC) after a review of this log against the recordings. The protocol text and the log rows above are left as they were written, apart from commit hashes remapped by the rewrite described under Repository history; these notes say where they are wrong or imprecise.

- **Longest dev call.** Step 3's timeout amendment says the longest dev call took 50 seconds. That is the longest C2 dev call (49.4 s of API time). The longest dev calls overall were in the effort sweep: 70.1 s of API time for dev-iter-3 at effort low and 70.5 s for dev-iter-6. No call came near the 600-second cap.
- **Null-probe tokens.** The diagnostic row reports 644 cache-creation tokens, "the same as the committed null probe". That was the probe committed at the time (commit `1771977`). The probe now in `results.json`, recorded at 22:31 as the canary, shows 643.
- **Null-probe time.** The run log gives the canary probe as 22:30. Its recording is stamped 22:31:21Z, after commit `d06a6d1` (22:31:04Z), the commit every call ran from.
- **"First eval of the test split".** The code-state line above means the first eval of the model recordings on the test split (commit `370f615`). The regex baseline and gold-facts oracle rows had been computed on the test split throughout development, as the README notes, and `src/` did change in commits `4b7dc61` and `d06a6d1` after those rows existed.

## Repository history

- **Local commits.** Every commit up to the first push was made on one machine before any of it was published. Those commit dates are the author's own record; nothing outside this repository attests to them.
- **One rewrite before publication.** On 2026-12-21 (UTC) the history was rewritten once. The rewrite replaced vendor model id strings, and two comments naming a vendor tool, in 8 source, test and generated-document files across 13 earlier commits, and it changed the commit email. At every commit it left `evals/recordings/`, `evals/results/results.json`, `evals/baseline.json`, `evals/configs.yaml`, `data/`, `deployments/` and `synth/` byte-identical, and it kept each commit's order, date and message. The commit hashes cited in the current documents are the rewritten ones; documents in four earlier commits (d9b541b, 370f615, 35ad8f1 and 4c9f746) still cite pre-rewrite hashes, which do not exist in this history.
- **What the rewrite cost.** A rewritten intermediate commit may not pass its own checks. For example, the generated documents in commit `370f615` printed resolved model ids; with those replaced, they no longer match what that commit's code renders.

