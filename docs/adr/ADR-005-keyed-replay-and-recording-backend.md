# ADR-005: Keyed replay, the CLI recording backend and the SDK production path

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

**Status:** Accepted.

## Context

Quality, latency and cost have to be measured on real model output. CI has to re-run that measurement on every change without an API key, without network access and with byte-identical results. The engagement has no API key. A logged-in `claude` CLI is available on the recording machine.

## Decision

**Recording key.** Every extraction request has a key ([`src/bidesk/contracts/provider.py`](../../src/bidesk/contracts/provider.py), `ExtractionRequest.key`): the SHA-256 of canonical JSON holding the config id, model alias, prompt version, hashes of the system prompt, user prompt and JSON schema, the packet's SHA-256, the repeat number and the effort. Resolved model ids are recorded, not keyed. Recordings live at `evals/recordings/<config_id>/<key>.json` and are written atomically.

**Strict replay.** `ReplayProvider` ([`src/bidesk/core/providers/recording.py`](../../src/bidesk/core/providers/recording.py)) looks a request up by key and checks the stored prompt, schema and packet hashes. A missing or mismatched recording raises `StaleRecording`, which names `make record`. There is no live fallback. `review`, `demo`, `serve` and `eval` use only the oracle, the regex baseline or replay (`provider_for` in [`src/bidesk/cli.py`](../../src/bidesk/cli.py)).

**Recording backend.** `ClaudeCLIProvider` ([`src/bidesk/core/providers/claude_cli.py`](../../src/bidesk/core/providers/claude_cli.py)) makes one headless `claude -p` call per request:

- tools, MCP servers, slash commands, settings files and session persistence are disabled, and the child runs in a fresh empty directory;
- the system prompt and, for a schema request, the JSON schema go in flags; the user prompt goes on stdin; each call has a budget cap;
- the environment is an allowlist: only `PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TMPDIR` and `TERM` are inherited, and `DO_NOT_TRACK`, `DISABLE_TELEMETRY` and `DISABLE_AUTOUPDATER` are pinned to `1`. The first dev recordings passed the parent environment through and did not key or record effort, so a setting on the recording host could change every call without leaving a trace. The first round of fixes, commits fdeb548 and 3b5c705, keyed effort and added the allowlist, and commit 3fa26dc re-recorded dev;
- effort is pinned per config in [`evals/configs.yaml`](../../evals/configs.yaml) under a rule committed before the effort sweep ran. It is passed as `--effort` and is part of the recording key;
- only allowlisted raw output keys are stored;
- the CLI version is read before every call, because another process on the machine can update the installed binary mid-run, and each recording stores it.

`bidesk record --config <id>` ([`src/bidesk/evals/record.py`](../../src/bidesk/evals/record.py)) runs it under a budget, reuses saved recordings, and refuses to save a result whose resolved model ids or CLI version differ from the config's saved recordings. The test split was recorded once, under a protocol committed before the first test call ([evals/recording-log.md](../../evals/recording-log.md)): 146 calls, all successful, on one CLI version, at an estimated $5.15 list price. The recordings were committed before the first eval read them.

**Failure semantics.**

| Event | Recorded | Effect |
|---|---|---|
| Model answer | Yes | Validated; at most one schema-repair retry, itself recorded. |
| Timeout, CLI gives up on structured output | Yes, with fixed error text | The attempt failed; the packet is FAILED_MODEL unless a routed config's escalation succeeds. The recorded failure is final: replay returns it and the recorder reuses it instead of retrying. |
| Rate limit (429) left after the CLI's retries | Never by `bidesk record` | Throttling measures the account's quota, not the model, so the recorder stops with exit 3 and a later run makes the call again. A live review would class it as a model failure and the packet as FAILED_MODEL. |
| Missing binary, refused login, unreadable CLI version, per-call budget cap, any other API error, connection failure, exit with no result object, a success that names no model or bills no output | Never | `ProviderUnavailable`. The recorder stops with exit 3. A later run makes the call again. |

**SDK provider** ([`src/bidesk/core/providers/anthropic_sdk.py`](../../src/bidesk/core/providers/anthropic_sdk.py)). This is the production path. It forces one `record_extraction` tool for schema requests, caches the system prompt and sends effort in the request. The alias-to-model mapping is required runtime configuration; no model id is in the source. It is contract-tested against stub transports returning Messages-API-shaped fixture responses ([`tests/core_extraction/test_extraction_anthropic_sdk.py`](../../tests/core_extraction/test_extraction_anthropic_sdk.py)). It has never run live, because no API key exists, and nothing in the CLI or service constructs it yet.

## What replay proves and what it does not

| Replay proves | Replay does not prove |
|---|---|
| It re-checks the parsers, citation verifier, rules, guard, graders and scorecard on every run against real recorded model behaviour. | It cannot evaluate a prompt, model or effort that was not recorded. A changed request is stale, not scored. |
| `results.json` is byte-identical across reruns from the same recordings. | How the SDK path behaves. Its transport, tool forcing and retries differ from the CLI's, so a CLI recording is evidence about the CLI path. |
| A re-recorded or edited response changes the recordings digest, even under the same key. For the recordings the recommended config replays on the test split, the baseline gate then fails until someone re-freezes on purpose. | Today's latency or cost. Both date from recording time; cost is a list-price estimate that depends on prompt-cache state. |
| | Run-to-run variance beyond the recorded stability repeats. |

## Consequences

- CI needs no key: `make check` runs `bidesk eval --check --gate`, `bidesk report --check` and the post-test analysis check offline.
- Any change to a prompt, schema, alias, effort or packet needs a re-record, which costs money and needs a logged-in CLI.
- A failed packet cannot be retried away. Starting over means re-recording the whole config.
- Recorded latency includes the CLI's own re-generations. A schema call can be generated more than once inside one CLI call, and the result shows it only as a turn count. 7 of 42 graded C2 test calls did this; their median API time is 56.6 s against 30.2 s for the other 35, and they set C2's p95.
- Open items: wire the SDK provider into `review` and `serve` behind a key, and run one live smoke test. The CLI's structured-output give-up subtype is still unverified: no recorded call, the test split included, produced one.

## Alternatives considered

- **Live calls in CI.** Rejected. They need a key, cost money on every push and are not reproducible.
- **Record through the SDK.** Not possible without a key.
- **Fixture responses for the eval.** Rejected. They measure the fixtures, not a model. Fixtures serve only the SDK contract tests.
- **Nearest-match replay.** Rejected. It would score a prompt that was never sent.
