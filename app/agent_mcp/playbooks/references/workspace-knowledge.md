# Workspace knowledge: filing a folder of store material

When this applies: "我桌面 store-docs 文件夹里是我店铺的资料，帮我看一下
加到 Vibe Seller 里" · "把我这些运营笔记整理进知识库" · "把这个流程
存成技能" · "scan my store-docs folder and add it to Vibe Seller" ·
"turn this procedure into a skill".

What you need first: the folder's path (ask if the user did not say),
and the stores (`get_started`) — store-specific rows can only be
filed against a store that exists. The files are on the USER's
machine, next to you: read them with your own tools; the server never
sees them until you write.

## Where each kind of thing goes

The workspace has exactly three homes, and the kind of content
decides:

| Kind of content | Where it goes | How |
| --- | --- | --- |
| Facts about ONE store (margins, price floors, its SKU→category rows) | that store's notes — `stores/<store>/notes.md` | `workspace_file` append/edit |
| Know-how every store shares (platform rules, SOPs, supplier lists) | `knowledge/` | `workspace_file` |
| A repeatable procedure ("every Monday compare … and flag …") | a skill | `manage_skill` (see below) |
| Credentials — API keys, passwords, tokens | **never** into knowledge or skills | the Settings page that owns it (or its `manage_*` tool), only with the user's say-so |
| Content unrelated to the stores | nowhere | skip it and say so |

A row or fact whose store is not stated is **asked about**, never
guessed into a store — filing Store B's floor under Store A silently
poisons every later decision.

## Flow

**1. Read everything first.** Read every file in the folder before
proposing anything; classify by the table above.

**2. Propose the mapping, then ask once.** Show a short table —
file → destination → what lands there — including what you are NOT
taking (the credentials, the unrelated notes) and where those should
go instead. Write only after the user agrees:

"我整理好了：margins 和 A 店的 SKU 归 A 店笔记，B 店的两行归 B 店，
比价流程存成技能，api_keys.txt 不进知识库（放设置里），假期计划
不导入。可以吗？"

**3. Write through the tools.**

- Notes: `workspace_file` with `append` (adds to the end) or `edit`
  (replaces one passage). Never `write` over a store's existing notes
  — they carry what the store's agents have learned; wholesale
  replacement destroys that.
- A procedure: `manage_skill(action=create)` with a `SKILL.md` that
  has valid frontmatter (`name`, `description`) and concrete steps.
  A skill folder with scripts or templates on this machine goes in as
  an ARCHIVE (`begin_upload` → shell `curl` → `import`), never as
  inline files.
- Credentials: hand the value to the user and name the Settings page
  (or offer the matching `manage_*` tool) — with their go-ahead.

**4. Report what went where.** Verify each write (`workspace_file`
read, `manage_skill` get) and tell the user where to see it in the
web UI: the **知识库** (Workspace) page — 店铺知识 for each store's
notes, 我的知识 for shared know-how, 技能 → 我的技能 for the new
skill.

## Ask the user when

- Before the first write — the mapping confirmation (step 2), once,
  not once per file.
- An unattributed row (name the options; leave it out and report it
  if the user does not know either).
- Before moving any credential anywhere.

## Offer to do it for them when

The user points at material without saying what they want:
"这些我来整理就行——你只要告诉我文件夹在哪。" ("I can file these —
you only need to tell me where the folder is.")

## Getting the outcome

The writes are the outcome: report each destination path and what it
now contains, plus the one-line skill summary. Anything you skipped
is part of the answer too — "api_keys.txt 没有导入" is a result, not
an omission.

## If it fails

- `workspace_file` refuses paths outside `knowledge/`, `stores/` and
  the skills dir — that is the boundary of the workspace; do not look
  for a way around it.
- A same-name skill already exists: the import asks before replacing
  — confirm with the user, then re-call with overwrite only on their
  go-ahead.
- A store named in the material does not exist on the server: offer
  to create it (see [onboard-store.md](onboard-store.md)) or leave
  those rows out and say so.

## Example

User: "我桌面上 store-docs 文件夹里是我店铺的资料，帮我看一下加到
Vibe Seller 里"

1. Read `~/Desktop/store-docs/` — five files: `margins.md` (Store A's
   margin and a widget-006 price floor), `sku_categories.csv` (Store A
   rows, Store B rows, one row with no store), `weekly_price_check.md`
   (a Monday procedure), `api_keys.txt`, `holiday_plans.txt`.
2. Show the mapping table, name the skips, ask once. User: "可以".
3. `workspace_file(append)` into Store A's and Store B's `notes.md`;
   ask about the unattributed SKU (user: "那是 A 店的") → Store A.
   `manage_skill(create)` for the procedure. Tell the user to put the
   key in Settings; skip the holiday plans.
4. Reply: what landed where, and that the 知识库 page shows it.
