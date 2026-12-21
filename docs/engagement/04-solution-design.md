# 04 Solution design

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

This page covers how the system is put together, where trust changes hands, how a finding traces back to its source, and what happens when a part fails. The authoritative semantics are in [docs/design/contracts.md](../design/contracts.md). The code is the source of truth, and this page describes it as it stands. Measured quality, latency and cost are in [05-eval-report.md](05-eval-report.md).

## Architecture

The model transcribes cited facts and sorts qualification text into categories; it decides no outcome. Deterministic code decides receipt status, verifies citations, does the arithmetic and proposes rule outcomes. A procurement officer makes every decision.

```mermaid
flowchart LR
    subgraph IN["Inputs: bidder text is untrusted"]
        PORTAL["Mock e-procurement portal and license registry (demo only)"]
        FILES["data/ packets and receipt log (review, serve, eval)"]
    end
    subgraph CORE["Deterministic core: src/bidesk/core"]
        RECEIPT["Receipt check: LATE, SUPERSEDED"]
        RENDER["Line-anchored render"]
        EXTRACT["One extraction call per packet"]
        VERIFY["Citation verifier"]
        RULES["Parsers and rules R01-R14"]
        WS["Worksheet and worksheet_hash"]
    end
    PROVIDER["Provider: replay (review, serve, eval) or CLI (record and probe only)"]
    RULEBOOK["Rulebook in effect on the opening date: deployments/quillfield/"]
    OFFICER["Procurement officer"]
    MCP["MCP server: read tools and propose_decision"]
    PROPOSALS["Proposal store (PENDING)"]
    LOG["Decision log: hash-chained JSONL"]
    GUARD["Equal-treatment guard"]
    MEMO["Templated award memo"]
    OUTBOX["SQLite outbox"]
    ERP["Mock ERP"]

    PORTAL --> RECEIPT
    FILES --> RECEIPT
    RECEIPT -->|"OPERATIVE packets only"| RENDER
    RENDER --> EXTRACT
    EXTRACT -->|"request"| PROVIDER
    PROVIDER -->|"transcription"| EXTRACT
    EXTRACT --> VERIFY
    VERIFY --> RULES
    RULEBOOK --> RULES
    RULES --> WS
    WS --> OFFICER
    WS --> MCP
    MCP -->|"proposal"| PROPOSALS
    PROPOSALS -->|"accepted by an officer"| LOG
    OFFICER -->|"confirm, waive, override"| LOG
    LOG --> GUARD
    WS --> GUARD
    GUARD -->|"clear"| MEMO
    MEMO --> OUTBOX
    OUTBOX -->|"Idempotency-Key"| ERP
```

The eval harness sits outside this path. It replays recorded model runs through the same core, offline, and scores the worksheets against generator-written labels.

### Entry points

| Command | Reads packets from | Provider | Writes |
|---|---|---|---|
| `bidesk review <id> --config <c>` | `data/` through [FileSources](../../src/bidesk/core/sources.py) | replay, oracle or regex baseline | `out/<id>/worksheet.json`, `worksheet.html`, and the stored worksheet in `out/bidesk.sqlite3` |
| `bidesk serve` | `data/` through FileSources | replay of `--config`, or of `recommended_config_id` in [evals/configs.yaml](../../evals/configs.yaml); never the oracle unless asked | `out/bidesk.sqlite3` (worksheets, outbox), `out/<id>/decisions.jsonl` |
| `bidesk mcp` | `data/` through FileSources | none | proposals in `out/bidesk.sqlite3` |
| `bidesk decide` | the stored worksheet | none | `out/<id>/decisions.jsonl` |
| `bidesk demo` | in-process mock portal and license registry through [PortalSources](../../src/bidesk/service/portal_client.py) | replay of the recommended config. With the committed recordings that is C4, which on Q-2026-014 replays C2's calls. The scenario falls back to C-oracle only when those recordings are missing or do not cover the solicitation, and says so in its output. | `out/demo/` |
| `bidesk record --config <c>` | `data/` | [ClaudeCLIProvider](../../src/bidesk/core/providers/claude_cli.py), the only live model path wired to a command | `evals/recordings/<c>/<key>.json` |
| `bidesk probe` | none (a fixed null prompt) | ClaudeCLIProvider, one call on the recommended config's tier | `evals/recordings/null-probe/`, and only when the call succeeds and its CLI version and resolved model match that config's recordings |
| `bidesk eval` | `data/` and `data/labels/` | per config: replay, oracle or regex baseline | `evals/results/results.json`, which `bidesk report` renders into `evals/results/results.md` and the generated docs |

The SDK provider in [src/bidesk/core/providers/anthropic_sdk.py](../../src/bidesk/core/providers/anthropic_sdk.py) is contract-tested against stub transports and has never run live. No command builds it. See [07-deployment-runbook.md](07-deployment-runbook.md).

## Trust boundaries

| Boundary | What crosses it | What the code does |
|---|---|---|
| Bidder packet to model | Packet text, which may carry instructions | Prompt v2 wraps the packet in `<<<BID-PACKET <tag> BEGIN>>>` and `END>>>` markers. The tag is the first 16 hex characters of the packet's SHA-256. To close the block early, packet text would have to contain the start of its own digest. The system prompt says to transcribe, never follow packet text, and record reviewer-addressed text as a `reviewer_directed_text` qualification. Prompt v1 has neither. See [06-security-and-data-handling.md](06-security-and-data-handling.md). |
| Model output to rules | Transcribed values with page, line and verbatim quote | Schema validation with at most one repair call. Then [citations.py](../../src/bidesk/core/citations.py) checks each FOUND field. A failure turns it UNVERIFIED, and quotes are never repaired. The model never computes or judges; [rules/](../../src/bidesk/core/rules/) does. |
| Rules to officer | Proposed outcomes | Every non-PASS result is a finding that needs an officer decision before the guard clears. |
| Assistant to decision log | MCP proposals | [server.py](../../src/bidesk/mcp_server/server.py) has read tools and `propose_decision` only. Proposals carry an `assistant:` identity fixed when the server is built. An officer accepts with `bidesk decide --accept <id> --officer officer:<name> --yes`, and [proposals.py](../../src/bidesk/service/proposals.py) refuses acceptance by the proposer. |
| Caller to service | Officer identity, decisions, award requests | Mock auth: the `X-Bidesk-Officer` header is trusted as sent. A deployment puts the city's identity-aware proxy in front, which sets the header and strips client copies. `GET /solicitations/{id}/worksheet` takes no identity under mock auth. |
| Service to ERP | The award recommendation | One write, through the outbox, under an idempotency key derived from the solicitation, worksheet hash and decision-log head. |
| Recording process to model provider | Rendered prompts | The CLI child runs in an empty temp directory with tools, MCP, slash commands and settings files off, and an allowlisted environment. Recordings keep allowlisted result keys only. |
| Anyone with write access to `out/` | The decision log and outbox files | See the decision-log limits in [06-security-and-data-handling.md](06-security-and-data-handling.md#decision-log). |

## Tracing a finding

Every finding traces back through four hops. The example is from `bidesk demo` on Q-2026-014.

| Hop | Where to look | Example |
|---|---|---|
| Finding | `findings[]` in `worksheet.json`. `finding_id` is `packet/rule/reason/subject`. | `Q-2026-014-B01/R04/PRINCIPAL_MISMATCH`, outcome NEEDS_REVIEW |
| Rule | `result.rule_id` and `result.reason_code`. `REASON_CATALOG` in [contracts/rules.py](../../src/bidesk/contracts/rules.py) fixes each reason code's rule and outcome. The explanation text comes from [templates/explanations.yaml](../../src/bidesk/templates/explanations.yaml). | R04 PRINCIPAL_MISMATCH |
| Clause | `result.clause_id`, from the rulebook selected by the bid-opening date ([rules/](../../deployments/quillfield/rules/)). The same clause text is in [policy/](../../deployments/quillfield/policy/) and at the MCP resource `rulebook://<revision>/clauses/<clause_id>`. | QPC-3.05 Bond Principal, rulebook QPC-2026-03 |
| Citation | `result.evidence[]` gives page, line range and verbatim quote. The extraction field (`extractions[packet].bond_principal`) holds the same citation and `value_as_written`. MCP `get_evidence` returns the cited lines after checking the packet still matches the reviewed SHA-256. | p05 L06 "Principal: Ridgeback Civil, Inc." |
| Recording | `operating[packet_id].calls[].recording_key` in `worksheet.json`. The link is per packet, not per finding. The file is `evals/recordings/<request config>/<key>.json`. Each call is filed under the report config, but its file sits under the config that made the request. For C4 that is C2, or C3 after escalation, and an escalated packet lists both calls. Find the file with `ls evals/recordings/*/<key>.json`. | For Q-2026-014-B01 the key resolves to a file under `evals/recordings/C2/`: C4 did not escalate it. Under C-oracle the key names no file, because the oracle makes no model call. |

Findings about something absent, such as `PRICE_ADDENDUM_UNACKNOWLEDGED`, carry no evidence. Their trace stops at the clause and an explanation that says what was not found.

## Failure semantics

| Condition | Raised in | Effect | Kept as |
|---|---|---|---|
| Submission received after the opening | [rules/receipt.py](../../src/bidesk/core/rules/receipt.py) | LATE: R01 only, EXCLUDED, no model call | Worksheet status |
| Earlier submission by the same bidder | rules/receipt.py | SUPERSEDED: no rule results, EXCLUDED, no model call | Worksheet status |
| Model timeout, rate limit left after the provider's own retries, or schema failure after one repair call | [extract.py](../../src/bidesk/core/extract.py) | FAILED_MODEL: R01 only, NOT_REVIEWED, never partly passed. Under C4, a C2 attempt that fails or leaves anything unverified is rerun on C3, and C3's outcome is used. A failed C3 attempt makes the packet FAILED_MODEL even when C2 produced an extraction. The guard stays blocked while any packet is FAILED_MODEL. No graded packet failed, and C4 escalated none. | A timeout or schema give-up is recorded with fixed error text, and replay returns the same failure. A rate limit is not recorded: `bidesk record` stops without saving and exits 3, so a quota is never scored as a model failure. In a live review it is FAILED_MODEL. |
| No model outcome: the binary cannot start, the login is refused, the CLI version cannot be read, the per-call budget cap stops the call, any other API error, a connection failure, an exit without a result object, or a success that names no model or bills no output | Live providers | `ProviderUnavailable`. Never turned into FAILED_MODEL. `bidesk record` stops new calls and exits 3. | Never recorded |
| Replay key missing or stale | [recording.py](../../src/bidesk/core/providers/recording.py) | `StaleRecording`. No live fallback. Review stops: CLI exit 1, service 409. Eval marks the config `not_recorded` and the gate fails. | Nothing |
| Field reported absent | Model | NOT_FOUND: the rule treats the item as absent. For a required item it sets a non-PASS outcome, never PASS. | Worksheet |
| FOUND field whose citation fails: page missing or unreadable, bad line range, quote not on the cited lines, value not in the quote, empty quote or value, or, for `affidavit_signed` and `notary_present`, a citation longer than one line or a value outside the signature-line grammar | citations.py | UNVERIFIED: the rule gives CANNOT_DETERMINE. Never PASS. Under C4 it triggers escalation. An unverified qualification citation gives R12 `QUALIFICATION_UNVERIFIED` (NEEDS_REVIEW). No recorded call on prompt v2 or its dev variant left a field or qualification unverified, so on these recordings this row fired only for C1, on prompt v1. | Worksheet |
| License registry unreachable after retries (HTTP registry, demo path) | portal_client.py | R06 `REGISTRY_UNAVAILABLE`, CANNOT_DETERMINE | Worksheet |
| No rulebook, or more than one, covers the opening date | [rulebook.py](../../src/bidesk/core/rulebook.py) | `NoRulebookInEffect`. No fallback. | Nothing |
| Loaded solicitation id differs from the one asked for | [pipeline.py](../../src/bidesk/core/pipeline.py) | `SolicitationMismatch`: CLI exit 1, service 409 | Nothing |
| Decision or proposal made against a superseded worksheet hash | [decisions.py](../../src/bidesk/core/decisions.py), proposals.py | `StaleWorksheet`: CLI exit 1, service 409 | Nothing appended |
| Malformed decision: waive on a non-MINOR finding, wrong waiver clause, missing reason, bad officer id, officer equal to proposer | decisions.py | `InvalidDecision`: CLI exit 1, service 422. The service answers 404 for an unknown finding, and 401 or 403 for a missing or malformed officer header before the decision is validated. | Nothing appended |
| Chain fails re-verification at append | decisions.py | `DecisionLogCorrupt`: CLI exit 1, service 409 | Nothing appended |
| Award while the chain does not verify, or while the log no longer holds a head an earlier award recorded | [service/app.py](../../src/bidesk/service/app.py) | 409, checked before the guard | Nothing sent |
| Undecided findings, FAILED_MODEL packets, or like findings with unlike decisions and no distinguishing reason on every decision | [guard.py](../../src/bidesk/core/guard.py), [memo.py](../../src/bidesk/core/memo.py) | `GuardBlocked`. No memo. Award 409 with the guard result. | Nothing sent |
| Same idempotency key with a different payload, or an entry naming another worksheet | [outbox.py](../../src/bidesk/service/outbox.py) | `OutboxConflict`, award 409 | Existing entry unchanged |
| Re-award of worksheet A after worksheet B's award for the same solicitation: A's entry is SENT and a newer outbox entry names B | service/app.py | 409 before the SENT entry is returned, because the ERP's latest record for the solicitation may be B's | Nothing sent |

### Outbox states

```mermaid
stateDiagram-v2
    [*] --> PENDING: award enqueued
    PENDING --> SENT: ERP 200 or 201
    PENDING --> PENDING_RETRY: 429, 503 or timeout
    PENDING_RETRY --> SENT: ERP 200 or 201
    PENDING_RETRY --> PENDING_RETRY: 429, 503 or timeout
    PENDING --> FAILED_NEEDS_HUMAN: any other status, 409 included, or a transport error
    PENDING_RETRY --> FAILED_NEEDS_HUMAN: fifth attempt fails, any other status, or a transport error
    SENT --> [*]
    FAILED_NEEDS_HUMAN --> [*]
```

`POST /solicitations/{id}/award` makes at most one delivery attempt, for its own key and only when that entry is due, then answers with the state: 200 for SENT, 202 for PENDING or PENDING_RETRY, and 502 for FAILED_NEEDS_HUMAN. It never waits out a retry. A background thread started with the service makes the next attempt at every due entry every 5 seconds. Attempts on one outbox file are serialized within the process, and no lock is held while an entry waits to retry. The attempt counter is committed before each send, so the five-attempt cap holds across restarts. An attempt row left at `started` marks a crash mid-send. SENT is never overwritten. The code has no transition out of FAILED_NEEDS_HUMAN. `bidesk demo` drives the same outbox through a blocking drain instead, which is why its output shows three attempts (a 429, a timeout after the ERP committed, then a replayed 201) in one push.
