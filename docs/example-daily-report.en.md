---
description: "Example: on the 1st of every month at 09:30, export this store's previous-month sales report, keep a CSV per marketplace, and send the monthly summary plus the files to the WeCom group."
---

# Export last month's sales report every month and post it to the group

At 09:30 on the 1st of each month Vibe Seller uses this store's own browser to
get into Seller Central, exports **last month's** sales data, saves it as CSV per
marketplace, and sends the monthly summary — revenue, orders, refunds, anything
unusual — together with those CSVs to your WeCom group.

Setup takes about 5 minutes; after that it runs once a month by itself.

## What you need first

- A store with its browser set up and able to sign in to Seller Central (see
  [Stores & Browsers](stores.md));
- A **WeCom** group bot: file delivery works on WeCom only today — DingTalk,
  Feishu and Slack bots can send text but not files (see
  [Chat bots](chat-bots.md)).

## 1. Add the group bot

Exactly the same as [step 1 of the mailbox example](example-email-wecom.md#1-add-the-group-bot):
**Settings → Integrations → Chat bots** → **Add Bot**, paste the Webhook URL,
**Save**, then **Test**.

## 2. Create the schedule

On the **Tasks** page in the sidebar, **select this store** on the left, switch
to the **Scheduled** sub-tab and click **New Schedule**.

**Title**: "Monthly sales report"

**Description** (copy this block, and replace the group name with yours):

> Export last month's sales report for this store, save it as CSV per
> marketplace, then send the CSVs plus a monthly summary (revenue, orders,
> refunds, anything unusual) to the "Ops group" bot.

Want Excel instead of CSV? Write Excel in the description.

**Frequency**: every 1 months; **Day of Month**: 1; **At time**: 09:30;
**Timezone**: the zone you work in.

![The New Schedule form: every 1 month, day 1, 09:30](images/example-report-schedule_en.png)

Click **Create**. From then on it runs on the 1st of every month at 09:30. You
don't restate "last month" each time — it works out the previous month from the
date. It already knows how to export reports from Seller Central; you don't have
to teach it.

For several stores, create the same schedule under each store.

## What you get after it runs

Open that round's run on the **Tasks** page: the result is numbers, and a file
list.

![The finished run: last month's revenue, orders, refunds, an anomaly, the CSVs, posted to the Ops group](images/example-report-result_en.png)

At the same time the WeCom group gets the summary with those CSVs under it. You
can also open the **N files the AI made while working** line at the bottom of
the task and take them from there, or click **Download All (ZIP)**.

## Questions this example gets

**DingTalk / Feishu / Slack groups don't get the files?**
File delivery is WeCom-only today (up to 20 MB per file). On other platforms the
summary still arrives; download the files from the bottom of the task.

**Weekly instead, or a month I missed?**
For weekly, set the frequency to every 1 weeks, pick a day and write "last week"
in the description. To get a month you missed, don't touch the schedule — open
any run and ask "also export the 2026-09 one".

**Is the data complete on the 1st?**
Not always: some reports (monthly storage fees, for one) come out later in the
month. Anything missing is named in the result; ask for it again later.

**Does Re-run throw away the report it already downloaded?**
Yes. **Re-run** clears the task, and the files go with it. To build on the last
result, just send a follow-up in the task, e.g. “re-summarise the US file by
SKU”.

**The report didn't export, or the numbers look wrong?**
The result says which step it didn't complete. Most often the store's browser
lost its login. Confirm you can get into Seller Central with that store's
browser, then ask in the same task to redo that step.
