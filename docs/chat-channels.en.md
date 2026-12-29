---
description: Remote Control - use Vibe Seller from the chat app on your phone or computer. Connect a WeCom, Feishu, DingTalk or Slack bot, link your account, then create and follow tasks, see progress and get results and files back.
---

# Remote Control: use Vibe Seller from your chat app

Remote Control lets you direct Vibe Seller on your computer even when you
are away from it: send the bot a message in WeCom, Feishu, DingTalk or
Slack on your phone or computer, and it creates a task, tells you how it
is going, and sends the result and files back to the same chat when it
finishes. The computer running Vibe Seller must be on and online; no
public address or domain is needed.

## When to use it

- **Ask for a number or a file from outside**: ask how much the store
  sold today or for an ad report; the result and files come straight
  back to the chat.
- **A task is waiting for your answer**: press the button on the card or
  send a reply, and the task carries on.
- **No need to watch the web page**: it reports while a task runs, and
  tells you as soon as a task ends, fails or needs you.
- **Use it together in a group**: add the bot to the group and @-mention
  it; only people who linked their account can set it to work.

This is **Remote Control**: you talk to Vibe Seller's bot in your chat app to
create tasks and get their results. If you want the AI in a task to post
messages to a group or write documents, use [chat bots](chat-bots.md) or the
[office suite](workplace-cli.md). The [FAQ](#chat-integrations) compares all
three.

## Supported chat apps

Each chat app creates a bot in its own way. Open the page for the app you
want to use:

| Chat app | Page |
|---|---|
| WeCom | [WeCom](chat-wecom.md) |
| Feishu / Lark | [Feishu / Lark](chat-with-bot-feishu.md) |
| DingTalk | [DingTalk](chat-dingtalk.md) |
| Slack | [Slack](chat-channel-slack.md) |

Each page gives every step: creating the bot in the chat app, connecting
it in **Settings → Remote Control**, and linking your account — plus that
app's own limits (voice messages, file size, sending files in a group).

Before you start:

- An **administrator** of Vibe Seller connects the bot; each person who
  will use it needs their own Vibe Seller account.
- Keep the computer running Vibe Seller on and online.
- Connect one bot to one Vibe Seller installation only: the same bot
  connected to two installations gets its messages split between them
  at random.

### Codes and permissions {: #chat-codes-permissions }

- A code lasts 10 minutes. Anyone who has not linked only gets a hint on
  how to link.
- The bot acts with the linked person's identity and permissions; a
  user deactivated in Vibe Seller gets no replies or pushes.
- Entering a different bot (new credentials) unlinks everyone on that
  platform, so they need to link again.

## How to use it

### Say what you need in a private chat

Open a private chat with the bot and ask the way you would ask a
colleague, for example "How much did acme-home sell today?" or "Export
today's ad report and send it to me". You can also send a spreadsheet
first and then ask "Which product in it earned the most?".

![A reply from the bot in a private chat](images/chat_slack_works_en.png){ width="560" }

### When a task needs your choice, press a button or just reply

The question arrives in the chat: a single single-choice question appears
as a card with buttons (a plan offers 「同意执行」 approve and 「我要修改」
change). Several questions, multiple choice or long text come as a
numbered list: reply with the number or in your own words.

![A task question: pick an option with a button on the card](images/chat_slack_demo_ask_en.png){ width="560" }

### Progress and results come back to the same chat

While a task runs the bot reports progress on its own, and when it
finishes it sends the result and files back. You can also ask "How is it
going?" at any time.

![A finished task: the result and report files come back to the same chat](images/chat_slack_demo_results_en.png){ width="560" }

### In a group or channel

Add the bot and @-mention it in every message. Only people who linked
their account can set it to work; everyone in the group sees the replies
and results, so ask about sensitive figures in private. Being in a group is
for talking to it and @-mentioning it; to only post task results into a group,
use a [chat bot](chat-bots.md) (WeCom: [Chat bots: WeCom](chat-bots-wecom.md)).

![@-mentioning the bot in a channel](images/chat_slack_demo_channel_en.png){ width="560" }

## FAQ

<!-- include chat-integrations.en.md -->

<details markdown="1"><summary><b>Does it work with personal WeChat?</b></summary>

No. Remote Control connects only to WeCom, Feishu / Lark, DingTalk or
Slack; personal WeChat is not supported.

</details>

<details markdown="1"><summary><b>How often does it report?</b></summary>

The first three times about 2 minutes apart, then every 5 minutes (a new
task starts over at 2). While you are chatting with it the report waits,
and one current report follows once you have been quiet for 2 minutes.
Results, failures and questions arrive at once.

</details>

<details markdown="1"><summary><b>Which tasks can I ask about? Schedules?</b></summary>

Ask "How are my tasks?" and it lists your tasks on this bot (in a group,
only those asked for there). It tells you when a task ends, fails or
needs you, also when you ran it again on the web page. You can create
and trigger schedules from the chat, but **their runs are not pushed to
you**: ask when you want to see them.

</details>

<details markdown="1"><summary><b>How buttons and replies work</b></summary>

A single single-choice question appears as a card with buttons; several
questions, multiple choice or long text come as a numbered list. Only
the person whose task it is can press the buttons, and a card stops
working once used or once the question has been answered. Replying by
typing always works.

</details>

<details markdown="1"><summary><b>The bot says "That did not work, please send it again" or "The task failed"</b></summary>

- **"That did not work, please send it again."**: the chat assistant did
  not finish this turn (for example the model is temporarily
  unavailable); it is not a failed task. Send it again; if it keeps
  happening, check the model setup under **Settings → AI** (see
  [Configure AI models](llm-keys.md)).
- **"The task failed. …"**: the task itself failed; the reason follows
  on the next lines and this is not a connection problem. Details and
  retrying are on the task page in Vibe Seller.

</details>

<details markdown="1" id="chat-credentials-rejected"><summary><b>"The chat app did not accept these credentials"</b></summary>

1. Go back to the chat app's developer console and copy the credentials again as shown on the app's page, making sure no extra spaces are copied: [WeCom](chat-wecom.md) · [Feishu](chat-with-bot-feishu.md) · [DingTalk](chat-dingtalk.md) · [Slack](chat-channel-slack.md).
2. On the matching row of **Settings → Remote Control** click **Change**, paste the new credentials and click **Save and connect**.
3. Still failing: make sure the app still exists and was not deleted (if it was, create a new app and connect it), that it is published, and that the credentials belong to the bot that is enabled (on Slack, check the two tokens are not swapped).

</details>

<details markdown="1" id="chat-connection-limit"><summary><b>"The platform allows no more connections for this bot"</b></summary>

A bot can hold only so many simultaneous connections on its platform.
Stop the other programs using this bot (another Vibe Seller on another
computer, or another tool connected to the same bot), then click
**Reconnect** in **Settings → Remote Control**.

</details>

<details markdown="1" id="chat-bot-not-enabled"><summary><b>"The bot capability is not turned on for this app"</b></summary>

Turn on the bot capability for this app in the chat app's developer
console and publish a new version, then click **Reconnect** in
**Settings → Remote Control**. For Feishu, see [Feishu / Lark](chat-with-bot-feishu.md).

</details>

<details markdown="1" id="chat-replaced"><summary><b>State is Stopped, saying another program connected</b></summary>

A bot can be connected to one program at a time. Another program
(Vibe Seller on another computer, or another tool) connected with the
same bot, so this connection was dropped. Stop the other program, click
**Reconnect** in **Settings → Remote Control**, and keep only one
program on this bot from now on.

</details>

<details markdown="1" id="chat-socket-mode-off"><summary><b>"Socket Mode is off for this Slack app"</b></summary>

Find **Socket Mode** in the Slack app's settings and turn it on, then
click **Reconnect** in **Settings → Remote Control**. Creating the app as
shown on the [Slack page](chat-channel-slack.md) already enables Socket
Mode; if the settings were edited by hand, repeat the Slack page setup or
turn it on there.

</details>

<details markdown="1" id="chat-send-permission-denied"><summary><b>"The chat platform refused to let the bot send messages (a send permission is missing)"</b></summary>

The bot received your message and is working on it, but the chat platform
does not allow it to post replies, so nothing appears in the chat; the row
in **Settings → Remote Control** still reads **Connected** and shows this
message with **How to fix this**:

![The Connected row showing "The chat platform refused to let the bot send messages (a send permission is missing)" with How to fix this](images/chat_channels_send_permission_denied_en.png)

Add the send
permission for your chat app, then send the bot one more message: once a
reply gets through, the message on the row clears by itself.

- **Feishu**: add **Send messages as an app** (`im:message:send_as_bot`) under **Permissions & Scopes** in the Open Platform; publish a new version when the console asks for it.
- **DingTalk**: check that **企业内机器人发消息权限** (`qyapi_robot_sendmsg`) is granted under 「权限管理」.
- **WeCom**: check that the smart bot is enabled and allowed to send messages, then reconnect the bot.
- **Slack**: check that `chat:write` is granted under **OAuth & Permissions**, reinstall the app (**Install to Workspace**) after changing scopes, and save the new Bot Token in **Settings → Remote Control**.

Each platform's steps are on its page: [WeCom](chat-wecom.md) · [Feishu](chat-with-bot-feishu.md) · [DingTalk](chat-dingtalk.md) · [Slack](chat-channel-slack.md).

</details>

<details markdown="1" id="chat-network-unreachable"><summary><b>The state reads Reconnecting, saying the connection dropped</b></summary>

Vibe Seller cannot reach the chat app and is retrying automatically. Check in this order:

![The state reads Reconnecting and tells you to check the network and proxy](images/chat_channels_retrying_en.png)

1. Make sure the computer running Vibe Seller can get online (try opening any web page).
2. If you use a proxy or VPN (Clash, V2Ray and the like), make sure it is running and its node works, and that Vibe Seller goes through it; when the proxy stops or the node fails, the chat app cannot be reached.
3. If your network or the platform restricts outside access, try another network or check again later; once the network is back Vibe Seller reconnects on its own, with no need to connect it again.
4. If it stays on Reconnecting, restart Vibe Seller. If the row then reads Stopped with a message, follow that message.

</details>

<details markdown="1" id="chat-action-failed"><summary><b>Saving, linking or unlinking did not succeed</b></summary>

1. Make sure Vibe Seller is running and the network works, refresh the page and try again.
2. When saving credentials, make sure every field is filled and copied exactly from the platform console (no extra spaces).
3. If unlinking says the link cannot be found, refresh the page and look again — the person may already be unlinked, or changed it elsewhere.
4. Still failing: check the platform limits and notes on the chat app's page, or try again a little later.

</details>

<details markdown="1" id="chat-limit-reached"><summary><b>"The chat limit is reached"</b></summary>

At most 10 chats are handled at once; send your message again shortly.
Task results and progress are not affected.

</details>

<details markdown="1" id="chat-code-not-working"><summary><b>The bot says "Not linked yet…"</b></summary>

The chat account that sent the message is not linked to Vibe Seller yet.
Each person who wants to use it links once:

![The bot says the account is not linked yet (Feishu private chat example)](images/chat_feishu_not_linked_en.png)

1. Click **Link my account** on the chat app's row in **Settings → Remote Control** to get a code.
2. Send the code to the bot in a **private chat** in the chat app (valid for 10 minutes; sending it in a group does not link, and on Slack a code posted in a channel is voided at once).
3. After it confirms, the row shows the linked account and you can start sending requests.

Make sure it goes to this row's bot: with two bots in the same chat app, a code only works for the bot it came from.

</details>

<details markdown="1" id="chat-ai-profile-unusable"><summary><b>The bot says "API authentication failed. Check or replace your API key in Settings → AI" or another AI service error</b></summary>

This is the AI model being unusable, not a connection or task problem. The
bot sends the reason and the fix directly:

![The bot's answer when the AI key does not work (Feishu private chat example)](images/chat_feishu_ai_key_invalid_en.png)

- **API authentication failed / out of credit / cannot reach the service**: open **Settings → AI** and check the key, balance and service address in the default AI profile; then send the message again in the same chat — no need to link again. See [Configure AI models](llm-keys.md).
- **No AI configured yet**: add an AI provider in **Settings → AI** (DeepSeek for example) and make it the default.
- If a task fails on the web page too, the task page gives the same reason with a "How to fix this" link.

</details>

<details markdown="1" id="chat-no-reply"><summary><b>I sent a message and the bot did not reply</b></summary>

Check in this order:

1. Look at the row's state in **Settings → Remote Control** first:
    - Any state other than Connected: follow the message on that row (the entries above).
    - In a group, @-mention the bot in every message.
    - Your chat account is linked (the row shows it); if not, the bot sends the "Not linked yet" message above.
2. Check the app in the chat app's developer console (using a hand-created Feishu app as the example):
    - a new version is **published** and its availability includes the people using it;
    - the **Message received** event is subscribed and the long-connection mode is on;
    - the permissions needed to send messages are granted, and after changing permissions or events a new version was published;
    - the app was not deleted or disabled.
    - Each platform's exact place and its platform-specific situations are on its page: [WeCom](chat-wecom.md) · [Feishu](chat-with-bot-feishu.md) · [DingTalk](chat-dingtalk.md) · [Slack](chat-channel-slack.md).
3. Do not connect one app or bot to two programs at once (another Vibe Seller on another computer counts too): the platform hands each message to one at random, which shows up as answering only some of the time.
4. If it still does not reply, restart Vibe Seller and send the message again.</details>

<details markdown="1"><summary><b>I want to stop using it</b></summary>

**Unlink** removes one person's chat account; **Remove** deletes the
bot's credentials and unlinks everyone. Removing the bot does not delete
tasks already created in Vibe Seller.

</details>
