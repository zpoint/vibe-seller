---
description: Remote Control in Slack - chat with a Vibe Seller bot to create and follow tasks, see progress and get results and files. Create a Slack app, connect it, link your account, and the platform limits.
---

# Remote Control: Slack

Chat with the Vibe Seller bot in Slack: message it privately or
@-mention it in a channel to have Vibe Seller create tasks, report
progress and send results and files back to the same conversation.

This is **Remote Control**, a two-way conversation. To only post task
results one way into a channel, the simpler
[chat bot (Slack)](chat-bots-slack.md) is enough.

How connecting works in WeCom, Feishu and DingTalk is on the
[overview](chat-channels.md).

How Remote Control, chat bots and the office-suite CLIs compare: see the
[comparison](chat-channels.md#chat-integrations).

## Step 1: create the Slack app

1. Open [api.slack.com/apps](https://api.slack.com/apps) and click
   **Create an App**.

    ![The Your Apps page: click Create an App](images/chat_slack_create.png)

2. In the **Create new app** dialog, under From scratch pick **Paste a
   manifest** and click **Continue**.

    ![Create new app: pick Paste a manifest and click Continue](images/chat_slack_create_new.png)

3. The editor opens on JSON: switch to the **YAML** tab, replace the
   content with the text below, pick your workspace and click **Next**;
   then click **Create** on the review page.

```yaml
display_information:
  name: vibe-seller
features:
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
  bot_user:
    display_name: vibe-seller
    always_online: true
oauth_config:
  scopes:
    bot:
      - app_mentions:read
      - chat:write
      - files:read
      - files:write
      - im:history
settings:
  interactivity:
    is_enabled: true
  event_subscriptions:
    bot_events:
      - app_mention
      - message.im
  socket_mode_enabled: true
  token_rotation_enabled: false
```

![The manifest pasted in the YAML tab, with Next highlighted](images/chat_slack_manifest.png)

![The review page: click Create on the bottom right](images/chat_slack_review.png)

<details markdown="1"><summary><b>Red errors and Next stays grey</b></summary>

The pasted text is incomplete or was changed, for example
`socket_mode_enabled` set to `false`. Copy the whole block again.

![Errors when socket_mode_enabled is false](images/chat_slack_manifest_error.png)

</details>

## Step 2: copy the two tokens

1. Under **Basic Information → App-Level Tokens → Generate Token and
   Scopes**, give it a name, **Add Scope** `connections:write` and click
   **Generate**.

    ![Generating the app-level token](images/chat_slack_app_token.png)

2. Click **Copy** to copy the **App-Level Token** that starts with `xapp-`.

    ![Copying the app-level token](images/chat_slack_app_token_copy.png)

3. Open **Install App**, click **Install to …**, then click **Allow** on
   the Slack authorization page.

    ![The Install App page: click Install to your workspace](images/chat_slack_install.png)

    ![The Slack authorization page: click Allow](images/chat_slack_oauth_allow.png)

4. Back on the **Install App** page, copy the **Bot User OAuth Token** that
   starts with `xoxb-`.

    ![Copying the bot token](images/chat_slack_bot_token.png)

## Step 3: connect it in Vibe Seller

1. An administrator opens **Settings → Remote Control** and clicks
   **Connect** on the Slack row.

    ![Settings → Remote Control: Connect on the Slack row](images/chat_channels_list_en.png)

2. Paste the two tokens and click **Save and connect**. Wait until the
   state reads **Connected**.

    ![The Slack connect form: two tokens, then Save and connect](images/chat_channels_form_slack_en.png)

## Step 4: link your account

1. In **Settings → Remote Control** click **Link my account** on the Slack
   row to get a code that starts with `VS-` and is valid for 10 minutes.

    ![The code shown after Link my account (an example)](images/chat_channels_code_slack_en.png)

2. Open the bot under **Apps** in Slack and send it the code in a **private
   chat**; wait for it to answer "Linked". A code posted in a channel is
   voided at once. Once linked, the row shows your chat account; an
   administrator can click the red **Unlink** button beside it to unlink
   someone.

    ![Sending the code in a Slack private chat and getting the Linked reply](images/chat_slack_linked_en.png)

Code lifetime and permissions are on the [overview](chat-channels.md#chat-codes-permissions).

## Step 5: check it works and start using it

### Check it works: open the bot under Apps in Slack and message it privately with "hello" or "list my stores"

A reply means connecting and linking both worked.

![A reply from the bot in a Slack private chat](images/chat_slack_works_en.png){ width="560" }

### When a task needs your choice, press a button or just reply

For example, when an ad-spend question has no period, the bot sends the
options as buttons on a card; click one, or type a number or your own
reply.

![A task question: pick an option with a button on the card](images/chat_slack_demo_ask_en.png){ width="560" }

### Progress and results come back to the same chat

While a task runs the bot reports progress on its own, and when it
finishes it sends the result and report files back. You can also ask
"How is it going?" at any time. A file sent with no text makes the bot
ask what to do with it.

![The result and report files come back to the same chat](images/chat_slack_demo_results_en.png){ width="560" }

### In a channel: run `/invite @vibe-seller` first, then @-mention it in every message

The bot replies in the message's thread; only people who linked their
account are answered, and everyone in the channel sees the reply, so ask
about sensitive figures in private. To send a file, attach it to the same
message that mentions the bot. Being in a channel is for talking to it and
@-mentioning it; to only post task results into a Slack channel, use a
[chat bot](chat-bots-slack.md).

![@-mentioning the bot in a channel](images/chat_slack_demo_channel_en.png){ width="560" }

![The reply in the thread](images/chat_slack_demo_thread_en.png){ width="300" }

## Platform limits

- **Voice messages**: Slack voice messages are not read directly: send
  text, or use Slack's own speech-to-text first.
- **File size**: a file sent to the bot can be at most 100 MB; compress or
  split larger files and send again.
