---
description: The six things you need to understand in Vibe Seller — stores, tasks (two scopes), schedules, knowledge and Skills, integrations and AI profiles — and how they connect, in one diagram.
---

# Core Concepts

Six things to know. Here's how they fit together:

```mermaid
flowchart LR
    STORE[Store] -->|task bound to it| TASK[Task]
    WEB[All Stores] -->|task with no store| TASK
    TASK -->|seller-console work is split into| SUB[Sub-tasks]
    SUB --> STORE
    SCHEDULE[Schedule] -->|fires| TASK
    KNOW[Knowledge & Skills] -->|starts with prior experience| TASK
    TASK -->|records what it learned| KNOW
    INTEG[Integrations] -->|email · chat bots · calendar · drive| TASK
    PROFILE[AI Profile] -->|which model| TASK
```

The task is the centre: the **store** decides which logged-in browser it can use, a **schedule** decides when it runs by itself, **knowledge & Skills** decide how well it knows your shop, **integrations** decide what it can call besides the browser, and the **AI profile** decides which model does the work.

## Store

One store = one logged-in browser + one memory. The login lives in the store's chosen backend — Ziniao, AdsPower, Yuehulian, Wenmai, BitBrowser, or a dedicated Chrome instance Vibe Seller keeps just for it; the memory is a folder of markdown files.

An agent works inside its own store's browser and never borrows another store's login, and writes that clearly belong to another store get rejected — so Store A's hard-won experience doesn't leak into Store B's notes. Three stores can run at the same time without interfering.

Choosing a backend and each vendor's credentials/setup: [Which browser backend](browsers.en.md#which-browser-backend) and [Per-browser setup guides](browsers.en.md#per-browser-setup-guides); how parallel stores are arranged: [Running several stores at once](stores.en.md#running-several-stores-at-once).

## Task

You write one sentence; the agent plans the steps, drives the browser itself and hands back a report. Every step and screenshot stays in the task detail and can be replayed.

There are two scopes — the only choice you need to think about up front. Pick a store in the sidebar, or pick the last row, **All Stores** (subtitled "No Store"):

| | Task bound to a store | Task created under **All Stores** |
|---|---|---|
| Which browser | That store's own logged-in browser, from the backend you bound | A generic Chrome with no store logged in — public pages only |
| Good for | Work inside one shop: ad tuning, listings, report exports, stock checks | Cross-store and public-web work: tracking shipments, looking things up, comparing shops |
| Opening a seller console | Do it directly | Not allowed — it splits the work into **sub-tasks**, each bound to one store, which use that store's login |
| Execution mode | Follows your default (Auto by default) | Follows your default (Auto by default) |
| Where notes are written | That store's own folder | Shared cross-store knowledge, then each sub-task writes back to its own store |

The app says it itself: "This is the cross-store task list. These tasks have a general web browser for public pages (search, tracking/logistics) plus email and messaging — but not a specific store's backend."

**Auto / Review** — the picker in the task footer: **Auto** means "Skip review, run immediately", **Review** means "Draft a plan, run after approval". The switch changes only that task, not your default; what new tasks start in is set in **Settings → General → Task Defaults → Default Execution Mode**. For anything hard to roll back — bid changes, budget moves, bulk listing changes — review first. After reading the plan, hit **Confirm & Execute**, or **Request Changes** to keep talking.

A **parent task and its sub-tasks** form a tree: the parent decides what needs doing and merges the findings, the children do the in-store work. When the parent finishes dispatching it doesn't complete — it parks in **Waiting** until every child has ended, then closes itself with a combined summary of the results. The default shape is one sub-task per store; different country sites of one store are handled inside that same sub-task rather than split up. Deleting a parent deletes the whole tree.

How many tasks run at once is set in **Settings → General → Max Concurrent Agents** (default 2). Tasks on the same platform in different countries take turns to avoid clashing; everything else runs in parallel in new tabs.

Day-to-day usage: [Tasks](using-tasks.en.md#two-scopes-where-you-create-a-task-decides-what-it-can-do).

## Schedule

Turns a one-off sentence into “do this every Monday”. A schedule creates ordinary tasks when it fires and keeps their history attached to itself.

A store-bound schedule fires exactly one task. An **All Stores** schedule picks its shape once, when you create it: **Fan out (one task per store)** or **Single (one task)**, with an optional **Run stores one at a time** so no two shops share the browser at the same moment.

Schedules you create yourself **run automatically by default**: when due, they run your instructions directly. Tick **Let me review the plan before it runs** and the AI writes a plan first; it runs only after you press **Approve** (in the bar at the top of the app or on the schedule's page), and every later fire follows that plan. Approval never expires.

What suits a schedule and how to review or revise its plan: [Schedules](schedules.en.md#review-the-plan-first-optional).

## Knowledge & Skills

The agent's memory is plain markdown on your disk — readable, editable, copyable between machines — all under `~/.vibe-seller/` (that's the **Knowledge Directory** line in **Settings → AI**). The page is called **Knowledge** and has two modes: **Files** for editing by hand, **AI Chat** for telling it in words and letting it file things.

- **Project Knowledge** — the platform knowledge that ships with the release, read-only;
- **Local Knowledge** — experience, rules and tips shared across all stores;
- **one folder per store** — that shop's page mechanics, dead ends it already hit, your own requirements;
- **Skills** — operation manuals written for the agent. Amazon, Noon and friends ship built-ins (read-only); ones you write or import are yours to edit.

Files the agent downloads while working (reports, statements) go under **Run Data**, filed by store and month, instead of mixing into the knowledge. After a run the agent updates what it learned, so the next one starts smarter. Where the files are and how to write a Skill: [Knowledge & Skills](knowledge.en.md#three-layers-of-knowledge).

## Integrations

Besides driving the browser, the agent can call external services directly: **Email** (read store mailboxes, draft replies), **Chat bots** (WeCom / DingTalk / Feishu / Slack), **Dida365 / TickTick**, **Google Workspace**, the **Amazon Ads API** (ad tasks hit the API instead of clicking through the console) — and, pointing the other way, **MCP**, which lets Claude, Codex and similar tools drive Vibe Seller.

One task can mix them: pull stock in the browser → build a Google Sheet → post the summary to a group chat → drop a todo into TickTick. Everything is hooked up under **Settings → Integrations**, no code. See [Several integrations in one task](integrations.en.md#several-integrations-in-one-task) in the [Integrations overview](integrations.en.md).

## AI Profile

One AI profile = one provider + one model + one API key, stored on this machine. Use DeepSeek for cheap routine checks and switch to Claude when something needs the big model — you just pick a different profile, nothing else changes. The task footer has a profile picker.

**Schedules have no picker of their own**: each fire uses whatever your default profile is at that moment, so changing your default changes the model for every schedule that follows the default. The "Sync schedules when default changes" switch under **Settings → AI** additionally moves schedules that were pinned to a specific profile. Out of the box that default is the built-in **Claude** profile ("System default environment" — it rides this machine's Claude Code session, so a signed-in subscription works with no key to enter).

Where to get keys and which preset to pick: [Configure AI Models](llm-keys.md).

## How is this different from using the Ziniao CLI directly?

At the "open a page and operate it" layer both drive the same browser backends (Vibe Seller rides Ziniao and the others too), but the attachment differs: the Ziniao CLI never connects to the browser itself — every browser action goes through a fixed action vocabulary exposed by a bridge service built into the Ziniao client, so that vocabulary is the ceiling; Vibe Seller attaches to the store browser kernel over native CDP, where the full protocol is available, unbounded by any intermediate action table. On top of that sits the framework:

- **Many stores, many tasks** — each store gets its own browser session; tasks run in parallel, and tasks on different countries of the same platform queue up automatically;
- **A memory per store** — how this console works, past mistakes, your house rules are kept in the store's own knowledge base, so the next task starts with experience;
- **Built-in Skills and integrations** — playbooks for Amazon, Noon, Qianniu and more work out of the box, plus email, group bots, the Amazon Ads API and other integrations a task can call;
- **A team panel** — colleagues build stores, send tasks, review plans and read results together in the browser.

While a task runs, Vibe Seller takes over that store's browser window — don't operate the same window by hand. Several stores can run at the same time: see [Running several stores at once](stores.en.md#running-several-stores-at-once).

---

Ready? Go on to the [Quickstart](quickstart.md); if something breaks, the [FAQ](faq.md).
