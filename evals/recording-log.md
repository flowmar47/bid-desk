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
