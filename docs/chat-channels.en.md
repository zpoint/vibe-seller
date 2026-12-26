---
description: Talk to Vibe Seller from WeCom, Feishu, DingTalk or Slack - connect a bot, link your account, then ask for tasks, progress, results and files in private and group chats.
---

# Use Vibe Seller from a chat app

Connect a bot and send it a sentence: it creates a task, reports progress, and
sends the result and files back to the same chat. Tasks still run on the
computer running Vibe Seller, so keep it on; no public address or domain is
needed.

Unlike [group bots](chat-bots.md), which only post notifications, this is a
two-way conversation.

## Pick your chat app

Only creating the bot differs:

- [WeCom](chat-wecom.md)
- [Feishu](chat-with-bot-feishu.md)
- [DingTalk](chat-dingtalk.md)
- [Slack](chat-channel-slack.md)

## Connect and link

1. An administrator opens **Settings → Remote Control**,
   clicks **Connect** on the app's row, pastes the credentials and clicks
   **Save and connect** until it shows **Connected**.
2. Each person clicks **Link my account** there and sends the code to the bot
   in a **private chat**.

Before connecting, there is one row per chat app:

![The chat bot list in Settings](images/chat_channels_list_en.png)

Once connected and linked, each row shows its state and the linked account:

![Connected bots with linked accounts](images/chat_channels_linked_en.png)

<details markdown="1"><summary><b>Codes and permissions</b></summary>

A code lasts 10 minutes. Anyone not linked only gets a hint on how to link. The
bot acts with the linked person's permissions; a deactivated user gets nothing.
Connecting a different bot unlinks everyone.

</details>

## How to use it

### A conversation from start to finish

Recorded in DingTalk with a Chinese interface; the other apps work
the same way. Stores and figures are made up.

![List stores, follow a task and get results and files in DingTalk](images/chat_dingtalk_demo.gif){ width="980" }

The messages, in order:

1. "List my stores"
2. "How much did acme-home sell today?"
3. "Where are you with it?"
4. "How much did acme-outdoor spend on ads?" (no period given:
   pick one with a button on the card)
5. "Send me acme-home's sales report for the last 7 days" (it arrives as a file)
6. "Also check whether acme-outdoor has any delisted products" (runs alongside
   the report)

### Private chat

Just send a message:

- "What did acme-home sell today?"
- "Export today's ad report and send it to me."
- Send a spreadsheet, then "Which product in it earned the most?"

### Group chat

Add the bot to the group and **@ it** every time:

- "@vibe-seller what did acme-home sell today?"
- "@vibe-seller how is it going?"

Only linked colleagues can make it work, and **everyone in the group sees the
replies and results**: ask about sensitive figures in private.

### Progress and results

<details markdown="1"><summary><b>How often does it report?</b></summary>

The first three times about 2 minutes apart, then every 5 minutes (a new task
starts over at 2). While you are chatting with it the report waits, and one
current report follows once you have been quiet for 2 minutes. Results,
failures and questions arrive at once.

</details>

<details markdown="1"><summary><b>Which tasks can I ask about? Schedules?</b></summary>

"How are my tasks?" lists your tasks on this bot (in a group, only those asked
for there). It tells you when one ends, fails or needs you, also when you ran
it again from the web page. You can create and trigger schedules from the chat,
but **their runs are not pushed to you**: ask when you want to see them.

</details>

<details markdown="1"><summary><b>Can it check something for me regularly?</b></summary>

Ask in the chat, e.g. "check this case every 10 minutes and tell me when they
reply". The bot sets up its own check in this conversation and only writes when
there is news; say "stop following" to end it. The check belongs to the chat's
AI profile: changing the profile or model, or saving the bot's credentials
again, stops it and tells you. It expires after 30 days.

</details>

## Answering questions and approving plans

When a task needs an answer the bot sends the question to the chat. Press a
button or just type.

<details markdown="1"><summary><b>How the buttons work</b></summary>

A single single-choice question appears as a card with buttons (a plan offers
「同意执行」 approve and 「我要修改」 change). Several questions, multiple choice
or long text come as a numbered list: reply with the number or in your own
words. Only the person whose task it is can press the buttons, and a card stops
working once used or once the question has been answered.

</details>

## Troubleshooting

<details markdown="1"><summary><b>"The chat limit is reached"</b></summary>

At most 10 chats are answered at once; send it again shortly. Task results and
progress are not affected.

</details>

<details markdown="1"><summary><b>State is Stopped, another program connected</b></summary>

Stop the other one (another Vibe Seller or program), then click **Reconnect**.

</details>

<details markdown="1"><summary><b>Credentials rejected</b></summary>

Copy them again from the chat app's developer console.

</details>

<details markdown="1"><summary><b>Stop using it</b></summary>

**Unlink** removes one account; **Remove** deletes the bot's credentials and
unlinks everyone.

</details>

## WhatsApp

Not supported. WhatsApp's official API only delivers messages to a public
address, so a Vibe Seller on your own computer cannot receive them.
