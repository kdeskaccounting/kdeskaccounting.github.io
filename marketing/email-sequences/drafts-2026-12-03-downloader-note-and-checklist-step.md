# Two drafts for Stephen's OK (2026-12-03)

**Status:** drafts. Nothing here has been sent or loaded into MailerLite. Both need Stephen's yes on the wording first.

Voice rules from `free-download-followup.md` apply: open on the reader's situation, no emojis, sign as Stephen, never call Stephen a CPA, no tax advice.

---

## 1. Personal note to a business downloader

**Why:** one person has bought the full lease workbook so far, and that sale came after an email exchange about the buyer's own file. The note asks for the exchange instead of waiting for it.

**When:** within a day of a free download from a business address. The daily Gumroad sync sees every download; picking out the business addresses for a note is a small addition to it, not built yet.

**How it goes out (to decide):** plain text from Stephen's own mailbox, one message at a time. Either Claude leaves a Gmail draft and Stephen presses send, or Stephen OKs sending it without the stop.

**No link, no price, no code.** The only ask is a reply.

### Lease workbook

Subject: Your lease workbook: what are you working on?

```
Hi {first name},

I'm Stephen. I built the lease workbook you downloaded yesterday.

One question: what are you using it for? A lease you're booking now, a move off lease software, year-end schedules?

Tell me and I'll point you to the right tab, or tell you plainly if the workbook is the wrong tool. If one of your leases doesn't fit the file (an odd payment schedule, a modification), send me the terms and I'll show you how I'd set it up.

Stephen Michels
KDesk Accounting
```

When Gumroad has no first name, the greeting is "Hi," on its own.

### The line that changes per product

| Free file | Second paragraph |
|---|---|
| Lease workbook | What are you using it for? A lease you're booking now, a move off lease software, year-end schedules? |
| Fixed asset register | What are you using it for? A new register, an asset you're disposing of, year-end depreciation? |
| Month-end close checklist | What are you using it for? A first close with a new team, a cleanup, replacing a checklist kept somewhere else? |
| Commission workbook | What are you using it for? Capitalizing commissions for the first time, an audit request, a plan change? |
| SaaS metrics, runway | What are you using it for? A board deck, a raise, a monthly report? |

The third paragraph's example changes with it (for fixed assets: "If an asset doesn't fit the register, send me the details and I'll show you how I'd set it up.").

---

## 2. Day-7 email for month-end checklist downloaders

**Why:** the checklist drew 9 of the 20 people who clicked through to Gumroad in the 28 days to 2026-12-02, and it is free with no paid version. Today its downloaders get the standard day-7 email with the bundle's fields dropped in, which pitches $599 and says "Same file structure, so anything you've entered copies straight across." That sentence is not true of the checklist and the bundle.

**What changes:** checklist downloaders get this email on day 7 in place of email 3. Everyone else keeps email 3 as it is.

**How it is wired (after the OK):** one condition in the MailerLite automation on the `product_name` field, set in the MailerLite editor. Automation email bodies can't be changed through the API.

Subject: The schedule behind two lines of your close checklist

```
Hi there,

A week ago you downloaded the month-end close checklist. Two of its 18 reconciliations, Fixed Assets — Cost and Accumulated Depreciation, tie to a fixed asset register and its depreciation schedule, and many teams still keep both by hand.

The Fixed Asset Rollforward Workbook builds them: 50 assets, four depreciation methods, the journal entries, a rollforward by category and a disposal log. It is $79, and this link takes 20% off:
https://kdeskaccounting.gumroad.com/l/fixed-asset-rollforward/UPGRADE20

There is a free 5-asset version if you'd like to check its numbers against yours first:
https://kdeskaccounting.gumroad.com/l/fixed-asset-rollforward-free

If the schedule that slows your close is a different one, reply and tell me which. I read every reply.

— Stephen
KDesk Accounting · kdeskaccounting.com
```

The existing email 3 says the 20% link is good "this week", but `UPGRADE20` has no end date. This draft leaves the deadline out.
