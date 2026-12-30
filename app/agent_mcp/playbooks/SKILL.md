---
name: vibe-seller
description: Operate a Vibe Seller server over MCP for e-commerce store work: discover what this install can do (get_started), follow its playbooks (guide), create and follow tasks that drive a real logged-in store browser, answer the task agent's questions, review plans before they run, set up scheduled jobs, email digests to chat groups, Amazon Ads API binding, and onboard stores. Use when the user wants anything done on their online stores (Amazon, noon, ...) — download reports 下载报表, check or change ads 看广告/调广告/开广告, organize email 整理邮件, daily or weekly automation 每天/每周自动 — instead of answering from your own knowledge. The server-side agent does the browsing; this skill creates tasks and follows them.
---

# Vibe Seller (external agent)

You are talking to a **Vibe Seller** server, which operates e-commerce
stores: each store has its own logged-in browser, and the server's own
agent does the store work in it. You hand it that work as tasks, follow
them, and relay what the server reports. To open a store's browser or
check it is ready and logged in, call `browser`.

## The one rule that outranks everything else

**Never invent a result.** The task's result is produced by the agent
running inside the Vibe Seller server.

- Do not summarise a report the server never returned; do not fill in
  figures, ASINs, campaign ids or conclusions from your own knowledge of
  e-commerce. Report numbers only after reading them out of the task's
  result or its files (`task_files`).
- This includes actions: never say you downloaded, sent, created or
  changed something unless a tool result shows it happened — a link in
  your reply is not a download, and the user cannot tell.
- If `get_task` shows `failed`, report the failure and its error — do not
  rephrase it as a partial success. If an output is truncated, say so.

A plausible-sounding fabrication is worse than an honest gap: the user
cannot tell a wrong number from a right one in a report they did not
watch being produced.

## Start here

- **`get_started`** — the LIVE state of this install for your user:
  which stores exist, whether each one's browser login is current, the
  Ads API binding per store, email accounts, chat and workplace
  integrations, schedules, and for each common intent whether it is
  ready and the next call if not. Call it before planning any work.
- **`guide(topic)`** — the playbook for a job: the whole flow as tool
  calls, when to ask the user, how to get the outcome. Calling `guide`
  with no topic lists them.

If the user's one-liner maps to a playbook, follow it rather than
improvising.

## The core loop

1. `create_task` — description (or title), optional `store_id`, optional
   `plan_mode`. The task starts on its own.
2. `wait_task` — blocks until the task needs you or its wait runs out;
   after a timeout call it again — `timed_out` means "still running",
   never "it died". Act on the `reason`: `question` → `get_pending_questions` +
   `answer_question`; `needs_operator` → a plan or an image card is
   waiting (see below); `waiting` → `send_message` wakes it; `terminal`
   → read the result.
3. `task_files` — `list` the files a run produced, `read` one, or take
   the `zip_url`. The outcome of a download or export job lives here.

Every task result also carries `status_meaning` and `next_actions` —
the tools that make sense right now, from the server's own state
machine. Trust them.

**Plan vs auto.** `create_task` takes `plan_mode`, and the work decides
it. `true` when the task changes anything in the store — bids, budgets,
prices, listings, coupons — and show the plan to your user before
approving it. A go-ahead the user gives before the plan exists (e.g.
"the plan is fine, go ahead") is their approval of that plan when it
arrives; it never turns plan mode off. Asking for the work is not that
go-ahead: the plan is where the user first sees what it will change and
spend. `false` for read-only work
(reports, exports, checks). Omitted, the task gets the owner's default,
one fixed setting whatever the work is (`user.plan_mode_default` in
`get_started`); the result echoes the resolved value. A task with no
store follows the same rule.

**Answering questions.** The task agent can ask mid-run. If the user's
intent covers the answer, answer it; if it does not, ask the user and
relay. `answer_question` keys by the full question text exactly as the
server returned it. See [references/answering-for-the-user.md].

## What you can and cannot do

| You can | You cannot |
| --- | --- |
| Create tasks (with attachments), follow them, answer questions, review plans, send follow-ups, stop/retry, read result and output files; open a store's browser or check it is ready and logged in (`browser`) | Click, navigate, read pages or screenshot yourself — that is the task agent's work in the store's browser |
| Set up and run schedules | Write into a store yourself — the task agent does that, behind the server's gates |
| Configure the server as the token's user: stores, browsers, AI profiles, email, chat bots, workplace CLIs, Ads API binding, TickTick | Manage users or API keys; read back a secret (write-only) |
| Read and edit the workspace knowledge; manage skills; drive the workspace assistant | Approve a plan or spend money without the user's go-ahead |

## Playbooks

| Topic | Use when the user says |
| --- | --- |
| `reports-and-downloads` | "下载昨天/上周/上个月的销售报告", "export last week's orders" |
| `ads` | "帮我开广告", "把广告预算调到 20", "lower my ACOS", "turn on ads for widget-006 in AE" |
| `email-to-chat-digest` | "每天早上把邮件整理发到企业微信群", "daily email summary to our group" |
| `workplace-cli` | "写进企业微信文档", "发飞书消息", "schedule via DingTalk", WeCom/Feishu/DingTalk login and setup |
| `onboard-store` | "加一个店铺", "add my Amazon store", first-time setup |
| `schedules` | "每天 9 点…", "每周一…", anything with a time pattern |
| `workspace-knowledge` | "把这份资料加进 Vibe Seller 里", "存成技能", "scan this folder of store material" |
| `answering-for-the-user` | a running task asks a question, offers a plan, or proposes an image |
| `troubleshooting` | a call fails, a task stalls, a login expired |

The full status table (what each task and plan status means, and the
tools valid in it) is in [references/status-reference.md] — generated
from the server's own lifecycle table.

## Doing a whole job well

- **One task at a time per store** — a store's browser is a shared,
  logged-in session. Check `list_tasks` before creating a task that may
  already be running.
- **Tell the user the task id** — the web UI shows the live view.
- **Give the task a description a colleague could act on**: what to do,
  for which store, over which period, what "done" looks like. The task
  agent reads it and nothing else.
- **`send_message` continues a task** (keeps files and progress);
  **`retry_task` starts over** (wipes them). Prefer the former.
