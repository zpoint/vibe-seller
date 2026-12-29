---
description: Remote Control in Feishu - chat with a Vibe Seller bot to create and follow tasks, see progress and get results and files. Create the agent app in one click, connect it, link your account, and the platform limits and known situations.
---

# Remote Control: Feishu

Chat with the Vibe Seller bot in Feishu: message it privately or
@-mention it in a group to have Vibe Seller create tasks, report progress
and send results and files back to the same chat.

This is **Remote Control**, a two-way conversation. To only post task
results one way into a group, a
[chat bot (Feishu)](chat-bots-feishu.md) is enough.

How connecting works in WeCom, DingTalk and Slack is on the
[overview](chat-channels.md).

How Remote Control, chat bots and the office-suite CLIs compare: see the
[comparison](chat-channels.md#chat-integrations).

## Step 1: create the Feishu app in one click (recommended)

1. Open the [Feishu Open Platform](https://open.feishu.cn/app) and click
   **立即创建** (Create now) on the agent app banner at the top.

    ![The Create agent app banner at the top of the page](images/chat_feishu_banner_en.png)

2. Pick an avatar, enter a name and click **立即创建** (Create now).

    ![Create a Feishu agent app](images/chat_feishu_create_en.png){ width="360" }

3. Under **Credentials & Basic Info** in the app, copy the **App ID** and
   **App Secret** for the next step in Vibe Seller (masked in the picture).

    ![The App ID and App Secret under Credentials & Basic Info](images/chat_feishu_credentials_en.png)

Permissions, long-connection events and the card callback are already set
up, so the app is ready once created. Give Vibe Seller its own app; do not
share it with another tool.

<details markdown="1"><summary><b>What does the one-click app set up?</b></summary>

One-click creation turns on the bot capability, subscribes the **Message
received** event and the **Card callback communication** callback, and
grants the permissions to receive private messages and group @-mentions,
send messages, read messages and files, and send cards. You can check them
in the Open Platform under **Permissions & Scopes** and **Events &
Callbacks**:

![What the one-click creation sets up](images/chat_feishu_preset_en.png){ width="420" }

The preset grants more than the bot uses (for example, document comments
and creating groups). To grant only what is used, create the app manually
as below.

</details>

<details markdown="1"><summary><b>Advanced: create a custom app by hand</b></summary>

You need an account that may create custom apps; publishing may need your
Feishu administrator's approval. Use this only when the one-click path is
not available or when you want to control the exact permissions.

1. Open the [Feishu Open Platform](https://open.feishu.cn/app) and click
   **Create Custom App**; enter the app name, description and icon and
   create it.

    ![Create Custom App](images/chat_feishu_custom_en.png){ width="520" }

2. Under **Add Features**, find **Bot** and click **Add**.

    ![Add features: Bot](images/chat_feishu_manual_bot_en.png){ width="600" }

3. Under **Permissions & Scopes**, enable these five permissions:

    | Permission | What for |
    |---|---|
    | `im:message.p2p_msg:readonly` | Hear private messages |
    | `im:message.group_at_msg:readonly` | Hear group messages that @ it |
    | `im:message:send_as_bot` | Send messages |
    | `im:message:readonly` | Read messages (a quoted message in a group) |
    | `im:resource` | Download the files you send and upload result files |

    ![The five permissions, once enabled](images/chat_feishu_manual_scopes_en.png){ width="600" }

4. Under **Version Management & Release**, click **Create Version**, enter
   the version number and description, pick who may use it under
   **Availability**, then save and publish.

    ![Version details: pick who may use the app under Availability](images/chat_feishu_manual_publish_en.png)

5. Under **Credentials & Basic Info**, copy the **App ID** and **App Secret**
   (masked in the picture).

    ![Copy the App ID and App Secret](images/chat_feishu_credentials_en.png)

6. First connect the app in **Step 2: connect it in Vibe Seller** below
   (the long connection below can only be saved once the app is
   connected), then go back to **Events & Callbacks → Event Configuration**,
   choose **Receive events through persistent connection** and add
   **Message received** (`im.message.receive_v1`).

    ![Event configuration: persistent connection, with Message received added](images/chat_feishu_manual_event_en.png){ width="600" }

7. Under **Callback Configuration**, choose the persistent connection and
   add **Card callback communication** (`card.action.trigger`).

    ![Callback configuration: persistent connection, with the card callback added](images/chat_feishu_manual_callback_en.png){ width="600" }

8. Go back to **Version Management & Release** and publish a new version.

    ![Publish a new version](images/chat_feishu_manual_publish_en.png){ width="600" }

</details>

## Step 2: connect it in Vibe Seller

1. An administrator opens **Settings → Remote Control** and clicks
   **Connect** on the Feishu row.

    ![Settings → Remote Control: Connect on the Feishu row](images/chat_channels_list_en.png)

2. Paste the App ID and App Secret and click **Save and connect**. When the
   state reads **Connected**, it is connected.

    ![The Feishu connect form: App ID and App Secret, then Save and connect](images/chat_channels_form_feishu_en.png)

## Step 3: link your account

1. In **Settings → Remote Control** click **Link my account** on the Feishu
   row to get a code that is valid for 10 minutes.

    ![The code shown after Link my account (an example)](images/chat_channels_code_feishu_en.png)

2. Search Feishu for the app's name, open a private chat with the bot and
   send it the code in a **private chat**. Once it answers "Linked", the
   row shows your chat account; an administrator can click the red
   **Unlink** button beside it to unlink someone.

    ![Sending the code in a private chat and getting the Linked reply](images/chat_feishu_linked_en.png)

Code lifetime and permissions are on the [overview](chat-channels.md#chat-codes-permissions).

## Step 4: check it works and start using it

### Check it works: message the bot privately in Feishu with "hello" or "list my stores"

A reply means connecting and linking both worked.

![A reply from the bot in a Feishu private chat](images/chat_feishu_works_en.png)

### When a task needs your choice, press a button or just reply

For example, when an ad-spend question has no period, the bot sends the
options as buttons on a card; click one, or type a number or your own
reply.

![A task question: pick an option with a button on the card](images/chat_feishu_demo_ask_en.png){ width="560" }

### Progress and results come back to the same chat

While a task runs the bot reports progress on its own, and when it
finishes it sends the result and report files back. You can also ask
"How is it going?" at any time.

![The result and report files come back to the same chat](images/chat_feishu_demo_results_en.png){ width="560" }

### In a group: add the bot to the group and @-mention it in every message

In Feishu group settings open **Bots → Add bot**, search for the app's
name and add it. Only people who linked their account can set it to work;
everyone in the group sees the replies and results, so ask about
sensitive figures in private. Being in a group is for talking to it and
@-mentioning it; to only post task results into a Feishu group, use a
[chat bot](chat-bots-feishu.md).

![The Bots section of a group with the vibe-seller bot in it](images/chat_feishu_group_settings_en.png){ width="300" }

![Group settings → Bots → Add bot: search for vibe-seller and add it](images/chat_feishu_group_add_en.png){ width="520" }

![Asking the bot in a group and getting a reply there](images/chat_feishu_group_works_en.png){ width="560" }

<details markdown="1"><summary><b>Buttons do nothing?</b></summary>

Check that **Card callback communication** is added under **Callback
Configuration** and a new version is published. Replying by typing still
works.

</details>

## When the bot stays silent

The row in **Settings → Remote Control** can still read **Connected** while
the bot does not answer. These three causes were reproduced on the Feishu
test app:

<details markdown="1"><summary><b>The "Message received" event is switched off</b></summary>

Without the event, Feishu does not deliver your message to Vibe Seller at
all: the chat shows only your message, with no reply.

![The message was sent, but no reply arrived](images/chat_feishu_event_off_en.png)

1. Open the app's **Events & Callbacks → Event Configuration** and check
   that **Message received** (`im.message.receive_v1`) is in the event
   list.
2. If it is missing, click **Add Events**, search `im.message.receive_v1`,
   select **Message received** and click **Add**.

    ![Add Events: searching for im.message.receive_v1 and selecting Message received](images/chat_feishu_fix_add_event_en.png)

3. Publish the change: **Version Management & Release → Create Version**,
   enter the version number and update notes, click **Save**, then
   **Publish**. The console must read "The current changes have been
   published".
4. Send the message again in Feishu; the bot replies.

</details>

<details markdown="1"><summary><b>The "Send messages as an app" permission is removed</b></summary>

Vibe Seller receives your message and runs the turn, but Feishu refuses to
send the answer (API error `im:message:send_as_bot` / `99991672`). The chat
again shows only your message, and the row in **Settings → Remote Control**
still reads **Connected** but now shows "The chat platform refused to let
the bot send messages (a send permission is missing)" with **How to fix
this**; the message clears once a later reply gets through:

![The message was sent, and no reply arrived because sending is not allowed](images/chat_feishu_permission_off_en.png)

1. Open **Permissions & Scopes** and make sure **Send messages as an app**
   (`im:message:send_as_bot`) is in the scope list.
2. If it is missing, click **Add permission scopes to app**, search
   `im:message:send_as_bot`, tick the row and click **Add Scopes**.

    ![Add permission scopes: searching for im:message:send_as_bot with the row selected](images/chat_feishu_fix_add_scope_en.png)

3. Send the message again; the bot replies.

</details>

<details markdown="1"><summary><b>The bot was not added to the group</b></summary>

In a group without the bot, there is nothing to answer: the message is
posted and nobody replies. In the group's **Bots** settings the list is
empty:

![Group Bots settings with no bot in the group](images/chat_feishu_group_bots_empty_en.png)

![A group message with no bot in the group gets no reply](images/chat_feishu_group_no_bot_en.png)

1. Open the group's settings and add the bot under **Bots** (in the Feishu
   desktop client: group settings → Bots → Add bot; in the web client open
   the group's **Bots** panel to check the bot is listed).
2. Once the bot is in the group, **@-mention** it in every message.
3. In a group message that @-mentions the bot, it replies in the group.

</details>

## Platform limits

- **Sending files in a group**: a file sent to a group cannot carry an @:
  send the file, then **reply to that file message** and @ the bot. This
  needs the sensitive permission `im:message.group_msg`, which the
  one-click app does not include: enable it under **Permissions & Scopes**
  and publish a new version; without it, send the file in a private chat.
- **Voice messages**: Feishu voice messages are not read directly: send
  text, or use Feishu's own speech-to-text first.
- **File size**: a file sent to the bot can be at most 100 MB; a file the
  bot sends can be at most 30 MB. Compress or split it and send again.
