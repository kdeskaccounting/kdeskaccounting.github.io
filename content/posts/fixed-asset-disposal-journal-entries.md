---
title: "Fixed Asset Disposal Journal Entries: 7 Worked Examples (Sale, Scrap, Trade-in, Write-off, Theft)"
date: 2026-05-13
product: fixed-assets
lastmod: 2026-12-03
description: "The journal entry for disposing of a fixed asset, whether or not it is fully depreciated: sold at a gain or a loss, scrapped, traded in (ASC 845), written off or stolen. Seven worked examples with the numbers, and the documents auditors ask for."
summary: "A practical walkthrough of journal entries for every type of fixed asset disposal. Covers the generic disposal pattern, then steps through sale, retirement, trade-in (with the ASC 845 commercial-substance test), write-off, and casualty loss — each with a worked example and the JE that ties out. Plus the authorization and evidence anchors auditors require."
tags: ["fixed asset disposal", "disposal journal entry", "ASC 360", "ASC 845", "asset retirement", "trade-in accounting", "asset write-off", "fixed assets", "Excel", "accounting"]
author: "KDesk Accounting"
ShowToc: true
TocOpen: true
weight: 15
---

Fixed asset disposals are where audit issues hide. The depreciation math is mechanical — once you have a schedule that ties, it stays tied month after month. Disposals are different. Every disposal is a one-off transaction with its own paperwork trail, its own gain/loss calculation, and a journal entry that varies depending on whether you sold the asset, traded it in, scrapped it, or lost it to a casualty.

Auditors know this. When they sample your fixed asset register, the disposals are what they look at hardest — proceeds, authorization, evidence of removal, and whether the entry posted the right way.

This post walks through the journal entry pattern for every disposal type a SaaS finance team is likely to encounter. We'll start with the generic structure, then work through five specific disposal types with examples and the JEs that tie out.

---

## The Generic Disposal Journal Entry

Every fixed asset disposal does four things at once on the balance sheet:

1. **Removes the asset's original cost** from the asset account (CR Asset @ cost).
2. **Removes the accumulated depreciation** booked against that asset (DR Accumulated Depreciation).
3. **Records any consideration received** — cash, a receivable, a new asset (DR Cash / Receivable / New Asset).
4. **Recognizes the gain or loss** on the disposal (CR Gain on Disposal *or* DR Loss on Disposal).

The general pattern:

| Account                        | DR     | CR     |
|--------------------------------|--------|--------|
| Cash / AR / New Asset (consideration) | XXX    |        |
| Accumulated Depreciation       | XXX    |        |
| Loss on Disposal (if loss)     | XXX    |        |
| &nbsp;&nbsp;&nbsp;Asset @ original cost                |        | XXX    |
| &nbsp;&nbsp;&nbsp;Gain on Disposal (if gain)           |        | XXX    |

The math is simple in principle: **Gain or (Loss) = Consideration Received − Net Book Value (NBV)** where NBV = original cost − accumulated depreciation through the disposal date.

### Fully depreciated or not fully depreciated

The entry has the same shape either way. What changes is whether anything is left to recognize.

- **Not fully depreciated.** Net book value is still above zero. Remove the cost and the accumulated depreciation booked through the disposal date; the difference between what you received and the remaining net book value is the gain or loss. If the asset is scrapped for nothing, the whole remaining net book value is a loss.
- **Fully depreciated.** Accumulated depreciation equals cost less salvage value. With no salvage value, removing the two leaves nothing to recognize, and any proceeds are all gain. With a salvage value still on the books, that amount is the remaining net book value: a loss if the asset is scrapped for nothing, and otherwise the figure the proceeds are compared against.

The complications come from (a) what counts as "consideration received" — particularly with trade-ins, (b) how you handle accumulated depreciation when the disposal falls mid-month, and (c) the audit evidence around the disposal itself. Let's walk through each disposal type.

---

## 1. Sale — Asset Sold for Cash

This is the cleanest disposal type. You sell the asset, you receive cash, you compare proceeds to NBV, and you book the gain or loss.

**Example.** A delivery vehicle was placed in service on March 1, 2026 at a cost of $42,000 with a $4,200 salvage value, a 60-month useful life, sum-of-years-digits (SYD) depreciation and a full-month convention. The vehicle is sold on June 15, 2027 for $32,000 cash.

- Original cost: **$42,000**
- Accumulated depreciation through June 2027: **$15,960**. The depreciable base is $37,800. Year 1 (March 2026 to February 2027) takes 5/15 of it, $12,600. Year 2 takes 4/15, which is $10,080 or $840 a month, and four of those months have run (March to June 2027, with a full month in the month of sale): $3,360.
- NBV at disposal: $42,000 − $15,960 = **$26,040**
- Proceeds: **$32,000**
- Gain on disposal: $32,000 − $26,040 = **$5,960**

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| Cash                           | 32,000.00 |           |
| Accumulated Depreciation — Vehicles | 15,960.00 |           |
| &nbsp;&nbsp;&nbsp;Vehicles @ cost              |           | 42,000.00 |
| &nbsp;&nbsp;&nbsp;Gain on Disposal             |           |  5,960.00 |

Total debits = $47,960. Total credits = $47,960. Entry balances.

If the vehicle had been sold for $20,000 instead, the entry flips:

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| Cash                           | 20,000.00 |           |
| Accumulated Depreciation — Vehicles | 15,960.00 |           |
| Loss on Disposal               |  6,040.00 |           |
| &nbsp;&nbsp;&nbsp;Vehicles @ cost              |           | 42,000.00 |

Same mechanics, different sign on the gain/loss line.

{{< try-in-excel id="fixed-assets-disposal" title="Get the accumulated depreciation in Excel" href="https://kdeskaccounting.gumroad.com/l/fixed-asset-rollforward-free" label="Download the free 5-asset register" >}}
The number every disposal entry needs is accumulated depreciation through the disposal date. Enter the vehicle above in the free register (sum-of-years-digits, 60 months, $4,200 salvage, full month) and its Schedule tab shows $15,960 accumulated and $26,040 of net book value at June 2027. It holds five assets and shows 36 months, on straight-line, double-declining or sum-of-years-digits. The [full workbook](/templates/fixed-assets/) ($79) adds the Disposal Log, which works out the gain or loss, and the JE Generator, which writes the entry.
{{< /try-in-excel >}}

**Audit evidence required.** Bill of sale, deposit confirmation showing the proceeds hit your bank account, signed disposal authorization (typically COO or CFO for assets above your materiality threshold), and the counterparty's name and address.

---

## 2. Retirement — Asset Scrapped with No Proceeds

A retirement is what you book when an asset reaches end of life and is disposed of for nothing — scrapped, discarded, or simply taken offline. There's no cash. If the asset was fully depreciated with no salvage value, the entry zeros it out and there's no P&L impact. If there's residual NBV at retirement, the remaining NBV becomes a loss.

**Example A — Fully depreciated asset retired.** An $8,000 server bought January 2021 with 60-month useful life, straight-line, was fully depreciated by January 2026. The server is retired and hauled away in May 2026 with no proceeds.

- Original cost: $8,000
- Accumulated depreciation: $8,000 (fully depreciated)
- NBV: $0
- Proceeds: $0
- Gain/Loss: $0

| Account                        | DR       | CR       |
|--------------------------------|----------|----------|
| Accumulated Depreciation — Servers | 8,000.00 |          |
| &nbsp;&nbsp;&nbsp;Servers @ cost               |          | 8,000.00 |

Clean reversal. No income statement impact.

**Example B — Retirement with residual NBV.** An $8,000 server retired with $2,000 of NBV still on the books (only $6,000 accumulated depreciation because it was retired early).

| Account                        | DR       | CR       |
|--------------------------------|----------|----------|
| Accumulated Depreciation — Servers | 6,000.00 |          |
| Loss on Disposal               | 2,000.00 |          |
| &nbsp;&nbsp;&nbsp;Servers @ cost               |          | 8,000.00 |

The residual NBV becomes an immediate loss because the server came out of service with no warning. If you know ahead of time that an asset will be retired early, ASC 360-10-35-47 has you shorten its useful life and depreciate the remaining book value over the months it stays in use (a change in estimate under ASC 250), so it is down to salvage value on the day it stops being used and little or nothing is left to write off.

**Audit evidence required.** Scrap receipt or destruction certificate, authorization signed by the asset owner or department head, and a notation in the asset register stating the reason for early retirement (technology refresh, equipment failure, etc.).

---

## 3. Trade-in — Asset Exchanged for a New Asset (ASC 845)

Trade-ins are the disposal type most commonly mis-booked. The complication is ASC 845, which governs nonmonetary exchanges. The accounting depends first on whether the exchange has **commercial substance**, defined in ASC 845-10-30-4 as an exchange where future cash flows are expected to change significantly as a result of the swap.

**The commercial-substance test.** Your future cash flows must be expected to change significantly because of the exchange. They are if either of these is true:

1. The configuration (risk, timing, amount) of the future cash flows of the asset received differs significantly from that of the asset given up.
2. The entity-specific value of the asset received (what it is worth to your business in use) differs from that of the asset given up, and the difference is significant relative to the fair values exchanged.

Most trade-ins for genuinely different assets — old laptop fleet for a new server rack, old vehicle for a different vehicle class — pass this test easily. Like-kind trades (one model of laptop for the next year's model, used in the same workflow) often **don't** pass it.

**Why it matters:** with commercial substance, you account for the exchange at **fair value** and recognize the full gain or loss. Without it, you account at **carryover basis** — the new asset is recorded at the NBV of the old asset (plus any cash paid), and no gain is recognized.

**Example C — Trade-in with commercial substance.** Old delivery vehicle: cost $30,000, accumulated depreciation $24,000, NBV $6,000. Traded for a new vehicle with a sticker price of $40,000. Dealer credits $10,000 for the trade-in, you pay $30,000 cash. The new vehicle is a larger cargo van with different operational economics, so the exchange has commercial substance.

- Fair value of old vehicle (trade-in credit): $10,000
- NBV of old vehicle: $6,000
- Gain on disposal: $10,000 − $6,000 = $4,000
- New vehicle recorded at fair value: $30,000 cash + $10,000 trade-in = **$40,000**

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| New Vehicle @ FV               | 40,000.00 |           |
| Accumulated Depreciation — Vehicles | 24,000.00 |           |
| &nbsp;&nbsp;&nbsp;Old Vehicle @ cost            |           | 30,000.00 |
| &nbsp;&nbsp;&nbsp;Cash                          |           | 30,000.00 |
| &nbsp;&nbsp;&nbsp;Gain on Disposal              |           |  4,000.00 |

Entry balances at $64,000 on each side.

**Example D — A swap without commercial substance.** The same old vehicle (cost $30,000, accumulated depreciation $24,000, NBV $6,000, fair value $10,000) is swapped with another company for a near-identical vehicle worth $12,000, and you pay $2,000 cash. It does the same job on the same routes, and the cash is 17% of the exchange. Per ASC 845-10-30-3, no gain is recognized; the new vehicle is recorded at carryover basis.

- Carryover basis: NBV of old ($6,000) + cash paid ($2,000) = **$8,000**

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| New Vehicle (carryover basis)  |  8,000.00 |           |
| Accumulated Depreciation — Vehicles | 24,000.00 |           |
| &nbsp;&nbsp;&nbsp;Old Vehicle @ cost            |           | 30,000.00 |
| &nbsp;&nbsp;&nbsp;Cash                          |           |  2,000.00 |

Entry balances at $32,000 on each side. No gain recognized, even though the old vehicle was worth $4,000 more than its book value.

**Cash matters.** When the cash is 25% or more of the fair value of the exchange, the transaction is treated as monetary and recorded at fair value. That covers most dealer trade-ins: in Example C the $30,000 of cash is 75% of the exchange, so the gain is recognized whether or not the vehicles are alike.

**Important asymmetry:** even without commercial substance, **losses** are still recognized if NBV exceeds fair value. ASC 845 doesn't shield you from loss recognition. The "no gain recognition" rule applies one direction only.

**Audit evidence required.** Trade-in agreement showing the dealer's valuation, fair-value documentation (independent appraisal, comparable sale data, or a bill of sale for a similar asset), and a memo documenting the commercial-substance assessment. This last one is the most-missed audit anchor. Your auditor will ask why you concluded the way you did.

---

## 4. Write-off — Asset Obsolete or Destroyed

A write-off is what you book when an asset becomes unusable without producing proceeds — damaged beyond repair, technologically obsolete and unsellable, or destroyed (a server room flood, for example).

The journal entry pattern is similar to a retirement, but with a P&L line for the entire NBV:

**Example.** Laptop fleet placed in service January 2024 for $12,000, straight-line over 36 months with no salvage value. It is destroyed in a server room flood in March 2026, after 27 months and $9,000 of depreciation. No insurance recovery.

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| Accumulated Depreciation — Computer Equipment | 9,000.00  |           |
| Loss on Disposal — Write-off   | 3,000.00  |           |
| &nbsp;&nbsp;&nbsp;Computer Equipment @ cost     |           | 12,000.00 |

The remaining NBV ($3,000) becomes a loss on disposal in the period of the write-off.

If you later receive insurance proceeds for the destroyed assets, that's a **separate** journal entry — DR Cash, CR Insurance Recovery (or CR Loss on Disposal in the same period if the insurance lands within the same close). Don't combine the two into a single entry; auditors want them separable.

**Audit evidence required.** Damage report, photo evidence, insurance claim documentation if applicable, and signed authorization for the write-off from the appropriate authority (typically CFO for material write-offs).

---

## 5. Casualty Loss / Theft

Casualty loss and theft are accounting-wise the same as a write-off but typically route through a **Casualty Loss** account rather than a routine Loss on Disposal, depending on your chart of accounts. The separate account matters because a material loss that is unusual or infrequent is shown as its own line in income from continuing operations or disclosed in the notes (ASC 220-20).

**Example.** Machinery worth $15,000 (cost), $5,000 accumulated depreciation, stolen from the warehouse. NBV at theft = $10,000. Insurance receivable confirmed at $8,000.

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| Accumulated Depreciation — Machinery | 5,000.00  |           |
| Insurance Receivable           | 8,000.00  |           |
| Casualty Loss                  | 2,000.00  |           |
| &nbsp;&nbsp;&nbsp;Machinery @ cost              |           | 15,000.00 |

When the insurance pays, you clear the receivable: DR Cash $8,000, CR Insurance Receivable $8,000.

If you have no insurance, the entire NBV becomes the casualty loss:

| Account                        | DR        | CR        |
|--------------------------------|-----------|-----------|
| Accumulated Depreciation — Machinery | 5,000.00  |           |
| Casualty Loss                  | 10,000.00 |           |
| &nbsp;&nbsp;&nbsp;Machinery @ cost              |           | 15,000.00 |

**Audit evidence required.** Police report (for theft), insurance claim filing, evidence of insurance carrier acceptance (for the receivable side), and a memo describing the event.

---

## Three Disposal Pitfalls That Cause Audit Findings

A few common mistakes that show up in audit findings around disposals:

**1. Forgetting partial-period depreciation up to the disposal date.** If your convention is Full Month, an asset disposed of on June 15 still earns June depreciation. If your convention is Mid-Month, depreciation stops mid-month. Whatever your policy is, apply it consistently — and document the convention in your asset policy table. The NBV at disposal must reflect depreciation through the actual disposal date, not the prior month-end.

**2. Deleting the disposed asset row from the register.** This destroys the audit trail. Auditors will sample disposals during fieldwork and ask to vouch back to the register. If the row is gone, you're scrambling to reproduce documentation. The correct approach: keep the row in the register, mark the asset's status as Disposed, and post the disposal entry separately on the Disposal Log. The asset register row gets "soft-deleted," not removed.

**3. Trade-in commercial-substance assessment skipped entirely.** This is a common ASC 845 miss. Companies book trade-ins at the dealer's trade-in valuation (recognizing gain) without ever testing whether the exchange has commercial substance. For a like-for-like swap with little or no cash (one server for another of the same configuration), commercial substance is often absent and no gain should be recognized; where cash is 25% or more of the exchange, fair value applies. The fix is a one-paragraph memo at disposal time documenting your assessment. It takes five minutes; skipping it can cost a restatement.

---

## How the Fixed Asset Rollforward Workbook Handles Disposals

The [Fixed Asset Rollforward Workbook](/templates/fixed-assets/) ships with a dedicated Disposal Log tab that takes all five disposal types. For each disposal you enter:

- Asset ID (dropdown linked to the Register)
- Disposal date and disposal type (Sale, Retirement, Trade-in, Write-off, Theft-loss)
- Commercial Substance flag (Y/N/N/A) for trade-ins: a record of your ASC 845 assessment
- Proceeds, Authorization name and date, Evidence Type, Evidence Reference, Counterparty

The workbook automatically calculates Disposal Cost, Accumulated Depreciation at disposal, NBV at disposal, and Gain/(Loss). The JE Generator then renders the disposal entry — DR Cash, DR Accum Depr, CR Asset @ cost, and either DR Loss or CR Gain — period-gated so only in-period disposals appear in the export. It writes that same entry for every disposal type. For a trade-in, enter the trade-in credit as proceeds and book the new asset yourself; without commercial substance, use the carryover-basis entry above instead.

The Reconciliation tab ties the register, the rollforward and the schedule to each other after disposals are removed, and a diagnostic counts any disposal dated after the reporting period.

If you're managing a register with more than a handful of disposals per year, the workbook handles the bookkeeping mechanics so you can focus on the audit evidence side. [Get the workbook for $79](https://kdeskaccounting.gumroad.com/l/fixed-asset-rollforward), or [try the free 5-asset version](https://kdeskaccounting.gumroad.com/l/fixed-asset-rollforward-free) first: it has the register and the month-by-month depreciation schedule, so you can check its numbers against your own assets before you buy. The Disposal Log, JE Generator and Reconciliation are in the full workbook.

---

For the depreciation math behind the NBV calculation — how you arrive at the accumulated depreciation balance at disposal date — see [Fixed Asset Depreciation Schedule in Excel: How to Build One From Scratch](/posts/fixed-asset-depreciation-schedule-excel/). For broader month-end close coverage, the [month-end close checklist for controllers](/posts/month-end-close-checklist-controllers/) walks the full close workflow including fixed-asset and disposal procedures.
