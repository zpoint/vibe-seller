<details markdown="1" id="chat-integrations"><summary><b>Which chat integration do I need?</b></summary>

Vibe Seller has three settings that involve chat apps, and they do different
jobs. Pick by what you want to do:

**First, the direction: Remote Control is you → Vibe Seller** — you give
Vibe Seller commands from the chat; **chat bots and the office-suite CLIs
are Vibe Seller's task AI → outward** — only the AI in a task sends through
them or reads and writes the office suite, and nobody can send commands
into Vibe Seller through them.

| | Remote Control | Chat bots | Office suite (WeCom / Feishu / DingTalk) |
|---|---|---|---|
| Direction | **You → Vibe Seller**: you direct Vibe Seller from the chat | **Vibe Seller's AI → group**: outbound messages only | **Vibe Seller's AI → office suite**: the task AI sends messages and reads/writes docs and sheets; nobody can send commands into Vibe Seller through it |
| Typical use | Away from the computer, direct Vibe Seller from your phone or chat app | Post the result of a task into the ops group automatically | Have the AI put data into a document and send it to you |
| What it does | A two-way conversation: create and follow tasks from chat, answer questions, get results and files back | Sends only: posts task results, reports and alerts into a group; no conversation and it cannot read group messages | Lets the AI read and write the office suite: docs and sheets, messages, calendar, to-dos |
| Where to set it up | Settings → Remote Control | Settings → Integrations → Chat bots | Settings → Integrations → WeCom / Feishu / DingTalk |
| How to connect | Create a bot in each chat app, then connect it in Settings → Remote Control: [WeCom](chat-wecom.md) · [Feishu / Lark](chat-with-bot-feishu.md) · [DingTalk](chat-dingtalk.md) · [Slack](chat-channel-slack.md) | Add a bot to the group and paste its webhook URL: [Chat bots overview](chat-bots.md) | Click **Connect** and sign in under Settings → Integrations: [WeCom / Feishu / DingTalk](workplace-cli.md) |
| Authorization validity | Does not expire | Does not expire | **Expires; an admin has to authorize or sign in again** (the highest permissions): WeCom **7 days** (does not auto-renew); Feishu and DingTalk auto-renew but need a new sign-in after a long idle period (Feishu about **7 days**, DingTalk about **30 days**); Feishu also needs re-authorizing after **365 days** |

</details>
