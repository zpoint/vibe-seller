---
description: "Example: one weekly trigger sweeps every store's listings — inactive and suppressed items, missing main images and missing required attributes, listed by SKU with the cause and a suggested action, then merged into one cross-store list."
---

# Sweep every store's listings once a week

Every Tuesday at 10:00 Vibe Seller creates one task per store, goes into each
store and walks its listings: inactive items, suppressed items, missing main
images and missing required attributes, listed by SKU with the cause and a
suggested action. When every store is done, it merges one cross-store list.
**It only reports — no listing is changed**; which ones to fix is your call.

Setup takes about 5 minutes; after that it runs weekly by itself.

## What you need first

- Every store's browser set up and able to sign in to Seller Central (see
  [Stores & Browsers](stores.md)): a store it can't sign in to will fail;
- Optional: a group bot, so results land in the group (see
  [Chat bots](chat-bots.md) — the same one the
  [mailbox example](example-email-wecom.md) uses).

## 1. Create the schedule

On the **Tasks** page in the sidebar, select **All Stores** on the left, switch
to the **Scheduled** sub-tab and click **New Schedule**.

**Title**: "Weekly listing health check"

**Description** (copy this block, and replace the group name with yours):

> Check every listing in this store for items that are inactive or suppressed,
> or that are missing a main image or required attributes. List them by SKU with
> the cause and a suggested action, and send the result to the "Ops group" bot.

Leave "this store" as it is in the description: each store's task checks its own
store.

**Frequency**: every 1 weeks, **Day of Week** "Tuesday", **At time** 10:00;
**Timezone** your own zone.

**Advanced**: open it and tick **One task for each store**.

![The New Schedule form: every 1 week Tuesday 10:00, One task for each store ticked under Advanced](images/example-listing-schedule_en.png)

Click **Create**. From then on it runs every Tuesday at 10:00.

## What you get after it runs

Each store's result is a list of problems by SKU, with the cause and the action:

![One store's result: 38 listings checked, 3 problems, causes and actions, nothing changed](images/example-listing-result_en.png)

The description asks for a group message, so each store posts its own result when
it finishes. When every store is done, one more task appears in the runs (in the
**System** group); the cross-store list is its result.

To look at one store more closely, or to have it explain one listing's cause, ask
in **that store's task**.

## Questions this example gets

**Will it fix a listing on its own?**
No. The description asks it to find problems and list suggested actions, so it
reports. Which listing to change is something you say in that store's task — the
edit is a separate step.

**One store failed. What happens to the rest?**
The other stores are unaffected, and the cross-store list says that store didn't
finish. Usually its browser couldn't sign in: open that store's browser from the
web UI, confirm you can get in, then click **Re-run** on that record.

**Can it check only some of the stores?**
Not today — **One task for each store** checks every store. If it's always the
same few, create a schedule under each of those stores instead.

**How long and how much with many stores?**
Both grow with the number of stores. Fire it once with **Run Now**, watch how long
each store actually takes and what the **Usage** strip at the bottom of the task
says it cost, and only then decide whether weekly is right.
