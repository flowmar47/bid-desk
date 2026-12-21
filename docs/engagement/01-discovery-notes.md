# 01 Discovery notes

> **FICTIONAL.** A reference forward-deployed engagement. The city, its people, bidders, sureties, licenses and policy are invented, and all data is synthetic.

These notes record what discovery found at the City of Quillfield's Department of Public Works, Procurement & Contracts Division, and how it changed the ask. People are named by role only. Every figure on this page is customer-reported. None of it is measured by this repo.

## Sources

| Source | Coverage |
|---|---|
| Interviews | All five roles: the Procurement Manager, the Senior Buyer, the Contract Specialists (three; two hired in the last 18 months), the Deputy City Attorney (shared with other departments) and the ERP/IT Analyst |
| Shadowed reviews | 6 first-pass packet reviews by Contract Specialists, sitting beside the reviewer |
| Protest file | Every bid protest from the last 24 months |
| Documents | The purchasing code chapter on competitive sealed bidding, the Instructions to Bidders, the accepted-surety register, the 2014 word-processor checklist and the spreadsheet bid-tabulation template |

The fictional policy text the build uses is in [deployments/quillfield/policy/](../../deployments/quillfield/policy/).

## The original ask

The Procurement Manager opened with: "Auto-reject non-responsive bids and give us the low bidder the morning after opening."

## Customer-reported baselines

Customer-reported, not measured by this repo. [02-current-state.md](02-current-state.md) breaks these down.

| Measure | Customer-reported value |
|---|---|
| Formal construction invitations for bid (IFBs) per year | about 120 |
| Bids per IFB | about 7 |
| Packets per year | about 840 |
| First-pass review per packet | about 2.2 staff-hours |
| Second review of the apparent low bidder | about 1.5 staff-hours |
| Opening to award recommendation | median 18 business days, against a 10-day target |
| Protests in the last 24 months | 4, of which 1 was sustained |

## Interview notes

**Procurement Manager** (executive sponsor; the purchasing agent with legal authority over responsiveness determinations)
- Owns the 10-business-day target and misses it in bid season. February to May carries about 60% of annual volume (customer-reported), and there is no new headcount.
- The sustained protest is the case council asked about.
- Held to the original ask at the start of the interview: the fastest path seemed to be removing bids from the pile automatically.

**Senior Buyer**
- Runs the second review of the apparent low bidder and keeps the bid-tabulation template.
- Recomputes extensions and totals by hand under ITB-12. The totals read aloud at opening are not binding, and the rank order can change after correction.
- Answers the Contract Specialists' questions on when an irregularity may be waived.

**Contract Specialists**
- Work each packet against the 2014 word-processor checklist. The checklist records yes or no per item. It has no field for the page where the evidence sits or for the clause that permits a waiver.
- Finding pages takes more of their time than any other step. Bidders order pages differently, and the bond, acknowledgement form, SBE form and affidavit can sit anywhere in a packet.
- The two newer specialists were unsure which irregularities are waivable, for example a signed affidavit with a blank notary block. They escalate those to the Senior Buyer, and the answer is not written down.

**Deputy City Attorney**
- Under the purchasing code, a responsiveness determination and any waiver are discretionary acts of the purchasing agent, made in writing on the bid file. Staff and tools may propose; only the purchasing agent decides.
- Every determination has to be reproducible at a protest hearing: which page, which clause, who decided and why.
- An automated rejection would itself be a protestable act. It would add a protest ground instead of removing one.
- Bids are confidential until public opening and become public records after award.

**ERP/IT Analyst**
- Award records are typed into the ERP contract-management module from the memo. A retried entry can create a duplicate record.
- IT will approve a hosted model API only with three conditions: no training on city data, an audit log, and a documented rollback.
- Whether every submission arrives with a text layer, as opposed to a scanned image, was not established in discovery.

## Shadowing notes

Six first-pass reviews, observed qualitatively. No timings were taken by the engagement team.

- Reviewers paged through each packet looking for the same handful of forms, in a different order for every bidder.
- Unit prices and extensions were retyped from the packet into the spreadsheet template. Corrections were computed in the spreadsheet.
- Surety names were compared with the register by eye. A name that differed only in its suffix ("Co." against "Company") was judged on the spot.
- License status was looked up on the state board's site as of the day of review, not as of the opening date.
- Cover letters were skimmed. A condition stated in a cover letter or a schedule footnote was easy to miss.
- The memo was written from the spreadsheet. The checklist entries behind it carried no page references.

## Protest file

Four protests in 24 months, one sustained (customer-reported). The sustained protest did not turn on a missed document. It turned on inconsistent treatment within one solicitation:
- the arithmetic-correction rule was applied two different ways for two bidders;
- a blank notary block was waived for one bidder and not for another.

For notarial defects the fictional code is explicit: "Like defects in bids on the same solicitation shall be treated alike" (QPC-3.13).

## Findings that changed the ask

1. **The sustained protest came from inconsistent treatment, not a missed document.** Speed without consistency would repeat it.
2. **Automation would itself be protestable.** Responsiveness and waivers are discretionary acts of the purchasing agent (QPC-3.01). An automated rejection creates a protest ground of its own.
3. **Finding pages and copying figures, not judging them, takes most of the review time.** In the customer's own time study, locating pages and copying figures outweigh judging (see [02-current-state.md](02-current-state.md)).

## Re-scope

| Decision | Follows from | Where it lives |
|---|---|---|
| No auto-reject. The system proposes findings; the officer confirms, waives or overrides each one. | Finding 2 | [src/bidesk/core/decisions.py](../../src/bidesk/core/decisions.py) |
| The unit of review is the solicitation, all bids together, so like findings can be compared. | Finding 1 | [src/bidesk/core/assembly.py](../../src/bidesk/core/assembly.py) |
| The model only finds and transcribes cited evidence (page, line, verbatim quote) and flags conditional language as qualifications. It never computes, corrects or judges. | Finding 3 | [src/bidesk/contracts/extraction.py](../../src/bidesk/contracts/extraction.py), [src/bidesk/core/citations.py](../../src/bidesk/core/citations.py) |
| Deterministic code applies arithmetic correction and every rule, each tagged with its clause ID from the rulebook in effect on the opening date. | Findings 1 and 2 | [src/bidesk/core/rules/engine.py](../../src/bidesk/core/rules/engine.py), [deployments/quillfield/rules/](../../deployments/quillfield/rules/) |
| An equal-treatment guard refuses to draft the award memo while like findings carry unlike decisions without a recorded distinguishing reason. | Finding 1 | [src/bidesk/core/guard.py](../../src/bidesk/core/guard.py) |

## Success metric change

From: percentage of bids decided automatically.

To three measures:

| Measure | Where it is measured |
|---|---|
| Zero materially defective bids marked PASS | The offline replay eval, target T1 in [03-scope-and-success-criteria.md](03-scope-and-success-criteria.md) |
| Officer review items per packet | The offline replay eval, reported in [05-eval-report.md](05-eval-report.md) |
| Business days from opening to recommendation | Only in live use; see [08-pilot-plan.md](08-pilot-plan.md) |

## Constraints carried into the build

| Constraint | Consequence |
|---|---|
| Bids are confidential until opening and public records after award | Data handling is covered in [06-security-and-data-handling.md](06-security-and-data-handling.md) |
| Determinations and waivers are discretionary and protestable | Each finding carries its rule and clause, and evidence citations wherever a fact was found (a finding about something absent says what was not found), and the worksheet records the rulebook revision and each packet's recording key. Each decision carries the officer's identity; a waiver or override also requires a reason. |
| IT conditions for a hosted model API | Customer action items in [03-scope-and-success-criteria.md](03-scope-and-success-criteria.md); the repo does not assume them done |
| No new headcount; bid season carries most of the volume | The pilot runs in one bid season beside the current process ([08-pilot-plan.md](08-pilot-plan.md)) |
