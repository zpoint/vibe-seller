---
description: "How to create a task, the difference between a task under a store and one under All Stores, Auto vs Review modes, statuses, answering the AI, follow-ups and retry, why a task is slow, and how it differs from RPA."
---

# Tasks

A task is one piece of work you hand to the AI: say in a sentence what you
want, and the AI plans the steps, drives the browser and hands you a result
report.

The one thing to decide up front is where you create it: under a store, or
under **All Stores**. That decides whether the AI can go straight into a seller
center — see [Two scopes](#two-scopes-where-you-create-a-task-decides-what-it-can-do).

## Creating a task

On the **Tasks** page in the sidebar:

1. **Pick where** — click a store in the store list on the left to create the
   task under that store; stay on **All Stores** to create a task that belongs
   to no store;
2. Click **New Task** and write what the AI should do, the way you'd brief a
   colleague, e.g. “review the ads and pause every keyword above 30% ACOS” or
   “export the sales report for the past 7 days”. The title is written for you;
3. Attach files if needed — drag them into the input, paste a screenshot with
   Ctrl+V, or click to browse (any file type, up to 100 MB each). The AI can
   read them directly;
4. Submit. By default the task **starts right away** — there is no separate run
   button.

A new task uses the AI you set as default in **Settings → AI**; switch a single
task's AI from the drop-down at the bottom of its detail.

## Two scopes: where you create a task decides what it can do

Before you create a task, look at what is selected in the store list on the
left: pick a store and the task belongs to that store; pick **All Stores** (the
last row) and the task belongs to no store. The difference:

| | Created under a store | Created under All Stores |
|---|---|---|
| **Browser** | That store's Ziniao (or other anti-detect browser) or Chrome, already logged in | A generic Chrome not logged in to any store |
| **Can it open the seller center?** | Yes, directly | Not by itself; when it needs to, it sends sub-tasks in (see below) |
| **What the AI reads** | That store's notes, plus the [knowledge](knowledge.en.md#whats-on-the-page) all stores share; never another store's notes | The knowledge all stores share |
| **Good for** | One store's work: ad tuning, report exports, listing products | Work across stores: check every store, combine their numbers; or public web lookups only (search, parcel tracking) |

An All Stores task can't open a seller center, but it **can** read and send
email and post to your group chat — none of that needs a browser.

### When an All Stores task needs a seller center: it sends sub-tasks

An All Stores task can't open a seller center itself, but it can **send
sub-tasks** in. Each sub-task belongs to one store and works with that store's
browser and login, just like a task you create under that store. It takes three
steps:

1. **Send sub-tasks** — the AI works out which stores' seller centers it needs
   and creates one sub-task per store (a store's different marketplaces are
   handled in the same sub-task);
2. **Wait** — while the sub-tasks work in their stores, the original task (the
   parent, from here on) waits in **Waiting**;
3. **Summarise for you** — once every sub-task has ended, the parent picks up
   again by itself: it collects each store's result and writes one combined
   answer. If a sub-task failed, the summary says which store and what is
   missing because of it.

The AI runs these three steps by itself: when it sees the task needs a seller
center, it sends the sub-tasks, waits for them to finish and brings the results
back, with nothing for you to do in between.

The parent's detail shows the **Subtasks** list, with a count per state next to its heading; the first 3 show — click **Show all** for the rest.

![Parent task detail: the sub-task list and the aggregated summary](images/using-tasks-app-subtasks_en.png)

To follow up on one store, open that sub-task and message it. When that
sub-task runs again, the parent reopens too and updates its summary once the
sub-task finishes.

**Which to use:** for one store's work, create the task under that store — no
sub-task in between, and the AI uses that store's notes directly. Use All
Stores for patrols and summaries across stores, and let the AI split the work
and bring the results back together. Schedules have the same two scopes — see
[Scheduled Tasks](schedules.md).

## Auto mode vs Review mode

- **Auto** — once you submit, the AI starts working. Good for routine work you
  already trust it with.
- **Review** — the AI first writes an execution plan and the task waits at
  **Needs your approval**. Click **Confirm & Execute** to let it start; if the
  plan isn't right, type what to change and send, and the AI writes a new
  version (v2, v3 …) until you confirm. Good for price changes, budget changes,
  bulk listing changes — anything hard to undo.

**Where to set it**

- Default for new tasks: **Settings → General → Task Defaults → Execution
  mode**. A task starts as soon as you submit it, so set this beforehand if you
  want tasks reviewed first;
- One task: the **Auto / Review** switch at the bottom of the task detail. It
  changes only that task, not your default.

All Stores tasks work the same way.

**A task is reviewed once.** After it has started executing, your follow-ups
and any plan the AI rewrites run straight away — no new confirm.

**Sub-tasks aren't reviewed separately.** You already reviewed the parent's
plan (or chose Auto), so sub-tasks run straight away by default. A sub-task
can't send sub-tasks of its own.

![Review mode: the plan is ready, waiting for Confirm & Execute or your feedback](images/using-tasks-app-plan-review_en.png)

## The statuses you'll see

| Status | Meaning |
|---|---|
| **Pending** | Just created, not started yet |
| **Queued** | Waiting for a free slot — see [Concurrency and queueing](#concurrency-and-queueing) |
| **Planning** | Review mode: the AI is writing its plan |
| **Needs your approval** | The plan is ready; click **Confirm & Execute** |
| **Running** | The AI is working |
| **Waiting** | Waiting for you to answer, for a condition such as an email reply, or for its sub-tasks to finish |
| **Completed** | The result report is in |
| **Failed** | Something went wrong; the reason is in the task detail |

**Completed** doesn't mean everything got done: whatever the AI couldn't do is
listed in the result report.

## Answering the AI when it asks

When the AI needs you to decide something, a question card appears in the
conversation. You can answer it two ways:

- **Pick** — choose an option, or **Other...** to write your own, then click
  **Submit Answers** once every question is answered;
- **Just reply** — skip the options with **Type freely instead**, or simply
  send a message; the AI continues from what you said.

If nobody answers within 10 minutes, the task pauses in **Waiting** and stops
holding an AI slot, so other tasks keep running. Once you answer, the task
picks up where it asked.

The waiting card shows how long the task will wait. If nobody has answered by
then, the task stops on its own; reply in the input afterwards and the AI still
picks up where it stopped.

![A task waiting for you: the question card with its option chips, and the waiting card with reason and max wait](images/using-tasks-app-question_en.png)

## Messaging a running task

You can add instructions in the input at any time. While the AI is working,
your message reaches it once the current step is done; while it is waiting for
you, the message takes effect right away.

## When the task is done

- **Result report** — what was done, the conclusion, and what couldn't be done;
- **Files** — files the AI hands you (reports, exports, images …) sit right
  under that turn's answer, with a preview and a download. Everything else the
  task produced is folded into the **N files the AI made while working** line
  at the bottom: open it for the list, or download them all as a ZIP;
- **Task Files** — a store task's important reports and exports are saved to
  that store's **Task Files**, which you can always find on the
  [Knowledge](knowledge.en.md#task-files) page; deleting the task doesn't remove
  them;
- **Keep talking** — you can still message a finished task; see the next
  section.

The bottom of the task detail shows the task's usage: how full the context is
(red when nearly full) and the estimated cost; click it for tokens, turns and
the rest. For a model covered by your plan, the cost reads **Included in
plan**.

![The whole task detail: attachments up top, the answered question, the result report, generated files and the usage meter](images/using-tasks-app-store-task_en.png)

## Continue, retry, stop, delete

- **Follow up** — messaging a completed or failed task carries on in the
  **same task**: the earlier conversation and files are all still there;
- **Continue** — a completed or failed task has a **Continue** button at the
  top of its detail. The AI picks up where it stopped and doesn't redo what's
  done. Good for a task that broke off halfway;
- **Retry** (**Re-run** on a completed task) — ⚠️ **starts over**: it clears
  the task's conversation and the files it produced (downloaded reports,
  scraped data) and runs it again, keeping only the files you attached. To
  build on the last run, follow up or use **Continue** instead;
- **Stop** — click **Stop** at any time while it runs. A stopped task is marked
  failed and keeps its conversation and files; you can follow up or retry
  later;
- **Delete** — removes the task together with its sub-tasks and all their
  files, after a warning. A running task has no Delete button; stop it first.

Completed and failed tasks are **deleted automatically** after 30 days by
default (a parent with sub-tasks is kept, so you can look back at each run's
summary). Change the number of days in **Settings → General → Task Defaults →
Auto-delete old tasks**; 0 means never.

Task Files in Knowledge follow the same number of days: a file no task has
used for that long is deleted. They are kept for 180 days at most.

## Concurrency and queueing

Tasks of different stores use their own browsers and run at the same time;
several tasks of one store usually run at the same time too, each in its own
tab. A task queues (status **Queued**) when:

- it needs a different marketplace of the same store: one browser can be logged
  in to one marketplace at a time, so those tasks take turns;
- a [schedule](schedules.md) has **Run in order** turned on;
- the number of running tasks has hit the limit — change it in **Settings →
  General → Task Defaults → Tasks running at once** (default 2, up to 10).

## FAQ

<details markdown="1" id="task-slow">
<summary><b>Why is a task so slow?</b></summary>

**This is normal.** The AI does not run a fixed program: at every step it opens a page, looks
at the screen, works out what to do next and then clicks. How fast it answers also depends on
the AI model provider you chose. So even looking up one number can take a few minutes. In
return you do not have to watch it, and it copes when a page changes.

**A fixed procedure you run often can be made faster**: have the AI write it as a script and
save it as a skill. Next time it runs the script instead of reading the pages step by step.
After it has done the job once, say in the task:

```
Turn what you just did into a script, save it as a skill, and use the script next time
```

This works the same way as RPA and **suits only procedures that do not change**. When the page
is redesigned the script stops working, and the AI has to fix it. Leave work that needs
judgement, such as analysing ads or writing copy, to the AI step by step.

To manage skills, see
[Skills: teach the AI your procedures](knowledge.md#skills-teach-the-ai-your-procedures).
Amazon ads need no script of your own: binding the [Ads API](ads-api.md) makes them much
faster.

</details>

<details markdown="1" id="rpa-difference">
<summary><b>How is it different from RPA tools such as Yingdao (影刀)?</b></summary>

RPA runs steps that were recorded or written beforehand. It is fast and suits procedures that do
not change; when a page changes, the steps have to be adjusted.

In Vibe Seller the AI looks at the page and decides each step. It is slower, but there is no
procedure to build first, it copes when a page changes, and it can do work that needs judgement,
such as analysing ads or writing copy. For a fixed procedure, the AI can also write a script and
save it as a skill to run.

</details>
