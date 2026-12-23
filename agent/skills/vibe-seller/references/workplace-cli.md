# Workplace CLIs: WeCom / Feishu / DingTalk / Google Workspace

When this applies: "写进企业微信文档" · "发到飞书" · "用钉钉排个会、
建个待办" · "put this in a WeCom doc" · "post to Feishu" — any job
that needs a platform's full abilities (documents, spreadsheets,
messages to people, calendars, tasks), not just pushing a line into a
group (that is a chat-bot webhook — see
[email-to-chat-digest.md](email-to-chat-digest.md)).

What you need first (from `get_started`): the platform's state —
installed, signed in, enabled. Tasks only see ENABLED platforms.
Installing, signing in, enabling and disabling are admin actions.

## Flow

**1. Check the platform.** `integration(action=status)` — or the
`workplace_clis` block of `get_started`. States: not installed →
installed but signed out → signed in but disabled → enabled.

**2. Install, if missing.** Offer first, then (with an admin token)
`integration(action=install, platform=…)`: downloads the vendor's current
release over the network path that reaches it; failures name the
addresses that were tried — relay them, the user decides about the
network.

**3. Sign in.** `integration(action=login, platform=…)` returns a
`needs_user_action` result: a QR image (`scan_qr`) or a URL
(`open_url`), an `ask_user` sentence to relay VERBATIM, and the
`then` call to make afterwards. Relay the sentence and show the QR /
URL — only the person can finish a sign-in.

- WeCom: the user scans with the WeCom app.
- Feishu: two steps (create an app once, then authorize); the
  `ask_user` text says which step is up.
- DingTalk: open the link, pick the organization, authorize; a DingTalk
  org admin may have to allow it first.
- Google Workspace (`gws`): its one-time setup (the sign-in key the
  person downloads from Google) is done on the Settings page by an
  admin; `integration(action=status)` shows whether it is still
  missing before login can start.

Then poll `integration(action=login_status, platform=…)` until
`succeeded`. When the browser that must finish the login is on another
computer, the view says so and `integration(action=paste, platform=…,
address=…)` relays the address it ended on.

**4. Enable.** Signing in with `enable_after` (the default) enables
the platform once it succeeds; otherwise `integration(action=enable)`.
From then on tasks use it — say in the task description what to write
or send, where: "整理成表格，写进一个新的企业微信文档，把链接发给我".

**5. Verify with a task.** `create_task` with such a description →
`wait_task` → the result carries the document or message link.

## Ask the user when

- Before install / login / enable / disable — admin actions on the
  machine, each changes what every task can reach.
- Every `needs_user_action` — relay the `ask_user` sentence as-is; the
  scan or the approval is the user's, never yours.

## Offer to do it for them when

The platform is not connected: "我可以帮你接上企业微信——你只需要
用企业微信 App 扫一下码。" ("I can connect WeCom for you — you only
need to scan the QR with the WeCom app.")

## Getting the outcome

The task's result names what was created or sent; links to documents
come back in the result. `task_files` if the run also produced files.

## If it fails

- Login expired (`integration(status)` shows it): re-login — admin
  action, new scan, same flow as step 3.
- The task stops on a missing permission: it names which permission
  and which platform admin can grant it — relay that; re-login cannot
  fix it.
- Install failed: the addresses tried are in the error; ask the user
  about the network rather than retrying in a loop (`unavailable` —
  back off).

## Example

User: "把这份周报写成企业微信文档发我"

1. `get_started` → wecom: not installed.
2. Offer (above). User: "好". `integration(install, platform=wecom)` →
   installed.
3. `integration(login, platform=wecom)` → relay the QR and the ask_user
   sentence. User scans. `integration(login_status)` → succeeded,
   enabled.
4. `create_task(description="把这份周报整理成表格，写进一个新的企业
   微信文档，把链接发给我", attachments=[report.csv])` → `wait_task`
   → relay the doc link.
