# Email → chat digest, on a schedule

When this applies: "每天早上 9 点把邮件整理一下发到企业微信群" ·
"每小时检查邮箱，重要的发到钉钉群" · "send a daily email summary to
our WeCom group".

What you need first (from `get_started`): an email account (and whether
sending is allowed), and somewhere to post — a chat-bot webhook (simple,
group-only) or an enabled workplace CLI (full platform use). Neither
needs a store; this job runs fine with no store attached.

## Flow

**1. Fill the gaps the user must own.** Name each missing piece; never
silently skip one.

- *Email missing.* Ask which mailbox (163 / QQ / Gmail are supported;
  Outlook is not). The user must paste an **authorization code**
  (授权码 / Gmail app password) — say what it is for before asking:
  "我需要一个邮箱授权码（不是登录密码），用来把邮箱接进来。"
  ("I need the mailbox's authorization code — not its password — to
  connect it.") Then `manage_email_account(action=create, …)` and
  `action=test`; a real provider error comes back verbatim — relay it.
  A store-specific mailbox should be linked to that store.
- *Group missing.* Two ways to post, offer the simple one first:
  a **chat-bot webhook** the user copies out of the group
  ("把群机器人的 Webhook 地址发我" / "send me the group bot's webhook
  URL") → `manage_chat_bot(action=create)` → `action=test`; or a
  **workplace CLI** (WeCom / Feishu / DingTalk) when the user wants
  documents, files to a group, or richer delivery — see
  [workplace-cli.md](workplace-cli.md). Only WeCom's bot can send
  files; the others take text/markdown.

**2. Dry-run once, without posting.** `create_task` with the digest
instruction limited to reading and classifying — which mailbox, how to
classify (e.g. 需要回复 / 供应商与平台通知 / 不用处理), and to return the
digest as the task result WITHOUT sending anything to the group. Follow
it with `wait_task`, show the digest to the user, and adjust until they
like it. The first thing that ever posts to the group is the schedule —
never a test the user has not agreed to.

**3. Make it a schedule.** `create_schedule` with the full instruction
as the description (it must stand alone — the fired task never sees
this conversation — and now it includes sending the digest to the
group), the cron from the user's words ("每天早上 9 点" →
`0 9 * * *`, their timezone), `paused: false`, auto mode (the default).
Confirm ONCE, restating what they are agreeing to — time, mailbox,
group, and what gets sent: "我准备建这个定时任务：每天 09:00 检查
{mailbox}，把摘要发到{运营群}。现在建吗？" ("I'm about to create this
schedule: every day at 09:00 it checks {mailbox} and posts the digest
to {group}. Create it now?")

Tell the user when it first runs. To see the first fire without
waiting: `run_schedule` → `wait_task` on the fired task.

## Ask the user when

- A credential is needed (authorization code, webhook URL) — say what
  it is for first.
- The single confirmation before creating the schedule (step 3), and
  before any later change to what it posts or where. Do not ask once
  per piece; the dry run and the confirmation carry the decisions.
- What counts as "important" is the user's line; ask rather than
  inventing a filter. Drafting-but-not-sending replies is the safe
  default; make the user's choice explicit in the description.

## Getting the outcome

`run_schedule` (or the first fire) → `wait_task` → the result says what
was read and sent; the group message itself is the ground truth the
user can see. Do not claim the group received anything the task result
does not say was sent.

## If it fails

- Mailbox test fails: the provider's real error names the cause (wrong
  code, service off) — relay it, fix, retest.
- Sending refused because the mailbox's allow-send switch is off: that
  switch is interactive-only; the user must flip it in the web UI.
- A workplace CLI expired: `integration(action=status)` shows it;
  re-login needs an admin and a scan (workplace-cli.md).
- Task says no new mail: mail syncs every 5 minutes; wait or say so.

## Example

User: "每天早上 9 点把邮件整理一下发到企业微信群"

1. `get_started` → no email account, no chat bot, WeCom CLI not
   installed.
2. Ask for the mailbox + code → `manage_email_account(create)` +
   `test` → ok. Ask for the group's webhook → `manage_chat_bot(create)`
   + `test` → ok (the test posts the connection line to the group —
   that much the user asked for by handing over the webhook).
3. `create_task(description="检查邮箱过去 24 小时的邮件，分成…只整理
   成摘要，先不要发群，把摘要作为结果给我")` → `wait_task` →
   completed → show the digest to the user.
4. One confirmation, then `create_schedule(title="每日邮箱摘要",
   schedule_type=cron, cron="0 9 * * *", …)` whose description is the
   same instruction plus sending the digest to the group.
5. Tell the user: first run tomorrow 09:00; offer `run_schedule` to
   verify now.
