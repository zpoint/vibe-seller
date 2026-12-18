---
title: "Analyse Amazon ad ACOS with AI and apply the fixes"
description: "Example: one task in a store that reads the store's Amazon ads for the last 30 days, lists every targeting and search term above 30% ACOS with spend, orders and a proposal, and applies the ones you name in a reply — nothing changes until you do."
---

# Analyse ad ACOS, get optimisation advice for anything above 30%, and apply it

Create one task under a store and have it read that store's Amazon ads for the
last 30 days: every targeting and search term above 30% ACOS goes into a table —
spend, orders, current bid, what to do about it — and it then applies the rows
you approve.

**Saying "and apply it" in the description does not let it change your ads on
the spot**: it shows you the list of changes first and stops. It changes
anything only after you reply with which rows to apply, and only those.

This is a one-off task: create it, and it runs once. Setup takes about 15
minutes (not counting the Amazon ad authorization).

## What you need first

- A store with its browser set up (see [Stores & Browsers](stores.md));
- Optional but strongly recommended: this store's **Amazon Ads authorization**.
  With it, reading the ad data is far faster and cheaper than having the AI
  click through pages.

## 1. (Optional) Authorize the Ads API for this store

Open **Settings → Integrations → Vibe Seller Ads API**. The table lists every
store, one row each; click **Authorize** next to this store.

![The Ads API panel: one row per store, Authorize next to the store](images/ads_panel_en.png)

Then click **Open the browser to authorize**: the consent page opens in **this
store's own browser**. Sign in with that store's seller account and consent; the
page notices the authorization by itself. Only an admin can authorize.

It also runs without the authorization — just slower and more expensive; see
[Amazon Ads API setup](ads-api.md).

## 2. Create the task in the store

**Tasks** in the sidebar → **select this store** on the left → **New Task**.

**Title**: "Ad ACOS clean-up"

**Description** (copy this block, and replace 30% with your own line):

> Analyse this store's Amazon ads for the last 30 days and list every targeting
> and search term with ACOS above 30%, with its spend, orders and why it is a
> problem, then propose a fix (lower bid / add negative / pause) and apply it.

![The New Task dialog: this store selected, description filled in](images/example-ads-task_en.png)

Click **Create & Run** and the task starts right away.

## 3. (Optional) Make your standard this store's standard

The 30% in the description applies to this task only. For every later task on
this store to follow it, write it into the store's notes: **Knowledge** → pick
the store → `notes.md`, in plain language — which SKU is a new launch, what ACOS
it takes before it needs touching.

![The store's notes: one rule about a new launch, plus the store's margin and bid-cut standard](images/example-ads-notes_en.png)

Or just say “this is this store's standard from now on” in a task and it writes
it in for you. For the defaults, see
[A store's ad standards](knowledge.en.md#a-stores-ad-standards).

## What you get when it finishes

The task holds a table sorted by ACOS first: every row with its spend, orders,
current bid and one proposal, and under the table a line saying nothing has been
changed yet.

![The ACOS table: rows over the line, spend, orders and the proposal for each](images/example-ads-result_en.png)

That is where it waits for you. Type one line in the box below saying which rows
to apply, and it continues:

![Reply in the task: which proposals to apply](images/example-ads-confirm_en.png)

"All of them", "the first 3 as proposed", "not the two pauses yet" all work. It
changes only the rows you named, then checks each one afterwards. Reply
"nothing" and it just keeps the report.

If it shows a choice card asking which ones to change, just answer in the
message box.

## Questions this example gets

**Will it change my ads on its own?**
No. The analysis only produces the list; to change anything, you reply in the
task naming the rows.

**What does one run cost?**
With the Ads API authorized, a run can cost about a cent; without it, driving
the browser, a run can cost half a dollar or so. More campaigns and search
terms cost more —
see the [Measured comparison](ads-api.md#measured-comparison).

**Want the result as an Excel file?**
Say “save it as Excel” in the task and it makes an Excel file; download it from
the bottom of the task.

**Want the last 90 days too?**
Ask “run the last 90 days too” in the same task and it carries on.

---

Want it every week instead? Turn the same description into a schedule: **Tasks**
in the sidebar → **Scheduled** → **New Schedule**, frequency every 1 weeks —
see [Scheduled Tasks](schedules.md).
