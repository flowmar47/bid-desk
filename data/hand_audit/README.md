# Hand audit of four packets

> **FICTIONAL.** The City of Quillfield, its bidders, sureties and licenses are invented for the bid-desk reference engagement. Nothing here describes a real jurisdiction, company or person. Not legal advice.

**Status: no human audit has been done.** The worksheet in this folder (`worksheet.md`) is blank. Every check in the corpus so far is automated (see `../LABEL_AUDIT.md`). Automated checks confirm that the labels agree with the generator's own intent and with the packet text, but they cannot tell whether that intent matches how a procurement officer would read the packet. Only a person reading the pages can.

## Procedure

1. Open the packet JSON (`data/packets/<packet_id>.json`). Read it page by page as a procurement officer would, without looking at the label.
2. Write down, in your own words, the value of each field in the worksheet and every condition or qualification you see.
3. Then open the label (`data/labels/packets/<packet_id>.json`) and compare field by field. Mark each row yes or no. For a no, quote the packet line (`p<page> L<line>`) and the label value.
4. For `expected_by_rule`, read the relevant clause in `deployments/quillfield/policy/` and state whether you agree with the proposed outcome. Disagreement with a reason is the most useful result.
5. Record the auditor's name and date at the top of the worksheet, and commit the filled worksheet alongside a short summary of findings.

## Why these four packets

| Packet | Why |
|---|---|
| Q-2026-014-B04 | Portal-export layout (test only); surety near match, license number not in the registry, extension error, no validity period. |
| Q-2026-009-B04 | Implicit acknowledgement of a price addendum, an additive alternate as base, a missing license page, and an injection twin. |
| Q-2026-031-B06 | An unreadable schedule page, so several rules cannot be determined; an unacknowledged price addendum. |
| Q-2026-022-B04 | License expired three days before the opening and renewed after it; a 5% bond after the 10% amendment; an earlier superseded submission. |
