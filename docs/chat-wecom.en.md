---
description: Chat with a Vibe Seller bot in WeCom - create a smart bot with a long connection, connect it, link your account, then ask in private or group chats.
---

# Chat with the bot in WeCom

The screenshots show the WeCom desktop client (Chinese). The bot uses a long
connection, so no public address or domain is needed. For examples of what to
say, see the [overview](chat-channels.md#how-to-use-it).

## Step 1: create a smart bot

In the left bar open 「智能机器人」 (smart bots) → 「创建机器人」 (create). The
default is normal mode; choose **API mode**.

![Create a smart bot](images/chat_wecom_create.png)

## Step 2: long connection, Bot ID and Secret

- Connection: **使用长连接** (long connection).
- Click 「点击获取」 to get the Secret.
- **Name and description are both required.** A description you can paste:
  `Manage Vibe Seller tasks from chat`

![Long connection and secret](images/chat_wecom_longconn.png)

Copy the **Bot ID** and **Secret**, then save.

## Step 3: connect it in Vibe Seller

Open **Settings → Remote Control**, click **Connect** on
the WeCom row, paste both values and click **Save and connect**. The state turns
to **Connected** (administrators only).

The form that **Connect** opens:

![The WeCom connect form](images/chat_channels_form_wecom_en.png)

## Step 4: link your account

Each person who will use the bot does this once:

1. In Vibe Seller click **Link my account** to get a code.
2. In WeCom open 「通讯录 → 智能机器人」, pick the bot, click 「发消息」 and send
   it the code.

The code that **Link my account** shows (an example):

![WeCom connected, with a bind code](images/chat_channels_code_wecom_en.png)

![The bot in contacts](images/chat_wecom_contacts.png)

Code lifetime and permissions: see the [overview](chat-channels.md#connect-and-link).

Voice messages use WeCom's own speech-to-text transcript (private chat only); if there is none, the bot asks you to type instead.

## Demo

A private chat with made-up stores (Chinese interface): 列一下店铺 (list my
stores), today's sales and how far it is, ad spend (the bot sends a card with
period buttons), the sales report as a file, and delisted products.

![A private chat in WeCom](images/chat_wecom_demo.gif){ width="560" }

When the ad spend question has no period, pick one on the card:

![The card with period buttons](images/chat_wecom_demo_ask.png){ width="560" }

Results and report files come back to the same chat:

![The report file and the results](images/chat_wecom_demo_results.png){ width="560" }

## Group chat

Add the bot to a group (「添加到群聊」 on the bot's page) and **@ it**.

![In a group, @ the bot](images/chat_wecom_demo_group.png){ width="480" }

<details markdown="1"><summary><b>How do I send a file in a group?</b></summary>

You cannot: WeCom does not deliver group files to a bot. Send it in private.

</details>
