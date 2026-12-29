<details markdown="1" id="chat-integrations"><summary><b>Which chat integration do I need?</b></summary>

Vibe Seller has three settings that involve chat apps, and they do different jobs. Pick by what you want to do; **first ask who uses it**:

- **[Remote Control](chat-channels.md): you use it.** You message Vibe Seller's bot in WeCom, Feishu, DingTalk or Slack like you would message a colleague: it creates tasks, checks progress and sends results, and it answers you and asks you questions. The one chatting is **you**.
- **[Chat bots](chat-bots.md): the AI in a task uses them.** When a task runs, the AI in it posts the conclusion or report to the group you picked. You are not in that conversation, and you cannot give Vibe Seller commands through it.
- **[Office suite (WeCom / Feishu / DingTalk)](workplace-cli.md): the AI in a task uses it.** Once connected, the AI in a task can write documents, build sheets, send messages, schedule events and create to-dos like a person would. It is not a way for you to give Vibe Seller commands either.

**In one line**: to direct Vibe Seller yourself from a chat app, set up **Remote Control**; to have the AI in a task post results or write documents, set up **Chat bots** or the **office suite**.

| | Remote Control | Chat bots | Office suite (WeCom / Feishu / DingTalk) |
|---|---|---|---|
| Who uses it | **You** (a person) | **The AI in a task** | **The AI in a task** |
| What for | You give Vibe Seller instructions from the chat app on your phone or computer: create tasks, answer questions, see progress, get results and files | The AI in a task posts results, reports and alerts into the group | The AI in a task writes docs and sheets, sends messages, schedules events, creates to-dos |
| Two-way conversation? | Yes: you send, it replies; it also tells you about progress | No: posts only, cannot read group messages | No: you are not in that conversation, and it cannot carry commands to Vibe Seller |
| Typical use | Away from the computer, ask today's sales or request an ad report from your phone | After a task finishes, have the AI post the conclusion to the ops group | Have the AI put the data into a document and send you the link |
| Where to set it up | Settings → Remote Control | Settings → Integrations → Chat bots | Settings → Integrations → WeCom / Feishu / DingTalk |
| How to connect | Create a bot in each chat app, then connect it in Settings → Remote Control: [WeCom](chat-wecom.md) · [Feishu / Lark](chat-with-bot-feishu.md) · [DingTalk](chat-dingtalk.md) · [Slack](chat-channel-slack.md) | Add a bot to the group and paste its webhook URL: [Chat bots overview](chat-bots.md) | Click **Connect** and sign in under Settings → Integrations: [WeCom / Feishu / DingTalk](workplace-cli.md) |
| Authorization validity | Does not expire | Does not expire | **Expires; an admin has to authorize or sign in again** (the highest permissions): WeCom **7 days** (does not auto-renew); Feishu and DingTalk auto-renew but need a new sign-in after a long idle period (Feishu about **7 days**, DingTalk about **30 days**); Feishu also needs re-authorizing after **365 days** |

</details>
