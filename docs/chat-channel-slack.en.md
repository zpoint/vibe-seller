---
description: DM the bot or @mention it in a Slack channel to have Vibe Seller create tasks, report progress, send results and exchange files. Slack app (Socket Mode) setup.
---

# Chat with Vibe Seller in Slack

DM the bot, or @mention it in a channel: it creates tasks, tells you how
they are going, and sends results and files back. No public address is
needed (Socket Mode: Vibe Seller connects out to Slack).

Only want results posted into a channel? The
[webhook chat bot](chat-bots-slack.md) is simpler.

## 1. Create the Slack app

1. Open [api.slack.com/apps](https://api.slack.com/apps) and click
    **Create an App**.
2. In **Create new app**, under From scratch pick **Paste a manifest**,
    then **Continue**.

    ![Create new app dialog with Paste a manifest](images/chat_slack_create.png)

3. The editor opens on JSON: switch to the **YAML** tab, replace the
    content with the text below, pick your workspace, click **Next**, then
    **Create**.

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

![The manifest pasted in the YAML tab](images/chat_slack_manifest.png)

<details markdown="1"><summary>Red errors and Next stays grey</summary>

The pasted text is incomplete or was changed, for example
`socket_mode_enabled` set to `false`. Copy the whole block again.

![Errors when socket_mode_enabled is false](images/chat_slack_manifest_error.png)

</details>

## 2. Copy the two tokens

1. **Basic Information → App-Level Tokens → Generate Token and Scopes**:
    give it a name, **Add Scope** `connections:write`, click **Generate**.

    ![Generating the app-level token](images/chat_slack_app_token.png)

2. **Copy** the **App-Level Token** (`xapp-`).

    ![Copying the app-level token](images/chat_slack_app_token_copy.png)

3. Open **Install App**, click **Install to (your workspace name)**, then
    **Allow**.

    ![The Install App page](images/chat_slack_install.png)

4. Copy the **Bot User OAuth Token** (`xoxb-`).

    ![Copying the bot token](images/chat_slack_bot_token.png)

## 3. Connect it in Vibe Seller

1. An admin opens **Settings → Remote Control**,
    clicks **Connect** on Slack, pastes both tokens, clicks **Save and
    connect** and waits for **Connected**.
2. Each person who will use it clicks **Link my account** there and sends
    the code (`VS-…`, valid 10 minutes) to the bot in a **private** chat
    until it answers "Linked". A code posted in a channel is voided at once.

The form that **Connect** opens:

![The Slack connect form](images/chat_channels_form_slack_en.png)

The code that **Link my account** shows (an example):

![Slack connected, with a bind code](images/chat_channels_code_slack_en.png)

How asking, progress and task questions work in every app:
[Chat with Vibe Seller](chat-channels.md).

Use one Slack app per Vibe Seller install: two installs on one app each
receive a random share of the messages.

When a task needs an answer or a plan approval, the bot sends buttons:
click one, or just type your reply.

## Private chat

Open the bot under **Apps** and just type. With made-up stores, the messages in
order: "List my stores", "How much did acme-home sell today?", "Where are you
with it?", "How much did acme-outdoor spend on ads?", "Send me acme-home's sales
report for the last 7 days" and "Also check whether acme-outdoor has any
delisted products".

![A private chat in Slack](images/chat_slack_demo_en.gif){ width="560" }

When you give no period for ad spend, pick one with a button:

![The period buttons](images/chat_slack_demo_ask_en.png){ width="560" }

Results and report files come back to the same chat:

![The report file and the results](images/chat_slack_demo_results_en.png){ width="560" }

A file sent with no text makes the bot ask what to do with it.

Voice messages are not read: send text, or use Slack's own speech-to-text.

## Channels

Run `/invite @vibe-seller` in the channel first, then **@mention it in every
message**:

![@mentioning the bot in a channel](images/chat_slack_demo_channel_en.png){ width="560" }

It replies in the message's thread:

![The reply in the thread](images/chat_slack_demo_thread_en.png){ width="300" }

- Only people who bound their account are answered; everyone in the channel sees
  the reply.
- To send a file, attach it to the same message that mentions the bot.

## If it does not connect

| Message | Fix |
|---|---|
| Bad credentials | check the two tokens are not swapped; after changing scopes, **Install to Workspace** again |
| Socket Mode is off | app settings → **Socket Mode**, turn it on and reconnect |
| Silent in a channel | make sure the bot was `/invite`d and the message mentions it |

Official docs: [Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode)
