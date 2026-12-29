---
description: Remote Control in WeCom - chat with a Vibe Seller bot to create and follow tasks, see progress and get results and files. Create a smart bot, connect it, link your account, and the platform limits.
---

# Remote Control: WeCom

Chat with the Vibe Seller bot in WeCom: message it privately or @-mention
it in a group to have Vibe Seller create tasks, report progress and send
results and files back to the same chat.

This is **Remote Control**, a two-way conversation. To only post task
results one way into a group, a
[chat bot (WeCom)](chat-bots-wecom.md) is enough.

The screenshots show the WeCom desktop client in English. Creating a bot in
the other chat apps is on each app's page; see the [overview](chat-channels.md).

How Remote Control, chat bots and the office-suite CLIs compare: see the
[comparison](chat-channels.md#chat-integrations).

## Step 1: create a smart bot in WeCom

1. In the WeCom desktop client open **Smart Robot** (智能机器人) → **Create a smart
   robot** (创建机器人) in the left bar. The default is **Normal mode** (普通模式);
   choose **API mode**.

    ![Create a smart bot: choose API mode](images/chat_wecom_create_en.png)

2. Set the connection to **Use a long connection**, click **Click to access**
   to get the Secret, and fill in **Name** and **Introduction** —
   both are required. You can use `在聊天里管理 Vibe Seller 任务` as the
   introduction. Before saving, copy the **Bot ID** and **Secret** for the
   next step.

    ![Long connection and the Secret: copy the Bot ID and Secret](images/chat_wecom_longconn_en.png)

## Step 2: connect it in Vibe Seller

1. An administrator opens **Settings → Remote Control** and clicks
   **Connect** on the WeCom row.

    ![Settings → Remote Control: Connect on the WeCom row](images/chat_channels_list_en.png)

2. Paste the Bot ID and Secret you copied and click **Save and connect**.
   When the state reads **Connected**, it is connected.

    ![The WeCom connect form: Bot ID and Secret, then Save and connect](images/chat_channels_form_wecom_en.png)

## Step 3: link your account

Each person who will use the bot does this once:

1. In **Settings → Remote Control** click **Link my account** on the WeCom
   row to get a code that is valid for 10 minutes.

    ![The code shown after Link my account (an example)](images/chat_channels_code_wecom_en.png)

2. In WeCom open 「通讯录 → 智能机器人」 (Contacts → Smart bots), pick the
   bot and click 「发消息」 (Send message).

    ![The smart bot in Contacts: pick it and click Send message](images/chat_wecom_contacts_en.png)

3. Send the code to the bot in a **private chat**. Once it confirms the
   link, the row shows your chat account; an administrator can click the
   red **Unlink** button beside it to unlink someone.

    ![Sending the code in a WeCom private chat and getting the Linked reply](images/chat_wecom_linked_en.png)

    ![Linked: the row shows the chat account and Unlink](images/chat_channels_linked_wecom_en.png)

Code lifetime and permissions are on the [overview](chat-channels.md#chat-codes-permissions).

## Step 4: check it works and start using it

### Check it works: message the bot privately in WeCom with "hello" or "list my stores"

A reply means connecting and linking both worked.

![A reply from the bot in a WeCom private chat](images/chat_wecom_works_en.png){ width="560" }

### When a task needs your choice, press a button or just reply

For example, when an ad-spend question has no period, the bot sends the
options as buttons on a card; click one, or type a number or your own
reply.

![A task question answered on the card (Selected: Last 7 days)](images/chat_wecom_demo_ask_en.png){ width="560" }

### Progress and results come back to the same chat

While a task runs the bot reports progress on its own, and when it
finishes it sends the result and report files back. You can also ask
"How is it going?" at any time.

![The result and report files come back to the same chat](images/chat_wecom_demo_results_en.png){ width="560" }

### In a group: add the bot to the group and @-mention it in every message

On the bot's page click 「添加到群聊」 (Add to group). Only people who
linked their account can set it to work; everyone in the group sees the
replies and results, so ask about sensitive figures in private. Being in a
group is for talking to it and @-mentioning it; to only post task results
into a WeCom group, use a [chat bot](chat-bots-wecom.md).

![@-mentioning the bot in a group](images/chat_wecom_demo_group_en.png){ width="480" }

## Platform limits

- **Voice messages**: a voice message in a private chat uses WeCom's own
  transcript (private chats only); when there is none, the bot asks for
  text or another voice message.
- **File size**: a file sent to the bot can be at most 100 MB; a file the
  bot sends can be at most 20 MB. Compress or split it and send again.
- **No files in a group**: WeCom does not deliver group files to a bot.
  Send the file in a private chat instead.
- **Creating a bot**: a WeCom administrator needs to allow creating smart
  bots in the admin console. Without that permission, ask an
  administrator to create the bot and give you its Bot ID and Secret to
  enter in **Settings → Remote Control**.
