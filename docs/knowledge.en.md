---
description: "Knowledge base and Skills — the AI's memory is in files you can read and edit: what to skip, how to browse and keep My Knowledge and store files up to date, per-store threshold overrides, and how to add your own skills."
---

# Knowledge & Skills

The AI doesn't start each task from scratch: it remembers how you ship, where
your ads were tuned to last time, and how each platform's pages work. That
memory is on the **Knowledge** page in the sidebar, as plain markdown files
you can read and edit.

The page has two modes (switch at the top): **Files** to browse and edit the
files; **AI Chat** to tell the assistant something and have it written into
the right file for you.

## What's on the page

The left side has four sections, top to bottom:

| Section | What's in it | What you do with it |
|---|---|---|
| Skills (**Official** / **My Skills**) | the AI's set procedures | see [Skills](#skills-teach-the-ai-your-procedures) below |
| Official Knowledge | platform instructions written for the AI | **skip it** — it updates itself; scroll past |
| My Knowledge | rules and experience shared by all your stores | browse, edit, add |
| Files | one folder per store: its profile, notes and **Task Files** | browse, edit, add |

Only **My Knowledge** and the store **Files** need your attention: whatever the
AI learns on a task is written there, and whatever rule you write there, the
AI follows.

### My Knowledge: shared by every store

Rules and experience that hold across stores: piggyback listings, shared
brands and suppliers, your team's general SOPs. The AI reads them on every
store's tasks.

### Store files: one store only

Click a store under **Files** to expand it. A new store starts with three
files: `STORE.md` (profile), `notes.md` (operational notes) and
`logistics.md`; the AI adds finer notes as it works, such as how a page works
on one platform and country.

Stores are **isolated**: on a task for store A, the AI sees only store A's
files.

### Task Files

**Task Files**, at the bottom of an expanded store, holds the reports and
exports tasks downloaded or produced, filed by month. Browse and download
them any time; deleting the task doesn't remove them. When a later task needs
the same data, the AI reads these files first instead of collecting it again,
which is why report tasks get faster over time.

## Keeping it up to date

**The easiest way is AI Chat**: tell the assistant “our US store ships with
FedEx, DHL for international” or “Store A's seller account email is
ops@example.com”, and it writes it into the right file; every related task
uses it from then on.

To edit by hand, switch to **Files**:

- open a file, click **Edit**, change it and click **Save**;
- under My Knowledge or a store, click **+ New File** to add a note;
- every file has **History**: made a mistake? **Reset to this version**.

![The Knowledge page: click Knowledge, pick the store's notes.md under Files and click Edit; the AI also writes the rules it learns into this file](images/knowledge-app-page_en.png)

If the AI remembers something wrong or out of date, fix the file: these
files are the AI's entire memory, so a correct file means a correct AI.
Official updates never touch My Knowledge, store files or My Skills.

## Store notes and parameter overrides

A store's `notes.md` has one extra job besides notes: some
built-in capabilities (currently mainly Amazon Ads) read their default
thresholds from it — one `key: value` line per setting in the store's
**top-level `notes.md`**, and for a repeated key **the last line wins**.

The ad audit/tuning defaults (overridable in `notes.md`; `:` or `=`, the key
is case-insensitive, and an explanation may follow after a dash or an opening
bracket):

| Key | Default | What it governs |
|---|---|---|
| `acos_no_lower` | 25 | don't propose bid cuts on targets whose ACOS is under this percent |
| `scale_roas` | 5 | a "hold" on a row with ROAS above this must carry an explicit reason |
| `change_cooldown_days` | 7 | targets changed within this many days are left alone by default |
| `cpc_floor_multiplier` | 1.1 | never cut a bid below the row's actual CPC × this — under the price it already clears, serving stops |
| `reconcile_tolerance` | 0.15 | allowed relative deviation when reconciling report totals |
| `noon_reconcile_floor` | 0.85 | minimum share of targeting spend that search terms must cover |

Example: a low-ticket store that tolerates more aggressive bid cuts just adds
`acos_no_lower: 20` to that store's `notes.md`. Only the **top-level
`notes.md`** of the store is read for overrides — a key inside a subfolder
note does nothing, and a mention inside a sentence ("20 would be fine")
doesn't count either: it must be its own `key: value` line.

Margin (`margin`) is not a server-checked rule but the AI's breakeven input:
untold, it assumes 25% and flags that in the report; writing `margin: 40`
makes it re-derive target ACOS and cut-off lines from your real margin.
And **anything you state directly in a task always beats these defaults** —
the notes.md values are for standards that hold for the store every run.

## Skills: teach the AI your procedures

A Skill is a written playbook for the agent (markdown steps, optionally with
scripts). Agents load relevant skills automatically while working, so they
follow your proven procedure instead of rediscovering it every task.

The skills panel has two tabs: **Official** and **My Skills**.

**You don't need to read the Official skills**: Amazon (ad tuning, listings,
report exports, FBA inbound, invoices, image studio), Noon, Qianniu
(Taobao / Tmall), review collection, browser automation and more work out of
the box, read-only, and update themselves daily (toggle: **Settings →
General → Skills → Auto-sync official skills**, on by default; off keeps the
local copy, and you can still click **Sync official skills** in the panel).

**My Skills** splits into **Custom** (created by you or the assistant) and
**Imported** (installed from a URL or an archive). Three ways to add your own:

1. **Let the AI remember** — the recommended one: walk it through a procedure
   once, then say “save this workflow as a skill so next time do it exactly
   like this”; it writes the skill file and follows it in later tasks;
2. **Ask in the Knowledge page's AI Chat** — e.g. “Create a skill for
   checking inactive listings”; the assistant asks the few details it needs
   and writes it;
3. **Click Create skill in the panel and write it** — it's a markdown file:
   a name plus a one-sentence description at the top (that sentence is how
   the AI decides when to use it), then concrete steps: which page to open,
   what to click, how to judge the result.

Imported skills are badged as such — local edits may diverge from the original
source.

### Import an existing skill

If you've already written a skill for Codex, Claude Code or another tool, you
can import it into Vibe Seller as it is — no need to rewrite it. Imported skills
appear under **My Skills**, and later tasks load them automatically.

There are two ways to import:

**Import with a task**

For a skill folder on the machine that runs Vibe Seller. Create a task (under
**All stores** or any store) and give the skill's path in the description, for
example:

> Import the skill at ~/.codex/skills/invoice-check into Vibe Seller.

The task imports the whole folder, including its scripts, templates and images.

![The finished task: the whole invoice-check folder imported, the script keeps its executable bit](images/skill_import_task_en.png)

Once imported, it shows under **My Skills** with the **Imported** badge:

![An imported skill under My Skills](images/skill_import_mine_en.png)

**Import over MCP**

For AI tools [connected over MCP](mcp.md), such as Codex or WorkBuddy. In that
tool's chat, send:

“Import my local invoice-check skill into Vibe Seller.”

The AI tool packs the skill folder and uploads it. The skill doesn't need to be
on the same machine as Vibe Seller.

**Import rules**

- The folder must have a `SKILL.md` at its root; the skill's name comes from
  its `name` field;
- If **My Skills** already has a skill with the same name, you're asked to
  confirm before it is replaced;
- A skill can't share a name with an official skill; rename it and import
  again.

You can also send the link to a public skill in the Knowledge page's **AI
Chat**, and the assistant installs it from that link.

![Sending a GitHub link in AI Chat; the assistant installs the skill](images/skill_import_url_chat_en.png)

## Backup and moving machines

These files are on the computer running Vibe Seller (by default in the
`.vibe-seller` folder in your home directory). To back up or move to another
machine, copy that whole folder.
