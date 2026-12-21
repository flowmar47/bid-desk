# 02 Current state

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

How the Procurement & Contracts Division reviews a construction bid solicitation today, before any change. The process comes from the interviews and six shadowed reviews in [01-discovery-notes.md](01-discovery-notes.md). Every figure on this page is customer-reported, not measured by this repo.

## Process map

```mermaid
flowchart TD
    A[Bids submitted through the hosted portal] --> B[Public bid opening<br/>totals read aloud as written]
    B --> C[Contract Specialist first pass, one packet at a time<br/>2014 word-processor checklist]
    C --> C1[Find the bond, acknowledgement, SBE,<br/>license and affidavit pages]
    C1 --> C2[Copy unit prices, extensions and totals<br/>into the spreadsheet bid-tabulation template]
    C2 --> C3[Look up surety on the register by eye<br/>and license on the state board site]
    C3 --> C4[Mark each checklist item yes or no<br/>no page reference, no clause]
    C4 --> D[Spreadsheet tabulation<br/>arithmetic corrected by hand under ITB-12]
    D --> E[Apparent low bidder]
    E --> F[Senior Buyer second review<br/>of the apparent low bidder]
    C4 -. waiver questions .-> F
    F -. legal questions .-> G[Deputy City Attorney]
    F --> H[Memo written from the spreadsheet]
    H --> I[Procurement Manager determination<br/>in writing on the bid file]
    I --> J[ERP/IT Analyst types the award<br/>into the ERP contract module]
    I --> K[Protest window]
```

Three properties of this process matter for the design:
- Nothing ties a checklist answer to the page and line it came from, so a determination is hard to reproduce at a protest hearing.
- Each packet is judged on its own. No step compares how like irregularities were treated across bidders on the same solicitation.
- The read-aloud totals drive the first ranking. Corrections under ITB-12 happen later, by hand, and can change the order.

## Systems of record

| System today | Role | In this repo |
|---|---|---|
| Hosted e-procurement portal | Submissions, receipt log, addenda | In-process mock: [src/bidesk_mocks/portal.py](../../src/bidesk_mocks/portal.py) |
| ERP contract-management module | Award records | In-process mock: [src/bidesk_mocks/erp.py](../../src/bidesk_mocks/erp.py) |
| State contractor-license board lookup | License status and class | In-process mock: [src/bidesk_mocks/licenses.py](../../src/bidesk_mocks/licenses.py) over [deployments/quillfield/registers/licenses.json](../../deployments/quillfield/registers/licenses.json) |
| Accepted-surety register (CSV, dated snapshots) | Which sureties may write a bid bond | [deployments/quillfield/registers/](../../deployments/quillfield/registers/) |
| 2014 word-processor checklist | First-pass record | Replaced by the worksheet: [src/bidesk/templates/worksheet.html.j2](../../src/bidesk/templates/worksheet.html.j2) |
| Spreadsheet bid-tabulation template | Tabulation and arithmetic | Replaced by the as-read and corrected tabulations in the worksheet |

## Customer-reported baseline

Customer-reported, not measured by this repo.

| Measure | Value |
|---|---|
| Formal construction invitations for bid (IFBs) per year | about 120 |
| Bids per IFB | about 7 |
| Packets per year | about 840 |
| Share of annual volume in bid season (February to May) | about 60% |
| First-pass review per packet | about 2.2 staff-hours |
| Second review of the apparent low bidder | about 1.5 staff-hours |
| Opening to award recommendation | median 18 business days |
| Target for opening to award recommendation | 10 business days |
| Protests in the last 24 months | 4, of which 1 was sustained |
| Review staff | Senior Buyer and 3 Contract Specialists (2 hired in the last 18 months); no new headcount |

## Time-in-motion breakdown

The customer's own time study of first-pass review. Customer-reported, not measured by this repo.

| Activity | Share of first-pass time |
|---|---|
| Finding pages in the packet | 45% |
| Copying figures into the spreadsheet | 25% |
| Judging responsiveness | 20% |
| Writing the memo | 10% |

```mermaid
pie showData
    title First-pass review time (customer-reported)
    "Finding pages" : 45
    "Copying figures" : 25
    "Judging" : 20
    "Writing the memo" : 10
```

Locating and copying, which need no judgement, account for most of the time. Judging, the part the purchasing code reserves to the purchasing agent, is the smaller share.

## Where the re-scoped design attaches

Each row maps a current step to the component that replaces or supports it. The officer still makes every determination. [04-solution-design.md](04-solution-design.md) has the full design.

| Current step | Problem observed | Re-scoped design |
|---|---|---|
| Finding pages | The largest share of first-pass time (45% in the customer's time study); page order varies by bidder | One model call per packet transcribes each field with page, line range and verbatim quote; the citation verifier marks a field UNVERIFIED when its quote is not at the cited lines, and an unverified field never produces PASS ([src/bidesk/core/citations.py](../../src/bidesk/core/citations.py)) |
| Copying figures | Retyping; corrections in the spreadsheet | Values are transcribed as written; deterministic parsers convert them and R11 applies ITB-12 corrections ([src/bidesk/core/parsers.py](../../src/bidesk/core/parsers.py), [src/bidesk/core/rules/engine.py](../../src/bidesk/core/rules/engine.py)) |
| Surety by eye | Suffix differences judged on the spot | R03: exact normalized match against the snapshot in effect at opening; a near match is NEEDS_REVIEW with both names shown |
| License as of the review day | The opening date is the date that counts | R06 queries the registry as of the opening date; a registry outage gives CANNOT_DETERMINE |
| Skimmed cover letters | Conditions missed | Conditional language is transcribed as a cited qualification; R12 makes each one NEEDS_REVIEW |
| Judging packet by packet | Like irregularities treated differently | Findings that share a rule and reason code across two or more bids form a consistency group; the equal-treatment guard blocks the memo until each group is treated alike or every decision in it carries a distinguishing reason ([src/bidesk/core/guard.py](../../src/bidesk/core/guard.py)) |
| Memo from the spreadsheet | No trace from memo to evidence | A templated memo is drafted only when every finding is decided and the guard is clear, and it names the signing officer ([src/bidesk/core/memo.py](../../src/bidesk/core/memo.py)) |
| Award typed into the ERP | Retries can duplicate a record | A SQLite outbox pushes the award with an idempotency key ([src/bidesk/service/outbox.py](../../src/bidesk/service/outbox.py)) |
