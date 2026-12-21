# 07 Deployment runbook

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

The review service is deploy-ready, not deployed. This runbook covers running it, configuring it, watching it, and recovering when it fails. It also covers changing the rulebook and re-recording model runs.

The container replays recorded model runs and never calls a model. Model rate limits and key handling therefore apply only to recording on an operator workstation and to the SDK path, which no command builds. Inside the container, rate limits apply to the ERP outbox.

## Container

```sh
docker build -t bid-desk .
docker run -p 8000:8000 -v bidesk-out:/app/out bid-desk
```

| Item | Value, from [Dockerfile](../../Dockerfile) and [.dockerignore](../../.dockerignore) |
|---|---|
| Base | `python:3.12-slim`, with `uv` 0.13 copied in. Dependencies install with `uv sync --frozen --no-dev`. |
| Copied | `src/`, `deployments/`, `data/`, `evals/configs.yaml`, `evals/recordings/` |
| Excluded | `.git`, `.venv`, `.env`, caches, `*.sqlite3`, `*.db`, `out`, `data/labels`, `tests`, `synth`, `docs`. Without labels, the image cannot serve the C-oracle config. |
| User | `bidesk`, uid 10001 |
| State | Volume `/app/out`: `bidesk.sqlite3` (worksheets, outbox, proposals) and `<solicitation>/decisions.jsonl` |
| Command | `bidesk --out /app/out serve --host 0.0.0.0 --port 8000` |

**Start-up check.** `serve` replays `--config`, or `recommended_config_id` from [evals/configs.yaml](../../evals/configs.yaml) (currently C4). It refuses to start, with exit 1, when that file is missing or a needed recordings directory is empty. For C4 those are `evals/recordings/C2/` and `evals/recordings/C3/`. It does not check that the recordings cover every solicitation. A solicitation they do not cover answers 409 when reviewed ([cli.py](../../src/bidesk/cli.py), `review_inputs_present`).

**Before a real deployment:**

- Run one replica. State is SQLite, and outbox drains are serialized within one process only. Moving the worksheet, proposal and outbox stores to Postgres is the path to more replicas ([service/app.py](../../src/bidesk/service/app.py)).
- The Dockerfile runs `chown -R bidesk /app`, so the runtime user can write the code and recordings as well as `/app/out`. Limit write access to `/app/out`.
- The ERP client is the in-process mock, and its records live in memory, so they are lost on restart. Pointing an `httpx.Client` at the real ERP is a code change in `build_service_app` ([cli.py](../../src/bidesk/cli.py)).
- The service speaks plain HTTP and trusts the `X-Bidesk-Officer` header as sent. Put it behind the city's identity-aware proxy. The proxy terminates TLS, sets the header and strips client copies. Cover `GET /solicitations/{id}/worksheet` too, which takes no identity under mock auth.
- The image holds bid packets and recordings. Treat it and its registry as confidential before the opening. See [06-security-and-data-handling.md](06-security-and-data-handling.md).

## Configuration and secrets

The bid-desk code reads no environment variables for the service, and replaying recordings needs no secret.

| Setting | Where it is set | Default |
|---|---|---|
| Config to replay | `serve --config`, else `recommended_config_id` | C4 |
| Listen address | `serve --host --port` | `127.0.0.1:8000`; the image uses `0.0.0.0:8000` |
| State directory | `--out` | `<repo>/out`; the image uses `/app/out` |
| Officer header, drain interval | `ServiceDependencies` fields in code (`officer_header`, `outbox_drain_interval_seconds`) | `X-Bidesk-Officer`, 5 seconds |
| Per-call budget cap (recording) | `max_budget_usd_per_call` per entry in `evals/configs.yaml` | 0.75 USD |
| Run budget and concurrency (recording) | `bidesk record --budget-usd --concurrency` | 30 USD, 6 |

A real deployment adds secrets: ERP credentials once the real ERP is wired, the proxy's identity integration, and a model API key if the SDK path is wired. Keep them in the city's secret manager and inject them into the process environment at run time. Never put them in the image, `evals/configs.yaml`, logs or recordings. `.dockerignore` already drops `.env`.

## SDK key handling

[anthropic_sdk.py](../../src/bidesk/core/providers/anthropic_sdk.py) is contract-tested against stub transports in [tests/core_extraction/test_extraction_anthropic_sdk.py](../../tests/core_extraction/test_extraction_anthropic_sdk.py). It has never run live. No CLI command or service path builds it.

To use it, a code change builds the provider with a `model_ids` mapping from tier alias (`haiku`, `sonnet`, `opus`) to an API model id, supplied as run-time configuration. No model id lives in source. An unmapped alias raises `ValueError`.

- The code passes no key. The installed SDK resolves credentials in its own order: `ANTHROPIC_API_KEY`, then `ANTHROPIC_AUTH_TOKEN`, then a named profile, workload identity federation variables, or an active profile on disk. Inject the key as `ANTHROPIC_API_KEY`, and keep SDK profile directories out of the image.
- If no credentials resolve, the provider raises `ProviderUnavailable`. No recording is written.
- The CLI recording path never sees this key. Its child process gets an allowlisted environment ([06-security-and-data-handling.md](06-security-and-data-handling.md#the-recording-processs-environment)).
- Open before first live use, from comments in the code: strict tool schemas are untested live (pass `strict_tool_schema=False` if the API rejects them), and the wording of the 400 that triggers the `tool_choice` fallback is unverified. SDK results carry no cost or API duration, and their wall time includes retries.

## Rate limits

| Path | Limit and retry | When retries run out |
|---|---|---|
| Container | No model calls | Not applicable |
| Recording, CLI | `--max-budget-usd` per call, `--budget-usd` per run, `--concurrency` workers, 600-second timeout per call, and the CLI's own retries | A 429 left after the CLI's retries is not saved. The run stops with exit 3, because throttling measures the account, not the model; wait for the quota and rerun, and saved keys are reused. The run budget stops new calls (exit 1). In-flight calls are not reserved against it, so a run can overshoot by up to concurrency times the per-call cap. The per-call cap stops a call with `ProviderUnavailable` (exit 3). |
| SDK, unwired | Client built with `max_retries=3` | A rate limit left after retries is a model failure. Other API status errors and connection errors raise `ProviderUnavailable`. |
| Portal and license registry clients ([retry.py](../../src/bidesk/service/retry.py)) | At most 5 requests. Retries 429, 503 and transport errors with full-jitter backoff from 0.25 s, capped at 8 s, and never sooner than `Retry-After` (seconds form only). A `Retry-After` above 8 s ends the retries. | `PortalUnavailable`. The registry case gives R06 `REGISTRY_UNAVAILABLE`, CANNOT_DETERMINE. |
| ERP outbox ([outbox.py](../../src/bidesk/service/outbox.py)) | At most 5 attempts per award, counted across restarts. Retries 429, 503 and timeouts on the same backoff. A `Retry-After` above 8 s is held in memory and is lost on restart. | FAILED_NEEDS_HUMAN, award 502 |

## Monitoring signals

The service has no metrics endpoint. It exposes `/healthz` and logs one line. Derive everything else from state.

| Signal | Source | Meaning |
|---|---|---|
| `GET /healthz` returns `{"status":"ok"}` | Service | Liveness only. It does not check the database, recordings or ERP. |
| Log line `ERP outbox drain failed; retrying on the next tick` | Service log, with traceback | The background drain raised. Check the database file and the ERP. |
| Outbox rows in `FAILED_NEEDS_HUMAN` | `outbox` table | An award needs a person. See [The ERP push fails](#the-erp-push-fails). |
| Old `PENDING_RETRY` rows | `outbox.updated_at` | The ERP is rate limiting or down. |
| `outbox_attempts` rows still at `started` when no drain is running | `outbox_attempts` table | A crash mid-send. The next drain resends under the same key. |
| 409 from `POST /solicitations/{id}/review` | HTTP | Recordings do not cover the solicitation, or the solicitation id did not match. |
| 409 or 502 from `POST /solicitations/{id}/award` | HTTP | 409: chain, head, guard or key conflict, or an A-B-A re-award refused. 502: FAILED_NEEDS_HUMAN. |
| `FAILED_MODEL` in `packet_status` | Stored worksheet | See the next section. |
| `verify_chain` returns false | Decision log | Stop awards for that solicitation and restore the log from backup. |
| `escalated`, `schema_repair_used`, `calls[].error`, `calls[].cli_turns` | Worksheet `operating` | Model-side drift, once a live provider is wired. On the graded C4 test run `escalated` and `schema_repair_used` are false on every packet and `error` is empty on every call. `cli_turns` above 2 marks a call the CLI generated more than once; 7 of 42 graded C2 calls did, and they set the p95 latency. |

Outbox counts, with the image's Python:

```sh
docker exec <container> python -c "import sqlite3; c = sqlite3.connect('/app/out/bidesk.sqlite3'); print(c.execute('SELECT state, COUNT(*) FROM outbox GROUP BY state').fetchall())"
```

Chain check for one solicitation:

```sh
docker exec <container> python -c "from pathlib import Path; from bidesk.core.decisions import DecisionLog; print(DecisionLog(Path('/app/out/Q-2026-014/decisions.jsonl')).verify_chain())"
```

## FAILED_MODEL on-call path

1. **Detect.** The worksheet shows the packet as `FAILED_MODEL` and NOT_REVIEWED. `bidesk decide` prints `FAILED_MODEL packet needs manual review: <packet>` in its guard status. `POST /award` answers 409, and the guard result lists the packet in `failed_packet_ids`.
2. **Read the cause.** A timeout, or in a live review a rate limit, shows in `operating[<packet>].calls[].error` as fixed text, such as `rate limited (HTTP 429)`. Replayed recordings never carry a rate limit: the recorder refuses to save one. A schema failure that the repair call did not fix leaves `error` empty on both calls, with `schema_repair_used` true. The validation errors are not stored in the worksheet. The rejected output is in the first call's recording. Under C4 the C2 and C3 attempts are both listed.
3. **Know the effect.** The packet has R01 only and is never partly passed. The guard stays blocked for the whole solicitation, so no award memo can be drafted. The code has no action that marks a FAILED_MODEL packet as reviewed by hand.
4. **Officer action.** Review the packet with the manual checklist. If the award cannot wait, run the solicitation through the manual process (next section).
5. **Engineering action.** A recorded failure replays unchanged, and `bidesk record` reuses it instead of retrying. Failures are results, not retries. Retrying only the failed call would drop failures from the scored set. To move on, record the whole config into a fresh config id, re-run `bidesk eval`, and re-freeze the baseline on purpose. A FAILED_MODEL count above the baseline fails `bidesk eval --gate`.

## Rollback to the manual checklist

Before this system, officers used the 2014 word-processor checklist and the spreadsheet bid-tabulation template ([01-discovery-notes.md](01-discovery-notes.md)). Rolling back means returning to them.

1. List outbox rows in `PENDING` or `PENDING_RETRY`. While the service is stopped, nothing drains them. Settle each one in the ERP by hand, or leave the volume untouched so a later restart resends it under the same key.
2. Stop the container. Keep the `out` volume: decision logs, worksheets, proposals and the outbox stay there.
3. Officers work from the checklist and tabulation template. `out/<id>/worksheet.html` and the clause text in [deployments/quillfield/policy/](../../deployments/quillfield/policy/) stay usable as reference.
4. To roll forward, start the image again on the same volume. The SQLite schemas are created if missing. No schema migrations exist, and an earlier image version has not been tested against a newer volume.

### The ERP push fails

FAILED_NEEDS_HUMAN has no transition out in code, and a repeat `POST /award` with the same worksheet and log head returns the same entry. Read the entry's `outbox_attempts` rows for the status and detail. Check the ERP for a record under that idempotency key. If none exists, enter the award in the ERP by hand and note the key.

## Rulebook update

Rules do not enter the prompt or the recording key. A rulebook change needs no re-recording unless the generator rewrites a packet. The existing recordings replay through the new rules. It does change the gated rule-inputs digest, so `bidesk eval --gate` fails until the baseline is re-frozen on purpose, even when no number moves.

1. Add `code_<date>.yaml` under [deployments/quillfield/rules/](../../deployments/quillfield/rules/) with a new revision, its clauses, and all 14 rules, each mapped to a clause. In the current rulebooks only R05, R08 and R11 carry a waiver clause, and `tests/synth/test_synth_policy.py` checks that.
2. In `effective_dates.yaml`, close the previous entry's `effective_to` and add the new entry. Both bounds are inclusive. Exactly one rulebook must cover each opening date, or `load_rulebook` raises `NoRulebookInEffect`.
3. Put each clause's text verbatim into [deployments/quillfield/policy/](../../deployments/quillfield/policy/).
4. A new or changed reason code is a code change: `REASON_CATALOG` in [contracts/rules.py](../../src/bidesk/contracts/rules.py) and its text in [templates/explanations.yaml](../../src/bidesk/templates/explanations.yaml).
5. The labels are generator-written. If the change alters expected outcomes, update `synth/outcomes.py` to match and run `uv run python -m synth.generate`. Otherwise the C-oracle hard gate fails. `tests/synth/test_synth_policy.py` pins the two current fictional rulebooks and needs the same update.
6. Run `uv run bidesk eval`, then `uv run bidesk report`. `results.json` records a digest of the deployment's rule, register and policy files plus the solicitations and receipt log, and `evals/baseline.json` freezes that digest. `bidesk eval --gate` therefore fails with "rule, register, policy, solicitation and receipt files changed since the baseline was frozen" until someone reviews every moved number and runs `uv run bidesk eval --freeze-baseline` ([09-handoff.md](09-handoff.md#moving-the-baseline)). A label change from step 5 trips the frozen labels digest the same way. Then run `make check`.

A rulebook applies by bid-opening date. Solicitations that opened earlier keep their rulebook.

## Re-recording

Any change to a prompt, the schema, a tier alias, effort or the packet changes the recording key. Replay then raises `StaleRecording`, the eval marks the config `not_recorded`, and the gate fails. Recording spends money, needs the provider CLI installed and logged in on an operator workstation, and never runs in the container. Settle the provider-terms checklist in [06-security-and-data-handling.md](06-security-and-data-handling.md#provider-terms-checklist) first.

1. Record each config that makes its own calls: the `claude-cli` entries in `evals/configs.yaml` without a `recording_config_id`, plus the stability repeats C2-r1 and C2-r2. Configs that only replay another config's recordings (C4, A1, dev-iter-2) are refused with exit 2.

   ```sh
   uv run bidesk record --config C2 --split dev
   # or every split the config covers:
   make record CONFIG=C2
   ```

2. The subtype the CLI reports when it gives up on structured output has never been seen in a call: no recorded call, the 146 test-split calls included, produced one. The code expects `error_max_structured_output_retries`, a string that is present in the installed CLI 2.1.349 binary ([claude_cli.py](../../src/bidesk/core/providers/claude_cli.py)). If a live give-up names it differently, the call stops the run with exit 3 instead of being recorded; update the constant and its test before rerunning.
3. One recordings directory holds one resolved model and one CLI version. A call that resolves differently is not saved and stops the run with exit 4. To record a new model version, record into a fresh config id or clear the directory first.
4. Optionally run `uv run bidesk probe` to save one null-probe call on the recommended config's tier. The probe is saved only when its CLI version and resolved model match the recommended config's primary recordings directory; otherwise it exits 1 and the last good probe stays.
5. Run `uv run bidesk eval --gate`. The measured gate compares three frozen digests: the recordings the recommended config replays on the test split (escalations and twins included), the labels, and the rule inputs. Re-recording those test-split recordings fails the gate until you review the change and run `uv run bidesk eval --freeze-baseline`. Dev recordings, other configs and a new probe do not trip it, though they still change `results.json`. If `evals/baseline.json` is absent, the measured gate fails until a baseline is frozen.
6. Run `uv run bidesk report`, then `make check`, which runs lint, types, tests, `bidesk eval --check --gate`, `bidesk report --check` and the post-test analysis check (`python -m bidesk.evals.posttest --check`). Rebuild the image so it carries the new recordings.

### Exit codes

| Command | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| `bidesk record` ([evals/record.py](../../src/bidesk/evals/record.py)) | Every packet finished | Run budget reached; rerun resumes from saved recordings | Usage error: unknown config, replay-only or no-model config, split the config does not cover, concurrency below 1, or a bad command line | A call could not reach the model, was rate limited, had no readable CLI version, or succeeded without naming a model; nothing recorded for it; fix or wait, then rerun | Any other error, including mixed models or CLI versions |
| `bidesk probe` | Probe saved | Probe failed, or its CLI version or model does not match the recommended config's recordings; the last good probe stays | Recommended config makes no model calls, its recordings directory is empty, or a bad command line | Could not reach the model | Not used |
| `bidesk eval` | Results written or matched (`--check`), gates passed if asked | A gate failed, `--check` found `results.json` out of date, freezing failed, or a recordings directory mixes models or CLI versions | Bad command line | Not used | Not used |
| `bidesk report` | Files written, or no drift with `--check` | `results.json` missing, a generated file differs (`--check`), or the README results markers are missing | Bad command line | Not used | Not used |
| Other commands ([cli.py](../../src/bidesk/cli.py)) | Success | Usage error, invalid decision, stale worksheet, corrupt decision log, proposal error, stale recording or solicitation mismatch | Bad command line | Not used | Not used |

`bidesk record` prints its spend summary, a list-price estimate, whenever calls could start.
