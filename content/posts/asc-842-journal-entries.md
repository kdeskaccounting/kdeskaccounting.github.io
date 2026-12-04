---
title: "ASC 842 Journal Entries: Operating and Finance Lease Examples"
date: 2026-03-11
product: asc842
lastmod: 2026-12-03
description: "ASC 842 journal entries with real numbers — initial recognition, monthly operating lease expense, monthly finance lease (depreciation + interest), and termination. Side-by-side debit/credit examples for both lease types."
summary: "ASC 842 journal entries trip up even experienced controllers. The initial recognition entry, the monthly operating lease expense, and the finance lease split between depreciation and interest all follow specific patterns. Here's an ASC 842 lease accounting example with every entry you need, with real numbers."
tags: ["ASC 842", "lease accounting", "journal entries", "operating lease", "finance lease", "Excel template", "GAAP"]
author: "KDesk Accounting"
ShowToc: true
TocOpen: true
weight: 2
faq:
  - q: "What is the journal entry for a lease under ASC 842?"
    a: "At commencement you debit the right-of-use asset and credit the lease liability for the present value of the payments. Each month, an operating lease books a single straight-line lease expense, while a finance lease books separate interest and depreciation entries."
  - q: "How are operating and finance lease journal entries different?"
    a: "An operating lease records one straight-line lease expense each period. A finance lease splits the cost into interest expense (effective-interest method) and depreciation of the ROU asset, producing a front-loaded total expense."
  - q: "What is the journal entry when a lease terminates early?"
    a: "You derecognize the remaining right-of-use asset and lease liability. Any difference between the two balances, plus any termination penalty paid, is recorded as a gain or loss on lease termination."
  - q: "Do you record interest separately on an operating lease under ASC 842?"
    a: "No. Interest is computed internally to amortize the liability, but it is not presented separately. The income statement shows only a single straight-line lease expense; the ROU amortization is a plug that makes total expense equal the straight-line payment."
---

Getting the balance sheet recognition right under ASC 842 is one thing. Generating the correct journal entries every period — and knowing which accounts to hit — is where most finance teams slow down.

*This guide is one part of the [complete ASC 842 lease accounting guide](/posts/asc-842-lease-accounting-guide/), which covers scope, classification, measurement, entries, modifications, and disclosure end to end.*

This guide covers every entry you'll need: initial recognition, monthly operating lease close, monthly finance lease close, and termination. All with real numbers.

## The Two Lease Types and Why They Matter

Under ASC 842, every lease is classified as either **operating** or **finance** — see [how to classify a lease using the five tests](/posts/operating-vs-finance-lease/). That classification drives the journal entry pattern for the entire lease term.

| | Operating Lease | Finance Lease |
|--|--|--|
| Balance sheet | ROU asset + lease liability | ROU asset + lease liability |
| P&L — expense | Single straight-line lease expense | Depreciation + interest (front-loaded) |
| Cash flow | Operating activities | Principal = financing; interest = operating |
| Typical examples | Office space, vehicles | Equipment, machinery, property you intend to own |

Both types require the same initial recognition entry. The difference shows up in the monthly entries. (Reporting under IFRS? [IFRS 16 vs ASC 842](/posts/asc-842-vs-ifrs-16/) — IFRS treats every lease like a finance lease, so use the finance-lease entries below and skip the operating section.)

---

## Initial Recognition (Commencement Date)

When a lease commences, you recognize the lease liability and ROU asset simultaneously.

**Lease liability** = present value of future lease payments, discounted at the incremental borrowing rate (IBR).

**ROU asset** = lease liability + initial direct costs (IDC) − lease incentives received. (See [how to calculate the ROU asset](/posts/right-of-use-asset-calculation-asc-842/) for the full breakdown.)

### Example

> 5-year office lease. Monthly payment: $5,000. IBR: 5%. No IDC, no incentives.
>
> Lease liability = PV(5%/12, 60, $5,000) = **$264,954**
> ROU asset = $264,954 + $0 − $0 = **$264,954**

### Entry at commencement

```
DR  Right-of-Use Asset          264,954
    CR  Lease Liability                    264,954
```

If there were prepaid rent or initial direct costs:

```
DR  Right-of-Use Asset          266,954
    CR  Lease Liability                    264,954
    CR  Cash / Prepaid Rent                 2,000
```

> **Note:** The ROU asset and lease liability are almost always equal at commencement unless you have IDC or incentives. If they're materially different, check your inputs.

---

## Monthly Operating Lease Entries

Operating leases use a **single straight-line expense** approach. The total cash payments over the lease term are divided equally across all periods, regardless of whether the actual payment is constant.

*Escalating rent, rent-free months, and what became of the old deferred rent account are worked through in [Deferred rent journal entries under ASC 842](/posts/deferred-rent-journal-entries-asc-842/).*

For constant monthly payments (the most common case), this means one clean entry per month:

Let's work through Month 1 of our example:

| Item | Month 1 |
|------|---------|
| Beginning liability | $264,954 |
| Interest (5%/12 × $264,954) | $1,104 |
| Cash payment | $5,000 |
| Principal reduction | $3,896 |
| Ending liability | $261,058 |
| Lease expense (straight-line) | $5,000 |
| ROU asset amortization (plug) | $3,896 |

### Month 1 entry

```
DR  Lease Expense               5,000
DR  Lease Liability             3,896
    CR  Right-of-Use Asset                3,896
    CR  Cash                              5,000
```

The ROU asset balance decreases by the principal portion each month. By the end of the lease, both the liability and the ROU asset reach $0.

{{< try-in-excel id="asc842-je" title="Run this lease in Excel" href="https://kdeskaccounting.gumroad.com/l/gljxc" label="Download the free 3-lease workbook" >}}
Type the lease above over one of the sample leases in the free workbook: operating, $5,000 a month, 60 months, 5%, with Payment Timing set to End of month (the file defaults to Beginning of month) and no free rent, escalation, initial direct costs or incentives. It returns the same $264,954 liability and the same schedule, month by month, for the first 36 months (interest $1,104 and principal $3,896 in month 1). The [full workbook](/templates/asc842/) ($249) writes these entries for up to 20 leases, using your GL codes.
{{< /try-in-excel >}}

---

## Monthly Finance Lease Entries

Finance leases split the income statement into **two separate lines**: depreciation (straight-line over the lease term) and interest expense (front-loaded using the effective interest method).

Using a similar example:

> 4-year equipment lease. Monthly payment: $2,500. IBR: 7%.
>
> Lease liability = PV(7%/12, 48, $2,500) = **$104,401**
> ROU asset = $104,401

### Month 1 — interest accrual

```
DR  Interest Expense            609        (104,401 × 7%/12)
    CR  Lease Liability                        609
```

### Month 1 — cash payment

```
DR  Lease Liability             2,500
    CR  Cash                              2,500
```

### Month 1 — depreciation

```
DR  Depreciation Expense        2,175      (104,401 ÷ 48 months)
    CR  Accumulated Depreciation              2,175
```

Total Month 1 expense: **$609 interest + $2,175 depreciation = $2,784**

By Month 48, interest expense is down to about $15 and total expense is about $2,190 — noticeably lower than early periods.

---

## Short-Term Lease Entries (Practical Expedient)

If the lease term is 12 months or less at commencement, you can elect the short-term exemption and skip balance sheet recognition entirely.

```
DR  Lease Expense               350
    CR  Cash                              350
```

No ROU asset, no liability, no amortization schedule. Just a straight operating expense each period.

---

## Lease Termination Entry

When a lease ends (or is terminated early), you derecognize both the ROU asset and the lease liability. If the balances aren't equal at termination, the difference hits the income statement as a gain or loss.

### Early termination (example)

> Lease terminated in Month 30 of a 60-month lease.
> Remaining ROU asset: $132,696. Remaining liability: $134,500. Termination penalty: $8,000.

```
DR  Lease Liability             134,500
DR  Loss on Lease Termination   6,196
    CR  Right-of-Use Asset                132,696
    CR  Cash (termination penalty)           8,000
```

---

## Common Mistakes

**1. Using a rate you can't support as the rate implicit in the lease**
ASC 842 uses the rate implicit in the lease when it is readily determinable. Most lessees can't determine it, because it depends on the lessor's numbers, so they use the IBR.

**2. Remeasuring the liability every time an index or rate moves**
Under ASC 842, a change in the index or rate your payments depend on does not by itself trigger remeasurement. The difference is variable lease cost in the period incurred; you update to the current rate only when the liability is remeasured for another reason, such as a change in lease term (ASC 842-10-35-4 and 35-5). IFRS 16 does remeasure, which is where the confusion comes from.

**3. Treating operating lease ROU amortization as a separate line**
Operating lease ROU amortization is a **plug** — it's not separately disclosed. The only P&L line is "Lease Expense."

**4. Wrong cash flow classification for finance leases**
Finance lease principal payments go in **financing activities**. Interest payments go in **operating activities**.

**5. Not reconciling the liability rollforward to the GL**
At period end, your lease liability balance per the amortization schedule should tie exactly to the GL.

---

## Frequently Asked Questions

**What is the journal entry for a lease under ASC 842?**
At commencement you debit the right-of-use asset and credit the lease liability for the present value of the payments. Each month, an operating lease books a single straight-line lease expense, while a finance lease books separate interest and depreciation entries.

**How are operating and finance lease journal entries different?**
An operating lease records one straight-line lease expense each period. A finance lease splits the cost into interest expense (effective-interest method) and depreciation of the ROU asset, producing a front-loaded total expense.

**What is the journal entry when a lease terminates early?**
You derecognize the remaining right-of-use asset and lease liability. Any difference between the two balances, plus any termination penalty paid, is recorded as a gain or loss on lease termination.

**Do you record interest separately on an operating lease under ASC 842?**
No. Interest is computed internally to amortize the liability, but it is not presented separately. The income statement shows only a single straight-line lease expense; the ROU amortization is a plug that makes total expense equal the straight-line payment.

---

## The Reconciliation Problem

The journal entries above all pull from the same [lease amortization schedule](/posts/asc-842-amortization-schedule-excel/), and they work cleanly for a single lease. With 5, 10, or 20 leases across different commencement dates, you need a systematic way to aggregate interest, depreciation, and amortization — and tie everything to the balance sheet.

That's exactly what the ASC 842 Lease Accounting Workbook handles — 20 leases, 120-month amortization schedule, period-level journal entry aggregation, and a reconciliation tab that confirms everything ties to $0 every month.

**[$249, one time. No subscription. Get it here →](https://kdeskaccounting.gumroad.com/l/phxigq)**

Or [try the free 3-lease version](https://kdeskaccounting.gumroad.com/l/gljxc) to see it working before you buy.

---

*KDesk Accounting builds practical Excel tools for finance teams. [Browse all templates →](/templates/)*
