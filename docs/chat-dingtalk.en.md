---
description: Remote Control in DingTalk - chat with a Vibe Seller bot to create and follow tasks, see progress and get results and files. Create the bot in the DingTalk developer console, connect it, link your account, and the platform limits and known situations.
---

# Remote Control: DingTalk

Chat with the Vibe Seller bot in DingTalk: message it privately or
@-mention it in a group to have Vibe Seller create tasks, report progress
and send results and files back to the same chat.

This is **Remote Control**, a two-way conversation. To only post task
results one way into a group, a
[chat bot (DingTalk)](chat-bots-dingtalk.md) is enough.

How connecting works in WeCom, Feishu and Slack is on the
[overview](chat-channels.md).

How Remote Control, chat bots and the office-suite CLIs compare: see the
[comparison](chat-channels.md#chat-integrations).

## Step 1: create the bot in the DingTalk developer console

You need developer rights in your DingTalk organisation. The DingTalk
developer console is in Chinese only; the labels are given as they appear.

1. Open the [DingTalk developer console](https://open-dev.dingtalk.com/),
   go to 「应用开发 → 钉钉应用 → 创建应用」 (Application Development → DingTalk
   Apps → Create app), enter a name and a description, and save. Leave
   parentheses and similar symbols out of the description.

    ![Create the app](images/chat_dingtalk_create.png)

2. Under 「添加应用能力」 (Add features), add the **机器人** (bot) capability.

    ![Add the bot capability](images/chat_dingtalk_capability.png)

3. Switch on 「机器人配置」 (Bot settings) and fill in the name, icon,
   **简介** (short intro, at most 10 characters), **描述** (description) and
   **消息预览图** (message preview image). All are required.

    ![Bot settings](images/chat_dingtalk_robot.png)

4. Set 「消息接收模式」 (message receiving mode) to **Stream 模式**.

    ![Choose Stream mode](images/chat_dingtalk_stream.png)

5. Click 「发布」 (Publish), then 「发布」 again in the confirmation dialog.

    ![Confirm publishing the bot](images/chat_dingtalk_robot_publish.png)

6. Under 「权限管理」 (Permissions), check that 「企业内机器人发消息权限」
   (`qyapi_robot_sendmsg`) is already granted (已开通; normally it is once
   the bot is enabled). For **buttons** on questions and plan approvals,
   search for `Card.Instance.Write` and grant 「互动卡片实例写权限」 (no
   approval needed; not the “AI 卡片” one). Without it the bot still works:
   questions arrive as a numbered list you answer by typing.

    ![Grant the interactive card permission](images/chat_dingtalk_card_permission.png)

7. Under 「版本管理与发布」 (Version management & release), click
   「创建新版本」 (Create version), enter a version description, choose who
   can use the app under 「应用可用范围」 (Availability: all employees /
   selected employees / admins only / only me) and save.

    ![Version management & release: click Create version](images/chat_dingtalk_version_button.png)

    ![Version details: enter the description and choose who may use it under Availability](images/chat_dingtalk_version.png)

8. Click 「发布」 (Publish) → 「确认发布」 (Confirm). Without a released
   version DingTalk does not tell who sent a message.

    ![Confirm the release](images/chat_dingtalk_publish.png)

9. Under 「凭证与基础信息」 (Credentials & basic info), copy the **Client ID**
   and **Client Secret** for the next step in Vibe Seller.

    ![App credentials](images/chat_dingtalk_credentials.png)

??? note "An error when saving?"

    - The app description has an unsupported symbol, such as parentheses:

      ![Description error](images/chat_dingtalk_err_desc.png)

    - The bot's short intro, description or preview image is missing:

      ![Required robot fields](images/chat_dingtalk_err_robot.png)

    - The version description is missing:

      ![Version description error](images/chat_dingtalk_err_version.png)

## Step 2: connect it in Vibe Seller

1. An administrator opens **Settings → Remote Control** and clicks
   **Connect** on the DingTalk row.

    ![Settings → Remote Control: Connect on the DingTalk row](images/chat_channels_list_en.png)

2. Paste the Client ID and Client Secret and click **Save and connect**.
   When the state reads **Connected**, it is connected.

    ![The DingTalk connect form: Client ID and Client Secret, then Save and connect](images/chat_channels_form_dingtalk_en.png)

## Step 3: link your account

1. In **Settings → Remote Control** click **Link my account** on the DingTalk
   row to get a code that is valid for 10 minutes.

    ![The code shown after Link my account (an example)](images/chat_channels_code_dingtalk_en.png)

2. Search DingTalk for the bot, open a private chat with it and send it the
   code in a **private chat**. Once it confirms the link, the row shows
   your chat account; an administrator can click the red **Unlink** button
   beside it to unlink someone.

    ![Linked: the row shows the chat account and Unlink](images/chat_channels_linked_dingtalk_en.png)

Code lifetime and permissions are on the [overview](chat-channels.md#chat-codes-permissions).

## Step 4: check it works and start using it

### Check it works: message the bot privately in DingTalk with "hello" or "list my stores"

A reply means connecting and linking both worked.

### When a task needs your choice, press a button or just reply

For example, when an ad-spend question has no period, the bot sends the
options as buttons on a card; click one, or type a number or your own
reply.

![A task question: pick an option with a button on the card](images/chat_dingtalk_demo_ask_en.png){ width="560" }

### Progress and results come back to the same chat

While a task runs the bot reports progress on its own, and when it
finishes it sends the result and report files back. You can also ask
"How is it going?" at any time.

![The result and report files come back to the same chat](images/chat_dingtalk_demo_results_en.png){ width="560" }

### In a group: open the group settings → 「机器人」 → 「添加机器人」 (Add bot) and pick the bot just released

The group must be an internal group of the same organisation. Then
@-mention the bot in every message. Only people who linked their account
can set it to work; everyone in the group sees the replies and results,
so ask about sensitive figures in private. Being in a group is for talking to
it and @-mentioning it; to only post task results into a DingTalk group, use a
[chat bot](chat-bots-dingtalk.md).

![Asking for the store list in a group](images/chat_dingtalk_demo_group_stores_en.png){ width="560" }

![Asking for today's sales in a group](images/chat_dingtalk_demo_group_en.png){ width="560" }

## When the bot stays silent

<details markdown="1"><summary><b>The bot settings switch is off and published</b></summary>

After the 「机器人配置」 (bot settings) switch on the app's 「机器人」 page is
turned off and published, organization members can no longer talk to the bot
and the bot receives no messages; the row in **Settings → Remote Control**
still reads **Connected**. Turn the switch back on, click 「发布」 (Publish),
then send the bot a message in DingTalk to verify.

</details>

## Platform limits

- **No files in a group**: DingTalk does not deliver group files to a bot.
  Send the file in the private chat instead.
- **Why does a CSV arrive as a zip?**: a DingTalk bot can only send xlsx,
  pdf, zip, rar, doc and docx; Vibe Seller zips other file types before
  sending. One file is at most 20 MB.
- **Why do the progress updates arrive as separate messages?**: while a
  task runs, the first three updates come about every 2 minutes and then
  every 5, and you can ask at any time. Each update is a new message;
  nothing is edited in place.
- **Voice messages**: a voice message in a private chat uses DingTalk's
  own speech recognition; when there is no recognised text, the bot asks
  for text or another voice message.
- **File size**: a file sent to the bot can be at most 100 MB; a file the
  bot sends can be at most 20 MB. Compress or split it and send again.
