# Workspace knowledge: filing a folder of store material

When this applies: "把这些运营资料加到 Vibe Seller 里" · "我整理了
一份店铺的资料，你帮我放进去" · "把这个流程存成技能" · "scan this
folder of store material and add it to Vibe Seller" · "turn this
procedure into a skill".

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
taking (the credentials, the unrelated files) and where those should
go instead. Anything whose store is not stated goes in the SAME
question, as a row of its own ("这份没写是哪家店的，归谁？"), not as a
follow-up after writing starts. Write only after the user agrees:

"我整理好了：供应商通讯录放通用知识，退货流程存成技能，促销日历
归 B 店笔记，还有一条没写店铺名的备注不知道归谁；.env 里的令牌
不进知识库（放设置里），发票扫描件用不上就不导了。可以吗？"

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
- Credentials: name the FILE that held one and where it belongs (the
  Settings page, or its `manage_*` tool), and offer to set it with
  the user's go-ahead. Never repeat the value back in the chat, and
  never write it into the workspace.

**4. Report what went where.** Verify each write (`workspace_file`
read, `manage_skill` get) and tell the user where to see it in the
web UI: the **知识库** (Workspace) page — 店铺知识 for each store's
notes, 我的知识 for shared know-how, 技能 → 我的技能 for the new
skill.

## Ask the user when

- Before the first write — the mapping confirmation (step 2), once,
  not once per file. Unattributed rows are part of that one question.
- Before moving any credential anywhere.

## Offer to do it for them when

The user points at material without saying what they want:
"这些我来整理就行——你只要告诉我文件夹在哪。" ("I can file these —
you only need to tell me where the folder is.")

## Getting the outcome

The writes are the outcome: report each destination path and what it
now contains, plus the one-line skill summary. Anything you skipped
is part of the answer too — "凭据文件没有导入" is a result, not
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

User: "我桌面上的「运营资料」文件夹帮我整理进 Vibe Seller"

1. Read the folder — six files: `suppliers.xlsx` (a supplier contact
   sheet every store orders through), `returns-sop.md` (how to
   handle a buyer return, step by step), `store-b-promo.md` (Store
   B's promo calendar), `unchecked-note.md` ("新品上架前先过一遍
   合规检查", no store named), `invoice-mar.pdf` (a scanned invoice),
   `.env` (a vendor API token).
2. One mapping question: suppliers → 我的知识; returns SOP → a
   skill; promo calendar → Store B's notes; the unchecked note —
   which store?; the token → Settings, not the workspace; the
   invoice → not imported. User: "可以，那条备注也是 B 店的".
3. `workspace_file(append)` into 我的知识 and Store B's `notes.md`;
   `manage_skill(create)` for the returns SOP. Tell the user the
   token belongs on the vendor-integration Settings page — offer to
   set it, never echo it.
4. Reply: what landed where, and that the 知识库 page shows it.
