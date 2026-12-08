---
description: "Scheduled tasks: frequency and timezone choices, store schedules vs All-Stores schedules (one task / one task for each store), optional plan review, pause and Run-now, run history, and cross-run memory."
---

# Scheduled Tasks

A scheduled task is "create a task automatically when the time comes": you write
a recurring job (daily report export, weekly ad check, hourly inbox sweep) once,
pick a timetable, and it fires on its own from then on.

## Creating a schedule

The **Tasks** page in the sidebar has two sub-tabs, **Tasks** and **Scheduled**;
on the Scheduled tab, click **New Schedule**. As with one-off tasks, **where you
create it decides its scope** — [Tasks](using-tasks.md) explains the two scopes:

- Created **with a store selected** — the modal is titled "New Schedule for
  {store}"; each fire creates one task for that store, using that store's
  browser and memory;
- Created **with no store selected** (All Stores scope) — each fire is one task
  by default, and the form gains an **Advanced** section, covered in the next
  section.

Write what the AI should do on each recurring basis (the subtitle asks "What
should the AI do on a recurring basis?" — phrase it like a [task
description](using-tasks.md#creating-a-task)), pick the frequency and time,
submit. A file every run needs (a SKU list, say) can go in **Attachments**: each
run gets it, the same as a file attached to a task, and **Edit** removes or
replaces it later.

![The New Schedule form: frequency, at-time, timezone, attachments, execution mode, and — in the All Stores scope — the folded Advanced section](images/schedules-app-new-modal_en.png)

### Creating one from a conversation

Once you and the AI have got something working in a conversation, say "make this
a scheduled task" and the **New Schedule** form above opens. The AI has already
filled in what each run should do from the conversation, so you only confirm the
time and click **Create**. The AI never creates a schedule itself: it is saved
only when you click **Create**.

Here is an example: post the US dollar to Chinese yuan rate to a WeCom group
every day.

**1. Get it working, then ask for a schedule.** Have the AI look up today's rate
once. When the result is right, say in the same conversation how often it should
run and where the result goes:

![The conversation has today's rate, and the message box says "Make this a scheduled task: check it every day at 9 am and post the result to the WeCom group"](images/schedules-chat-draft-1_en.png)

**2. The form opens, already filled in.** **What should run each time** is the
full instruction the AI wrote from the conversation: where to get the data, how
to work it out, what to do when a source fails, and which group gets the message
in what format. It is complete enough that a run never needs to look back at
this conversation. The time you mentioned in the chat (every day at 09:00) is
already selected. If every run needs a file from the conversation (a SKU list
you uploaded, say), the AI puts it in the form's attachments, just as if you had
uploaded it there; remove it or add others. Check it and click **Create**:

![The New Schedule form that opened: the instruction is filled in, the frequency is every day, at 09:00](images/schedules-chat-draft-2_en.png)

**3. You stay in the conversation.** The card in the chat now says **Schedule
created**, and **View schedule** opens it. The task's **Schedules** row at the
top lists the schedules made from it, and the schedule's page shows the task it
was created from, so each links to the other:

![The Schedules row at the top of the conversation lists the schedule made from it; the draft card says Schedule created, with View schedule](images/schedules-chat-draft-3_en.png)

**4. It runs on its own.** Each run starts a new task that fetches the data
again and posts it to the group. Below is the result after **Run now** on the
schedule's page:

![A run of the schedule: today's rate, posted to the WeCom group](images/schedules-chat-draft-4_en.png)

Good to know:

- **Scope**: said in a store's task, it can only be that store's schedule. Ask a
  store task for all stores and the AI tells you to create it under **All
  Stores**. Said under **All Stores**, the AI sets the scope from the
  conversation, and **Runs on** in the form lets you pick all stores or one
  store.
- **Cancel**: closing the form creates nothing, and the card says **Cancelled —
  no schedule was created**. The AI is not left waiting: it learns that you
  cancelled at its next reply. Click **Reopen** on the card to create it after
  all.
- **A newer draft**: if the AI drafts again, the older card says **Replaced by a
  newer draft below**. Use the newer one.
- **One at a time**: asked for several schedules, the AI drafts the first; once
  you save or close its form, say so and it drafts the next.
- **Created once**: one draft makes at most one schedule. Clicking **Create**
  again for a draft that was already saved tells you so, with **View the
  schedule**.

## Which scope to pick

| | Store schedule | All Stores (default) | All Stores · **One task for each store** ticked |
|---|---|---|---|
| Per fire | **1 task** for that store | exactly **1 task**, bound to no store | **one task per store**, in parallel — or one after another with **Run in order** |
| Browser | That store's Ziniao (or other anti-detect browser) / Chrome profile | The generic web browser (public pages, email, chat messages); store-backend work is split into sub-tasks by the agent | Each store task uses its own store's browser |
| Good for | One shop's reports or ad patrols | Work that spans or sits outside stores: a shared mailbox, cross-store summaries | Every store doing the same job: weekly ad audit, listing patrol |

Under **Advanced**, tick **One task for each store** and at each run every store
does your instructions on its own. Two options come with it:

- **Run in order** — finish one store before starting the next, instead of
  running them all at once. Use it when every store logs into the same
  marketplace portal: on one machine the Ziniao profiles crowd into one client,
  and two stores driving the same portal at once starve each other. One store
  failing does not block the rest of the line;
- **Summary step** — when the job needs a single cross-store summary after
  every store finishes, the AI registers it while authoring the plan (the plan
  panel then shows "Summary step"). Once the whole
  batch is done, the system automatically runs one extra store-less task that
  receives every store's results and merges them into the overall report.
  Nothing for you to do — just read it in the run history.

![A schedule with one task for each store, run in order: the plan panel shows "Run in order" and the summary step; runs are grouped per store](images/schedules-app-fanout-serial_en.png)

## Review the plan first (optional)

A new schedule's **Execution mode** is **Auto** by default: when it's due, it
runs your instructions directly — nothing to confirm.

If you'd like to see how the AI plans to do it first, switch **Execution mode**
to **Review** when you create it:

- Right after creation the AI writes a plan (status **Planning**); when it's
  done the status becomes **Needs your approval**, and a bar appears at the
  **very top** of the app: "N scheduled tasks have a plan waiting for your
  approval → Review". Click it to open the plan.
- Press **Approve** and the status becomes **Ready**; every later run follows
  that plan without re-planning. Not right? Press **Request changes**, say what
  to change, and the AI writes a new version for you to approve.
- **Approval never expires**: the plan waits for you as long as it takes.
  Until you approve, the schedule runs nothing.
- To adjust a plan that's already in use, also press **Request changes** — the
  **approved plan keeps running** until you approve the new one.
- **Editing the schedule description** drops the old plan; the AI writes a new
  one for your approval, and the schedule doesn't run until you approve it.
  Changing the title, frequency or timezone doesn't affect the plan.
- If writing the plan fails, the status shows **Plan failed** with the reason;
  press **Try again**.

You can change **Execution mode** any time under **Edit**: switched to
**Review**, it needs an approved plan before it runs again; switched back to
**Auto**, the plan is dropped and it runs your instructions directly.

## Frequency and timezone

Frequencies are "every N minutes / hours / days", or a weekly (pick the
weekday) or monthly (pick the day of month) cycle; day/week/month runs also
take an **At time** (hour and minute). A one-day interval displays as "Daily
HH:MM" in the list.

Each schedule carries its own **timezone** — "the time it fires" is computed in
that zone, independent of the server or where you are. New schedules start from
your browser's timezone; the global default is set in **Settings → General →
Schedule Defaults → Default Schedule Timezone**.

## Defaults

**Settings → General → Schedule Defaults** holds the default timezone above.
(The default Auto/Review choice for one-off tasks lives next door under
**Task Defaults → Execution mode**.)

## Pause, resume, Run Now

The schedule detail page has **Pause / Resume** and **Run Now**:

- Run Now fires once regardless of whether the schedule is paused — for a
  manual pass before a vacation, or a trial run right after you approve a plan.
  A schedule with plan review needs an approved plan first (otherwise the
  button is disabled);
- While one of this schedule's runs is still in progress, Run Now is disabled
  with the tooltip "A task is already running";
- **Runs** lists the tasks each fire created (the planning task is excluded);
  All-Stores runs are grouped by store. Open any run for the normal task detail
  — follow it up or retry it there. The next fire time is shown as **Next Run**.

## AI profile

Schedules created in the web app **follow your default AI profile**: each fire
takes whatever your current default profile is at that moment. Switch your
default from model A to model B and every unpinned schedule uses B from the
next fire — no per-schedule edits.

Schedules created by external agents (over MCP) can **pin** a specific profile;
pinned schedules ignore your default. The toggle in Settings → AI profiles,
**"Sync scheduled tasks when changing the default profile"** (off by default),
exists for those: when on, changing the default also re-points your pinned
schedules to the new default.

## Memory across runs

Successive fires of one schedule don't start from amnesia: the agent keeps
cursors between runs — "last email read", "last order processed", "last report
date" — so each run handles only what's new. Nothing to configure; the agent
maintains this per task type on its own.

## Common recipes

| What you want | How to set it up |
|---|---|
| Export yesterday's sales report for this shop at 9:00 every morning | Schedule under the store, every 1 day at 09:00 |
| A weekly ad audit of every store, plus one merged summary | No store, **One task for each store** + **Run in order**; the summary step gets registered by the AI in the plan |
| Sweep the shared inbox hourly: reply where due, file what matters | No store, Advanced left as is, every 1 hour |

## Limits and gotchas

- **Store binding and One task for each store are fixed at creation.** You
  can't convert a store schedule into an All-Stores one later — delete it and
  create it again;
- With **One task for each store**, every fire creates a task for **every store
  on this server** — with many stores, mind concurrency and token spend;
- A schedule with plan review but no approved plan yet skips its fires and
  refuses Run Now;
- **A fired run never waits for an answer.** Nobody is at the screen when a
  schedule fires, so the AI is not allowed to stop and ask: it picks the
  option it would recommend (the safest one when unsure), or skips a step it
  can't do safely, and lists every question it would have asked under
  "Open questions" in its result — the run then completes, it does not sit in
  **Waiting** for your reply. Put decisions you want made a certain way
  into the schedule's prompt. (With plan review on, the AI writing the plan
  may still ask — you are reviewing it then.)
- If a fired task is stuck in **Waiting** for your answer when the next fire
  arrives, the scheduler cancels the stale waiting run rather than blocking
  the timetable — the new fire proceeds normally.
- If the computer is asleep or off, or Vibe Seller isn't running, when a fire
  comes due, that fire is skipped and not made up later. To keep overnight
  schedules reliable, see [Keep It Running 24/7](always-on.md).
