---
description: The six things you need to understand in Vibe Seller — stores, tasks (two scopes), schedules, knowledge and Skills, integrations and AI models — and how they connect, in one diagram.
---

# Core Concepts

Six things to know. Here's how they fit together:

```mermaid
flowchart LR
    STORE[Store] -->|task bound to it| TASK[Task]
    WEB[All Stores] -->|task with no store| TASK
    TASK -->|sends, to open a seller center| SUB[Sub-tasks]
    SUB --> STORE
    SCHEDULE[Schedule] -->|fires| TASK
    KNOW[Knowledge & Skills] -->|starts with prior experience| TASK
    TASK -->|records what it learned| KNOW
    INTEG[Integrations] -->|email · group chat · docs · calendar| TASK
    MODEL[AI Model] -->|which model| TASK
```

The task is the centre: the **store** decides which logged-in browser it uses,
a **schedule** decides when it runs by itself, **knowledge & Skills** decide how
well it knows your shop, **integrations** decide what it can use besides the
browser, and the **AI model** decides which model does the work.

## Store

To let the AI work on a shop, create a store for it. **One store = one
logged-in browser + that shop's own notes.** The browser can be the shop's
profile in an anti-detect browser such as Ziniao or AdsPower, or a Chrome that
Vibe Seller opens just for it; see [Supported browsers](browsers.en.md#supported-browsers)
for the full list.

On that store's tasks the AI uses only that store's browser, reads only that
store's notes, and records what it learns only there; several stores can run
at the same time without getting in each other's way.

Choosing a browser and setting each one up: [Which browser backend](browsers.en.md#which-browser-backend)
and [Per-browser setup guides](browsers.en.md#per-browser-setup-guides); how
several stores run at once: [Running several stores at once](stores.en.md#running-several-stores-at-once).

## Task

You write one sentence; the AI plans the steps, drives the browser and hands
back a report. Every step it took stays in the task detail for you to look
back at.

When you create a task, first pick where: a store in the store list on the
left, or the last row, **All Stores**.

| | Created under a store | Created under All Stores |
|---|---|---|
| Browser | That store's own browser, already logged in | A generic Chrome not logged in to any store — public pages only |
| Can it open the seller center? | Yes, directly | Not by itself — it sends sub-tasks in, one per store |
| Good for | One shop's work: ad tuning, listings, report exports, stock checks | Work across stores, or public-web lookups only: tracking shipments, looking things up, comparing shops |
| Execution mode | Follows your default (Auto by default) | Follows your default (Auto by default) |

After sending its sub-tasks, an All Stores task waits in **Waiting**; once
they have all finished, it combines each store's result into one answer for
you, with nothing for you to do in between.

By default a task runs as soon as you submit it (**Auto**). For anything hard
to undo — price changes, budget moves, bulk listing changes — use **Review**:
the AI writes a plan first and starts only after you click **Confirm &
Execute**. Switch a single task at the bottom of its detail; the default for
new tasks is in **Settings → General → Task Defaults → Execution mode**.

How many tasks run at once is set in **Settings → General → Task Defaults →
Tasks running at once** (default 2).

Day-to-day usage: [Tasks](using-tasks.en.md).

## Schedule

Turns a one-off sentence into “do this every Monday”. When it fires, a
schedule creates a task to do the work, and each run's history stays attached
to the schedule.

An **All Stores** schedule creates one task per run by default. When you
create it, tick **One task for each store** under **Advanced** to give every
store its own task each run, and then **Run in order** to finish one store
before starting the next.

Schedules run automatically by default. Switch **Execution mode** to
**Review** when you create one and the AI writes a plan first; it starts only
after you click **Approve**, and every later run follows that plan. Approval
never expires.

What suits a schedule and how to review or revise its plan:
[Schedules](schedules.en.md#review-the-plan-first-optional).

## Knowledge & Skills

The AI's memory is plain markdown on your computer — readable, editable,
copyable to another machine. The **Knowledge** page in the sidebar is where you
manage it, in two ways: **Files** for editing by hand, **AI Chat** for telling
the AI in words and letting it file things.

- **Official Knowledge** — platform rules and how-tos from the Vibe Seller
  team; view-only, updated automatically;
- **My Knowledge** — experience the AI picked up and rules you gave it, shared
  by all stores;
- **each store's own files** — how that shop's pages work, dead ends already
  hit, your own requirements;
- **Skills** — operation manuals written for the AI. Official skills for
  Amazon, Noon and others are built in (view-only); ones you write or import
  are yours to edit.

Files a task downloads (reports, statements) go to the store's **Task Files**,
kept by month, separate from the knowledge. What the AI learns while working goes
into the files above, so the next run starts with that experience. Where the
files are and how to write a skill: [Knowledge & Skills](knowledge.en.md#whats-on-the-page).

## Integrations

Besides driving the browser, the AI can use these services directly:

- **Email** — search the inbox, draft and send replies;
- **Chat bots** — post results and alerts to WeCom, DingTalk, Feishu or Slack
  groups;
- **WeCom / Feishu / DingTalk** — write docs and sheets, send messages,
  schedule events and create to-dos with each vendor's official program;
- **Google Workspace** — read and send Gmail, edit Sheets and Docs, manage the
  calendar;
- **Dida365 / TickTick** — read and write your to-dos;
- **Vibe Seller Ads API** — Amazon ads work through the API instead of
  clicking through the console;
- **Custom MCP servers** — let tasks call the tools of an outside service;
- **AI image generation** — product hero images and infographics.

Pointing the other way, **MCP access** lets Claude, Codex and similar tools use
Vibe Seller: create tasks, follow them, review plans.

One task can mix them: check stock in the browser → build a Google Sheet →
post the summary to a group chat → drop a to-do into TickTick. All of them are
turned on in **Settings**, no code; where each one lives:
[What you can connect](integrations.en.md#what-you-can-connect), and mixing
them: [Several integrations in one task](integrations.en.md#several-integrations-in-one-task).

## AI Model

One AI model = one provider + one model + one API key, stored on this machine
and added in **Settings → AI**. Use a cheap model for routine checks and a
stronger one when a task needs it — just pick another, nothing else changes.
New tasks use your default; switch a single task from the drop-down at the
bottom of its detail.

Each schedule run uses whatever your default model is at that moment, so
changing your default changes your schedules too. A schedule pinned to a
specific model keeps it, unless **Schedules follow the default model** is on
in **Settings → AI**.

Out of the box the default is **Claude**, which uses this computer's Claude
Code sign-in and settings; Vibe Seller itself comes with no model. Where to get keys and which
preset to pick: [Configure AI Models](llm-keys.md).

---

Ready? Go on to the [Quickstart](quickstart.md); if something breaks, the FAQ section in the left menu.
