# Recording log

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

This file records how the test split was recorded. The protocol below was committed before the first test-split call.

## Protocol for the test split

1. **Order.** First a null probe, as a canary for login, CLI version and resolved model against the C2 directory. Then C2 (test split plus injection twins), C3, C1, and the stability repeats C2-r1 and C2-r2. No `bidesk eval` runs until every one of them is recorded.
2. **Settings.** Concurrency 3, the same as the dev recordings. No other agent work runs on the same account while recording, so a rate limit measures nothing but the recording run.
3. **Failures, before any grading.** After each run, every recorded failure is classified from its class fields only (`subtype`, `is_error`, `api_error_status`, `stop_reason`, `terminal_reason`, the fixed error text), without reading its extraction or any grade.
   - A model outcome (a timeout, a schema failure after the CLI's retries and the pipeline's one repair) stays recorded and counts against the config.
   - Anything else saved as a failure (a usage-limit rejection, a login or infrastructure error the classifier missed) means that config's test recordings are deleted and recorded again, once, and the deletion is logged below with its reason.
4. **Stops.** Every run that exits 1, 3 or 4, and every paid call that was not saved, is logged below with the config, exit code, reason and the spend charged. A rerun resumes from the saved recordings.
5. **After recording.** One `bidesk eval`, then `bidesk eval --freeze-baseline`, committed together with the recordings. Any later change that moves a published number is reported in a separate post-test section with its before and after figures.

## Run log

| When (UTC) | Config | Split | Exit | New calls | Reused | Failed | List-price spend | Notes |
|---|---|---|---|---|---|---|---|---|
