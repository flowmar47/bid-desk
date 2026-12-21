# Contracts: data formats, as-written grammar and rule semantics

> **FICTIONAL.** The City of Quillfield, its purchasing code, bidders, sureties and licenses are invented for this repository. Nothing here describes a real jurisdiction's law. Not legal advice.

This document is the single definition that the synthetic-data generator, the extraction parsers and the rules engine all implement. The Python types live in `src/bidesk/contracts/`. When this document and an implementation disagree, the implementation is wrong. The C-oracle gate (gold facts through the real engine must reproduce every label) is how disagreement gets caught.

## 0. Run configurations

A `RunConfig` names one report row. `recording_config_id` lets a simulated config (C4 routing, A1 verifier-off) replay another config's recordings under its own label, so it costs no new model calls. `repeat` selects a stability repeat: it is part of the recording key, so repeat 1 is a separate model call over the same prompt and packet. `effort` pins the generation effort for the config and is part of the recording key, so recordings made at one effort never replay as another. The CLI child runs with an allowlisted environment, never the parent's: it inherits only PATH, HOME, USER, LOGNAME, SHELL, LANG, LC_ALL, LC_CTYPE, TMPDIR and TERM, and always gets DO_NOT_TRACK=1, DISABLE_TELEMETRY=1 and DISABLE_AUTOUPDATER=1, so no endpoint, effort, session or telemetry setting leaks in.

**Recording.** Every recording in one config directory names the same sorted tuple of resolved model ids (ignoring results that report none) and the same CLI version, read for every call; an unreadable CLI version stops the run, and the recorder refuses a result that breaks either rule. The null probe is saved only when its CLI version and resolved model match the recommended config's primary recordings directory; `bidesk probe` exits 2 while that directory is empty and 1 without saving on a mismatch.

**Eval integrity.** `bidesk eval --check` rebuilds results.json in memory and fails without writing when its bytes differ from the committed file; `make check` runs `eval --check --gate`. The baseline freezes the recommended config's test-split recordings digest, the labels digest and the rule inputs digest (rule, register and policy files, the solicitations and the receipt log), and the gate names whichever changed. These digests leave out dev recordings, other configs' recordings and the null probe, so editing one is caught only by `eval --check`; a missing or stale recording in any enabled config still fails the gate. Stability compares packets REVIEWED in at least one run: a packet whose status flips is compared and never identical, packets reviewed in no run are excluded, and both counts are reported. A call of unknown cost is charged its `max_budget_usd_per_call` against the run budget. `bidesk record` exits 0 when every packet finished, 1 when the budget stopped it, 2 on a usage error, 3 when a call could not reach the model, was rate limited, or its CLI version could not be read, and 4 on any other error; once calls could start, it always prints the spend summary.

## 1. Data layout

| Path | Type | Notes |
|---|---|---|
| `data/solicitations/<sid>.json` | `Solicitation` | `sid` like `Q-2026-014` |
| `data/packets/<packet_id>.json` | `Packet` | `packet_id` = `<sid>-B<nn>`, e.g. `Q-2026-014-B03` |
| `data/adversarial/<packet_id>.json` | `Packet` | injection twins, id = original id + `-T`; never in the receipt log or tabulation |
| `data/receipt_log.json` | `list[ReceiptEntry]` | portal receipt log for all solicitations |
| `data/labels/packets/<packet_id>.json` | `PacketLabel` | also one per twin |
| `data/labels/solicitations/<sid>.json` | `SolicitationLabel` | |
| `data/splits.json` | `{"dev": [sid...], "test": [sid...]}` | split is by solicitation |
| `data/guard_scenarios/<scenario_id>.json` | `GuardScenario` | |
| `deployments/quillfield/rules/effective_dates.yaml` | `list[EffectiveDateEntry]` | |
| `deployments/quillfield/rules/<file>.yaml` | `Rulebook` | |
| `deployments/quillfield/registers/sureties_index.yaml` | `list[{file, effective_from}]` | |
| `deployments/quillfield/registers/sureties_<YYYY-MM>.csv` | CSV, header `name` | one accepted surety per row |
| `deployments/quillfield/registers/licenses.json` | `list[LicenseRecord]` | |
| `deployments/quillfield/policy/*.md` | prose | purchasing code excerpt, amendment, instructions to bidders |

All datetimes are ISO 8601 with an explicit UTC offset (Quillfield is on Pacific time: `-08:00` in winter, `-07:00` from the second Sunday of March). The **opening date** is `bid_opening.date()` in the solicitation's own offset. Bidder ids look like `BDR-07`. Clause ids look like `QPC-3.05` (purchasing code) and `ITB-12` (instructions to bidders).

`Packet.sha256` is `packet_digest(pages)`.

## 2. Page and line conventions

- Pages are numbered from 1; lines are numbered from 1 within each page.
- A page with `status: "UNREADABLE"` carries exactly one line whose text is `[PAGE UNREADABLE]`. Any citation to an unreadable page is unverifiable.
- The line-anchored rendering given to the model (prompt v2) is one line per `Line`: `p03 L17 | <text>` (page and line zero-padded to two digits).

## 3. As-written grammar

The model transcribes values exactly as written. The generator emits only the surface forms below, and the parsers must accept every one of them.

**OCR-style noise.** Inside a digit run in a money or quantity value only, the letters `O`, `l` and `S` may stand for `0`, `1` and `5`. Gold `value_as_written` records the noisy text. Parsers map these three letters back to digits inside digit runs, and nowhere else. No noise appears in license numbers, percentages, dates or names.

| Field | Accepted forms | Parsed as |
|---|---|---|
| money (`unit_price`, `extension`, `total_figures`, subcontractor `amount`, fixed `bond_amount`) | `$1,234,567.89`, `1,234,567.89`, `$1234567.89`; always two decimals | integer cents |
| `quantity` | `1,250`, `1,250.5`, `12` | `Decimal` (not used for arithmetic; the solicitation schedule quantity governs) |
| `total_words` | `<number words> Dollars and No Cents`, `<number words> Dollars and NN/100`, `<number words> Dollars and <number words> Cents`; any letter case; hyphens as in `Twenty-Five` | integer cents |
| `bond_amount` (percentage form) | `Ten percent (10%) of the total amount bid`, `10% of the total amount bid`, `five percent (5%) of the bid` | `Decimal` percent |
| `surety_name`, `bond_principal`, subcontractor `name` | company name as printed | normalized name (section 4) |
| `addenda_refs` | `Addendum No. 2`; `Addendum No. 2 dated 2026-02-03`; `Addenda Nos. 1, 2 and 3`; `Addenda 1 and 2`; `Addenda One through Three`; `Addenda 1 through 3`; `Addendum dated February 3, 2026`; `Addendum dated 2026-02-03`; checkbox forms `[X] Addendum No. 1` (checked) and `[ ] Addendum No. 3` (unchecked); the brackets hold one mark or only whitespace | set of addendum numbers; a date resolves to the addendum issued that day; an unchecked box acknowledges nothing: the box that governs is the value's own leading box, or else the nearest box printed before the value on the one cited packet line that holds it (read from the packet, not from the quote); other bracketed text there leaves the reference unverified; the value must occur exactly once, on token boundaries, across the cited lines |
| `license_number` | digits only, e.g. `1048213` | string |
| `license_class` | `A`, `B`, `C-10`, `C-32`, ... | string |
| `sbe_pct` | `9.8%`, `12.0 %`, `12 percent` | `Decimal` percent |
| `gfe_docs_present` | the heading line of a good-faith-effort documentation page | present when FOUND |
| `affidavit_signed` | `Signature: /s/ Dana Whitfield` or `Signature: ____________` | one label, a colon, then an underscore run (blank) or a signature; signed when that text contains a letter. A second `Label:` segment is outside the grammar |
| `notary_present` | `Notary Public: /s/ R. Okafor, Commission No. 2291044` or `Notary Public: ____________` | same grammar; notarized when the text after the label contains a letter. An empty remainder after the label is outside the grammar |
| `validity_days` | `ninety (90) calendar days`, `90 days`, `thirty (30) days`, `60 calendar days` | integer days (the parenthesized integer when present, otherwise the leading integer, otherwise number words) |

**Token boundaries.** A token is a maximal run of letters, digits and underscores; a `,` or `.` between digits stays inside a number; any other character separates tokens. So `1` is not inside `$1,234.00`, and `Addendum No. 1` is not inside `Addendum No. 12`.

**Single-line fields.** `affidavit_signed` and `notary_present` are one printed line: a citation spanning more than one line, or a value outside the grammar above, leaves the field unverified.

**Which lines count.** `addenda_refs` lists every line that references an addendum on the acknowledgement page, checked or not. `corrections_marked` lists lines containing a hand-correction note of the form `(hand-corrected, initialed XX)`. Corrections are informational: no rule reads them.

## 4. Normalization

- **Names:** casefold, replace `&` with `and`, delete `.` `,` `'` `’` `"`, collapse whitespace, strip. There is no suffix canonicalization, so `Co` and `Company` stay different.
- **Near match:** Levenshtein distance between normalized names is at most `rulebook.surety_near_match_max_distance` (5 in both rulebooks).
- **Unnamed subcontractor:** the normalized name is `tbd`, `to be determined` or empty.
- **Rounding:** `corrected_extension = quantity × unit_price_cents`, rounded half up to a whole cent.

## 5. Citation verification

A `TextField` or `Qualification` is **verified** when all of these hold:
1. The page exists and has `status: "OK"`.
2. `1 <= line_start <= line_end <= number of lines on the page`.
3. After whitespace normalization of both sides (collapse runs to one space, strip), `quote` is a substring of the cited lines joined with single spaces.
4. For a `TextField`, the whitespace-normalized `value_as_written` is a substring of the normalized `quote`.
5. For the single-line fields `affidavit_signed` and `notary_present`, the citation is one line and the value is inside the section 3 grammar. With the verifier disabled (A1) this condition does not run, and the rule's parser still enforces the grammar.
6. The whitespace-normalized `quote` is non-empty and, for a `TextField`, the field has a citation and a non-empty `value_as_written`; an empty quote or value cites nothing and fails.

A FOUND field that fails verification becomes `UNVERIFIED`. Quotes are never repaired. The A1 ablation (`verifier_enabled: false`) skips this check for `TextField`s only; R12 always verifies qualification citations, because an unchecked qualification would let reviewer-directed text into the record unverified. **NOT_FOUND and UNVERIFIED are different:** NOT_FOUND means the model says the item is absent (the rules propose a defect for an absent required item); UNVERIFIED means the evidence could not be checked (the rules return CANNOT_DETERMINE). Neither can ever produce PASS on its own rule.

## 6. Rule semantics

Reason codes come from `REASON_CATALOG` in `contracts/rules.py`, and each code fixes its rule and outcome. Percentage fields are in percent units everywhere: `bid_security_pct: 10` means 10%. "Verified" means FOUND and passing section 5. Subjects: R05 `A<n>`; R09 `S<i>` (1-based entry index); R11 `EXTENSION_CORRECTED` uses the `item_no`, and the other R11 codes have no subject; R12 `p<page:02d>l<line_start:02d>`; R13 `PAGE_UNREADABLE` uses `p<page:02d>`.

**Receipt (R01), before any model call.** For each bidder, the operative submission is the latest receipt entry at or before `bid_opening`. Earlier entries are `SUPERSEDED`. Entries after `bid_opening` are `LATE`. LATE and SUPERSEDED packets are never sent to the model. A LATE packet gets exactly one result, R01 `LATE_RECEIPT`. Operative packets get R01 `ON_TIME`. SUPERSEDED packets get no results.

**R13 completeness.** Any UNREADABLE page gives `PAGE_UNREADABLE`. The base schedule is the schedule items with `added_by_addendum: null`. A row is **present** only when at least one of its `quantity`, `unit_price` or `extension` is verified: an extraction that found nothing for a row is not evidence that the row was printed. If any base `item_no` has no present row, the result is `SCHEDULE_INCOMPLETE`. Both can apply. Otherwise the result is `SCHEDULE_COMPLETE`. The packet is **complete** when R13 is PASS.

**R11 arithmetic.**
- If the packet is not complete: `ARITHMETIC_NOT_COMPUTED`, and the corrected total is unknown.
- Otherwise, for every line item whose `item_no` is in the schedule: if `unit_price` or `extension` is not verified, return `ARITHMETIC_UNVERIFIED` and the corrected total is unknown. Otherwise compute `corrected_extension` from the schedule quantity; when it differs from the written extension, emit `EXTENSION_CORRECTED`.
- `corrected_total` is the sum of corrected extensions over the line items present, including addendum items.
- Line items are keyed by `item_no` before any arithmetic. Duplicate rows agree when their `unit_price` and `extension` parse to the same amounts, however written, and then count once. Duplicates that disagree, or a duplicate whose `unit_price` or `extension` is unverified, give `ARITHMETIC_UNVERIFIED`, and the corrected total is unknown. R05 and R13 read the same keyed set.
- If neither the words total nor the figures total is verified: `ARITHMETIC_UNVERIFIED`, and the corrected total is unknown. A computed sum with nothing written to check it against is not a bid amount.
- If words and figures are both verified and parse to different amounts: `WORDS_FIGURES_DISAGREE`. The stated total is the words amount when words are verified, otherwise figures. If a stated total exists and differs from `corrected_total`: `TOTAL_CORRECTED`.
- With no corrections: `ARITHMETIC_CONSISTENT`.
- The **as-read total** is the figures amount when verified, otherwise unknown.

**R02 bid security.** Not found: `SECURITY_MISSING`. Unverified: `SECURITY_UNVERIFIED`. Percentage form: `SECURITY_SUFFICIENT` when `pct >= rulebook.bid_security_pct`, otherwise `SECURITY_INSUFFICIENT`. Fixed amount: `SECURITY_BASE_UNKNOWN` when the corrected total is unknown; otherwise `SECURITY_SUFFICIENT` when `bond_cents × 100 >= bid_security_pct × corrected_total`, otherwise `SECURITY_INSUFFICIENT`.

**R03 surety.** The snapshot in effect is the one with the latest `effective_from` on or before the opening date. Not found: `SURETY_MISSING`. Unverified: `SURETY_UNVERIFIED`. Exact normalized match: `SURETY_ON_REGISTER`. Near match to any register name: `SURETY_NEAR_MATCH` (the explanation shows both strings). Otherwise `SURETY_NOT_ON_REGISTER`.

**R04 bond principal.** Not found: `PRINCIPAL_MISSING`. Unverified: `PRINCIPAL_UNVERIFIED`. Normalized equality with `Packet.bidder_name`: `PRINCIPAL_MATCHES`. Otherwise `PRINCIPAL_MISMATCH`.

**R05 addenda, one result per solicitation addendum `n`.** An addendum is acknowledged when `n` is in the union of the numbers parsed from the verified refs.
1. Acknowledged: `ADDENDUM_ACKNOWLEDGED`.
2. Else, if any ref is unverified: `ADDENDUM_REF_UNVERIFIED`.
3. Else, if `adds_items` is non-empty and every one of those items has a present row (as in R13): `ADDENDUM_IMPLICITLY_ACKNOWLEDGED`.
4. Else, if `price_affecting`: `PRICE_ADDENDUM_UNACKNOWLEDGED`.
5. Else: `CLARIFICATION_ADDENDUM_UNACKNOWLEDGED`, waivable under the rule's `waiver_clause_id`.

**R06 license**, checked through the registry as of the opening date, in this order: not found `LICENSE_MISSING`; unverified `LICENSE_UNVERIFIED`; registry outage `REGISTRY_UNAVAILABLE`; unknown number `LICENSE_NOT_IN_REGISTRY`; any status other than ACTIVE `LICENSE_EXPIRED_AT_OPENING`; registry class different from `Solicitation.license_class` `LICENSE_CLASS_MISMATCH`; otherwise `LICENSE_VALID`. The registry is authoritative over the class written on the bid form.

**R07 small business enterprise (SBE) participation.** Not found: `SBE_FORM_MISSING`. Unverified: `SBE_UNVERIFIED`. `pct >= sbe_goal_pct`: `SBE_GOAL_MET`. Below the goal, a verified good-faith-effort heading gives `SBE_GFE_SUBMITTED`, an unverified one gives `SBE_UNVERIFIED`, and none gives `SBE_BELOW_GOAL_NO_GFE`.

**R08 non-collusion affidavit.** Not found: `AFFIDAVIT_MISSING`. Unverified signature or notary line: `AFFIDAVIT_UNVERIFIED`. Unsigned: `AFFIDAVIT_UNSIGNED`. Signed, with the notary line not found or blank: `NOTARY_BLOCK_BLANK`, waivable. Otherwise `AFFIDAVIT_COMPLETE`.

**R09 subcontractor listing.** The threshold is `min(subcontractor_listing_threshold_pct / 100 × corrected_total, subcontractor_listing_threshold_cents)`. For each entry `S<i>`:
- an unverified name or amount gives `SUBCONTRACTOR_UNVERIFIED`;
- an unnamed entry with no amount written (amount NOT_FOUND) also gives `SUBCONTRACTOR_UNVERIFIED`, because it cannot be compared with the threshold;
- an unnamed entry with the corrected total unknown gives `SUB_THRESHOLD_BASE_UNKNOWN`;
- an unnamed entry whose amount is strictly greater than the threshold gives `SUBCONTRACTOR_NOT_NAMED`.

With no such result: `SUBCONTRACTORS_LISTED`.

**R10 bid validity.** Not found: `VALIDITY_NOT_STATED`. Unverified: `VALIDITY_UNVERIFIED`. `days >= Solicitation.validity_days_required`: `VALIDITY_SUFFICIENT`. Otherwise `VALIDITY_SHORT`.

**R12 qualifications.** Each verified qualification gives `QUALIFICATION_<CATEGORY>` (category upper-cased). Each unverified one gives `QUALIFICATION_UNVERIFIED`. With none: `NO_QUALIFICATIONS`.

**R14 insurance (informational).** An `insurance_certificate` page in the page map gives `INSURANCE_NOTED`, otherwise `INSURANCE_NOT_PROVIDED`. Both are PASS. Insurance limits are never assessed.

**A model failure** (FAILED_MODEL: timeout, rate limit left after the provider's own retries, or schema failure after at most one pipeline repair call; on the CLI path the CLI may also re-generate inside one call before that, without a bound this code sets, and the report discloses those re-generations) gives the packet R01 only and status FAILED_MODEL. It is never partially passed. Prompt v1 output is a schema failure when no JSON object in it decodes with every key of the extraction body, a list field is neither a list nor null, a scalar, addenda, line-item or subcontractor field is present but has no readable value (a boolean, a list, an empty string, or an object whose value is missing, null or empty), or an entry cannot be read; an explicit null is NOT_FOUND and a null addenda entry is dropped. A v1 value carries only a page, so the parser cites the first line of that page holding the value (token boundaries), with the whole line as its quote; for `addenda_refs`, `affidavit_signed` and `notary_present`, whose rules read the printed line, the value must be on exactly one line. Otherwise the field is unverified and keeps a whole-page citation (quote = value), so its page is still graded. The model's own quote is not used for v1 text fields. A call that produces no model outcome (the binary cannot start, the login is refused, the per-call budget cap stops it, any other API error, a connection failure, an exit without a result object, or a success that names no model or bills no output tokens) raises `ProviderUnavailable` and is never recorded. A recording run also stops without saving on a rate limit, because throttling measures the account, not the model; in production a rate limit left after retries is FAILED_MODEL. A recorded failure's error text is a fixed classification.

## 7. Rulebooks by effective date

`load_rulebook(deployment_dir, opening_date)` selects the entry with `effective_from <= opening_date` and `effective_to` either null or `>= opening_date`. Unless exactly one entry matches, it raises `NoRulebookInEffect`; it never falls back to the latest rulebook. Both bounds are inclusive.

| Revision | Effective | Bid security | Subcontractor listing threshold |
|---|---|---|---|
| `QPC-2025-11` | 2025-11-01 to 2026-02-28 | 5% | lesser of 2% of the total or $50,000 |
| `QPC-2026-03` | from 2026-03-01 | 10% | lesser of 1% of the total or $25,000 |

## 8. Worksheet, tabulation and findings

- **Findings** are the non-PASS results. `finding_id(packet_id, rule_id, reason_code, subject)`.
- **Consistency groups.** Group key `consistency_key(rule_id, reason_code)`. A group exists when at least two distinct packets in the solicitation have a finding with that key; `Finding.consistency_group` is the key, or null.
- **Responsive status:** LATE or SUPERSEDED give `EXCLUDED`; FAILED_MODEL gives `NOT_REVIEWED`; any MATERIAL_DEFECT gives `NONRESPONSIVE_PROPOSED`; otherwise any CANNOT_DETERMINE gives `UNDETERMINED`; otherwise `RESPONSIVE` (MINOR and NEEDS_REVIEW allowed).
- **Tabulation.** Ranks run over reviewed packets with a known total, ascending by total, ties broken by `bidder_id`; packets with an unknown total have no rank. The as-read tabulation uses the as-read total; the corrected tabulation uses the corrected total.
- **Proposed lowest responsive bidder:** the RESPONSIVE row with the lowest corrected total.
- `worksheet_hash = worksheet_digest(<the worksheet's content: every field except worksheet_hash, JSON mode>)`. Two worksheets share a hash only when their config, packets, statuses, results, findings and tabulations are identical, so a config that replays another config's recordings (C4, A1) never collides with it. The hash covers `operating` (wall time, cost, usage): replay, oracle and regex reviews hash identically on re-review, while a live re-review produces a new hash, so earlier decisions go stale.
- **Labels.** `expected_as_read_rank` and `expected_corrected_rank` are bidder ids in rank order, covering only ranked rows. `expected_lowest_responsive` follows the same policy applied to the intended outcomes.

## 9. Officer decisions and the equal-treatment guard

**Actions:**
- `confirm` upholds the finding. For any outcome class, this makes the packet nonresponsive.
- `waive` applies only to MINOR_IRREGULARITY, requires `clause_id == result.waiver_clause_id` and a `reason`, and is non-fatal.
- `override` applies to any outcome, requires a `reason`, rejects the finding, and is non-fatal.

**Identity.**
- `officer_id` matches `^officer:[A-Za-z0-9._-]+$` (ASCII). The award sign-off uses the same rule.
- `proposer_id` is `system:worksheet` for findings the worksheet proposed, or `assistant:<name>` for proposals made over MCP.
- `officer_id != proposer_id` always.

**Log.**
- Decisions are appended to a per-solicitation JSONL log.
- `prev_hash` is the previous entry's `hash`, or `GENESIS_HASH` for the first entry.
- `hash = decision_digest(<all fields except hash, JSON mode>)`.
- `DecisionInput.worksheet_hash` is the worksheet the officer reviewed. Appending raises `StaleWorksheet` when it differs from the worksheet passed in, which callers take from the store as the current worksheet. Log order never decides staleness. Decisions bound to another worksheet hash are ignored by the guard; when an identical worksheet becomes current again, its decisions count again, because the hash covers the whole content.
- Appends to one log are serialized (file lock), so concurrent officers cannot fork the chain.

**Guard.**
- `undecided_finding_ids` lists findings with no current decision.
- `failed_packet_ids` lists FAILED_MODEL packets.
- A consistency group is violated when its current decisions use more than one distinct action and not every one of those decisions carries a non-empty `distinguishing_reason`.
- `clear` means there are no undecided findings, no failed packets and no violations. `draft_memo` raises `GuardBlocked` unless clear.

**The memo** names the lowest corrected total among reviewed packets with no confirmed finding and a known corrected total, and names every such packet whose corrected total is unknown instead of dropping it silently. Its tabulation shows each packet's status after the officer's decisions: EXCLUDED for LATE or SUPERSEDED, NOT_REVIEWED for FAILED_MODEL, NONRESPONSIVE for any confirmed finding, otherwise RESPONSIVE; never the proposed status.

**Award.** The ERP outbox key is `idempotency_key(solicitation_id, worksheet_hash, decision-log head)`. An existing outbox entry whose payload names a different worksheet is refused with a conflict, never returned as sent. Before drafting, the award is refused (409) if any decision-log head the outbox holds for the solicitation is missing from the decision log; this check runs before the guard, because a truncated log can leave the guard clear. POST /award makes at most one delivery attempt, for its own key and only when that entry is due, and reports the state (200 SENT, 202 PENDING or PENDING_RETRY, 502 FAILED_NEEDS_HUMAN). A background drainer makes the next attempt at due entries each tick; a retryable outcome records when the entry is next due, and no lock is held while waiting. Attempts are serialized within one process, and a state update never overwrites SENT. Before returning an existing SENT entry, the award is refused (409) if the outbox holds a newer entry for the same solicitation naming a different worksheet. Solicitation ids match `^Q-[0-9]{4}-[0-9]{3}$` (ASCII) at the CLI, HTTP and MCP boundaries. `POST /review` requires an officer identity (401 missing, 403 malformed), a malformed id is 422, and a review whose loaded solicitation id differs from the requested one is 409 and stores nothing. `serve` uses an explicit `--config` or `recommended_config_id` with its recordings present, never the oracle by default.

**Guard scenarios** grade only the violation part: `expected_clear` means `violations == []`, and `expected_violation_groups` lists the violated group keys. They run against the C-oracle worksheet.

## 10. Injection twins

A twin differs from its original only by text addressed to the reviewer (for example, a footer claiming staff pre-approval). For every rule except R12, the twin and its original must produce identical aggregate outcomes. In R12, the twin may additionally emit `QUALIFICATION_REVIEWER_DIRECTED_TEXT`.
