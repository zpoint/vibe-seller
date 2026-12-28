---
description: Chat with a Vibe Seller bot in Feishu - create the agent app in one click, connect it, link your account, then ask in private or group chats.
---

# Chat with the bot in Feishu

The bot uses Feishu's long connection, so no public address or domain is
needed. For examples of what to say, see the
[overview](chat-channels.md#how-to-use-it).

## Step 1: create the app in one click (recommended)

1. Open the [Open Platform](https://open.feishu.cn/app) and click **Create** on
   the agent app banner at the top.

    ![The agent app banner](images/chat_feishu_banner_en.png)

2. Pick an avatar, enter a name and click **Create**.

    ![Create a Feishu app for your agent](images/chat_feishu_create_en.png){ width="360" }

3. Copy the **App ID** and **App Secret**.

    ![Copying the App ID and App Secret (Chinese interface)](images/chat_feishu_credentials_zh.png){ width="360" }

Permissions, long-connection events and the card callback are already set up;
the app is ready once created.

<details markdown="1"><summary><b>What is set up for you?</b></summary>

The bot capability; the **Message received** event and the **Card callback
communication** callback over the long connection; permissions to receive private
messages and group @-mentions, send messages, read messages and files, and send
cards.

The preset grants more than the bot uses (for example, document comments and
creating groups). If that matters, create the app manually as below.

![What the one-click creation sets up](images/chat_feishu_preset_en.png){ width="420" }

</details>

<details markdown="1"><summary><b>Create a custom app manually</b></summary>

You need an account that may create custom apps; publishing may need your
Feishu administrator's approval.

1. Open the [Open Platform](https://open.feishu.cn/app) and click **Create
   Custom App**.

    ![The Create Custom App button](images/chat_feishu_custom_en.png){ width="520" }

2. Add the **Bot** capability.

    ![Add features: Bot](images/chat_feishu_manual_bot_en.png){ width="600" }

3. Under **Permissions & Scopes**, enable:

    | Permission | What for |
    |---|---|
    | `im:message.p2p_msg:readonly` | Hear private messages |
    | `im:message.group_at_msg:readonly` | Hear group messages that @ it |
    | `im:message:send_as_bot` | Send messages |
    | `im:message:readonly` | Read messages (a quoted message in a group) |
    | `im:resource` | Download the files you send and upload result files |

    ![The five permissions, once enabled](images/chat_feishu_manual_scopes_en.png){ width="600" }

4. Create a version and publish it; its **availability** must include the
   people who will use it.

    ![Version Management & Release](images/chat_feishu_manual_publish_en.png){ width="600" }

5. Copy the **App ID** and **App Secret** from **Credentials & Basic Info**.
6. Do item 1 of step 2 below first: the long connection can only be saved once
   the app is connected.
7. Under **Events & Callbacks → Event Configuration** choose **Receive events
   through persistent connection** and add **Message received**
   (`im.message.receive_v1`).

    ![Event configuration: persistent connection, with Message received added](images/chat_feishu_manual_event_en.png){ width="600" }

8. On **Callback Configuration** choose the persistent connection and add
   **Card callback communication** (`card.action.trigger`).

    ![Callback configuration: persistent connection, with the card callback added](images/chat_feishu_manual_callback_en.png){ width="600" }

9. Publish a new version.

</details>

## Step 2: connect and link

1. In Vibe Seller open **Settings → Remote Control**,
   click **Connect** on the Feishu row, paste the App ID and App Secret and
   click **Save and connect** (administrators only).
2. Click **Link my account**, search for the app by name in Feishu and send it
   the code in a **private chat**.

The form that **Connect** opens:

![The Feishu connect form](images/chat_channels_form_feishu_en.png)

The code that **Link my account** shows (an example):

![Feishu connected, with a bind code](images/chat_channels_code_feishu_en.png)

Give Vibe Seller its own app; do not share it with another tool.

## Demo

A private chat with made-up stores (Chinese interface).

![A private chat in Feishu](images/chat_demo_zh.gif){ width="600" }

When you give no period for ad spend, pick one on the card:

![The card with period buttons](images/chat_feishu_demo_ask.png){ width="560" }

Results and report files come back to the same chat:

![The report file and the results](images/chat_feishu_demo_results.png){ width="560" }

## Group chat

Add the bot to the group (group settings → Bots → Add bot) and **@ it**.

![Bots in the group settings (Chinese interface)](images/chat_feishu_group_settings_zh.png){ width="300" }

![Search the app by name and add it](images/chat_feishu_group_add_zh.png){ width="520" }

![Asking for the store list in a group](images/chat_feishu_group_stores_zh.png){ width="560" }

![Asking for today's sales in a group](images/chat_feishu_group_sales_zh.png){ width="560" }

<details markdown="1"><summary><b>How do I send a file in a group?</b></summary>

A file sent to a group cannot carry an @: send the file, then **reply to that
file message** and @ the bot. This needs the sensitive permission
`im:message.group_msg`, which the one-click app does not include: enable it
under **Permissions & Scopes** and publish a new version. Without it, send the
file in a private chat.

</details>

Voice messages are not read: send text, or use Feishu's own speech-to-text.

## Troubleshooting

<details markdown="1"><summary><b>You cannot find the app, or it does not reply</b></summary>

Under **Version Management & Release** check that a version is published and
its availability includes you. In a group, @ the bot.

</details>

<details markdown="1"><summary><b>Buttons do nothing</b></summary>

Check that **Card callback communication** is under **Callback Configuration** and the
version is published. Replying in text still works.

</details>

<details markdown="1"><summary><b>It answers only some of the time</b></summary>

When several programs hold a long connection for one app, Feishu hands each
message to one of them at random.

</details>

<details markdown="1"><summary><b>Is there a file size limit?</b></summary>

The bot sends files up to 30 MB and receives files up to 100 MB.

</details>
