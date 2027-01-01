---
description: "Knowledge base and Skills — the AI's memory is in files you can read and edit: what each part holds, how to browse and keep My Knowledge and Store Knowledge up to date, per-store threshold overrides, and how to add your own skills."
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
| Skills (**Official Skills** / **My Skills**) | the AI's set procedures | folded; open it when you need it, see [Skills](#skills-teach-the-ai-your-procedures) below |
| Official Knowledge | platform instructions written for the AI | folded; updates itself |
| My Knowledge | rules and experience shared by all your stores | open it to browse, edit, add |
| Store Knowledge | one folder per store: its profile, notes and **Task Files** (folded) | browse, edit, add |

![The Knowledge page opens with only Store Knowledge expanded and every other section folded; the red boxes are your own content: My Knowledge, Store Knowledge and Task Files](images/knowledge-app-page_en.png){ width="640" }

Whatever the AI learns on a task is written to **My Knowledge** and **Store
Knowledge**, and whatever rule you write there, the AI follows.

### My Knowledge: shared by every store

Rules and experience that hold across stores: piggyback listings, shared
brands and suppliers, your team's general SOPs. The AI reads them on every
store's tasks.

### Store Knowledge: one store only

Click a store under **Store Knowledge** to expand it. A new store starts with three
files: `STORE.md` (profile), `notes.md` (operational notes) and
`logistics.md`; the AI adds finer notes as it works, such as how a page works
on one platform and country.

Stores are **isolated**: on a task for store A, the AI sees only store A's
files.

### Task Files

**Task Files**, at the bottom of an expanded store (folded; click to open),
are files the AI saved while running tasks that the store's later tasks can
reuse, such as downloaded reports and exported spreadsheets. When a later
task needs the same data, it uses them instead of downloading it again,
which is why report tasks get faster over time. Deleting a task doesn't
remove them.

Task Files clean themselves up: a file no task has used for the number of
days in **Auto-delete old tasks** is deleted, and none is kept longer than
180 days. Files still in use are never deleted.

## Keeping it up to date

**The easiest way is AI Chat**: tell the assistant “our US store ships with
FedEx, DHL for international” or “Store A's seller account email is
ops@example.com”, and it writes it into the right file; every related task
uses it from then on.

To edit by hand, switch to **Files**:

- open a file, click **Edit**, change it and click **Save**;
- under My Knowledge or a store, click **+ New File** to add a note;
- every file has **History**: made a mistake? **Reset to this version**.

![Click Knowledge, pick the store's notes.md and click Edit to change it; the AI also writes the store rules it learns on tasks into this file](images/knowledge-edit-steps_en.png)

If the AI remembers something wrong or out of date, fix the file: these
files are the AI's entire memory, so a correct file means a correct AI.
Official updates never touch My Knowledge, Store Knowledge or My Skills.

### When a change takes effect

The AI finds files in the knowledge base through an index:

- **It updates itself every night**: at 3 a.m. the system tidies the knowledge
  base and updates the index. Nothing for you to do.
- **Tasks on the same day may miss a file you just added or changed.** To use
  it right away, do either of these:
    - name the file in the task's description, e.g. “Read this store's
      `returns.md` in the knowledge base first, then handle the returns”;
    - update it by hand: on the **Tasks** page select **All Stores**, open
      **Daily store knowledge tidy-up** under **Scheduled** and click
      **Run Now**. Create your task once it finishes.

## A store's ad standards

When the AI audits or tunes your Amazon or Noon ads, it judges by the default
standards below. Every store is different, so you can change them per store:

| Standard | Default |
|---|---|
| Don't lower bids on keywords whose ACOS is under | 25% |
| Keeping a keyword whose ROAS is above this unchanged needs a stated reason | 5 |
| Leave a changed keyword alone for | 7 days |
| Never lower a bid below the actual cost per click times (any lower and it stops winning traffic) | 1.1 |
| Margin (the AI's breakeven input) | assumed 25% if you don't say, and noted in the report |

To change one, just tell the AI in a sentence, in a task or in AI Chat, for
example:

> This store sells low-priced items; from now on it's fine to lower bids on
> keywords with ACOS under 20%.
>
> This store's margin is 40%.

Say it's the store's standard **from now on**, and the AI records it in that
store's `notes.md` and follows it on every later run. A one-off request
(“lower this keyword to 1.00 this time”) just goes in the task and doesn't
change the store's standards. **Anything you state directly in a task always
beats these defaults.**

## Skills: teach the AI your procedures

A Skill is a written playbook for the agent (markdown steps, optionally with
scripts). Agents load relevant skills automatically while working, so they
follow your proven procedure instead of rediscovering it every task.

The **Skills** section holds two parts, **Official Skills** and **My Skills**, both folded; open one to see its skills.

**Official Skills** work out of the box: Amazon (ad tuning, listings, report
exports, FBA inbound, invoices, image studio), Noon, Qianniu (Taobao / Tmall),
review collection, browser automation and more; read-only, and update themselves daily (toggle: **Settings →
General → Skills → Auto-sync official skills**, on by default; off keeps the
local copy, and you can still click the ↻ beside **Official Skills** to sync by hand).

**My Skills** holds your own skills: the ones you or the assistant created and
the ones you imported; a skill installed from a URL shows its source site.
Three ways to add your own:

1. **Let the AI remember** — the recommended one: walk it through a procedure
   once, then say “save this workflow as a skill so next time do it exactly
   like this”; it writes the skill file and follows it in later tasks;
2. **Ask in the Knowledge page's AI Chat** — e.g. “Create a skill for
   checking inactive listings”; the assistant asks the few details it needs
   and writes it;
3. **Click the + beside My Skills and write it** — it's a markdown file:
   a name plus a one-sentence description at the top (that sentence is how
   the AI decides when to use it), then concrete steps: which page to open,
   what to click, how to judge the result.

A skill installed from a URL may drift from its source once you edit it
locally.

### Import an existing skill

If you've already written a skill for Codex, Claude Code or another tool, you
can import it into Vibe Seller as it is — no need to rewrite it. Imported skills
appear under **My Skills**, and later tasks load them automatically.

There are three ways to import:

**Import with a task**

For a skill folder on the machine that runs Vibe Seller. Create a task (under
**All stores** or any store) and give the skill's path in the description, for
example:

> Import the skill at `C:\Users\YourName\.codex\skills\invoice-check` into Vibe Seller.

Codex keeps skills in these two folders by default, one subfolder per skill:

| System | Installed by Codex | Added by you |
|---|---|---|
| Windows | `C:\Users\YourName\.codex\skills` | `C:\Users\YourName\.agents\skills` |
| macOS | `~/.codex/skills` | `~/.agents/skills` |

The task imports the whole folder, including its scripts, templates and images.

![The finished task: the whole invoice-check folder imported, the script keeps its executable bit](images/skill_import_task_en.png)

Once imported, it shows under **My Skills**:

![An imported skill under My Skills](images/skill_import_mine_en.png)

**Import over MCP**

For AI tools [connected over MCP](mcp.md), such as Codex, DSH or WorkBuddy. In that
tool's chat, send:

“Import my local invoice-check skill into Vibe Seller.”

The AI tool packs the skill folder and uploads it. The skill doesn't need to be
on the same machine as Vibe Seller.

**Import in AI Chat**

For a skill folder on the machine that runs Vibe Seller. On the Knowledge page,
switch to **AI Chat** and send:

> Import the skill at `C:\Users\YourName\.codex\skills\invoice-check`.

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
