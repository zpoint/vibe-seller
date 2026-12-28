---
description: Message or @-mention a DingTalk bot to query data, start tasks and receive result files from Vibe Seller — how to create, connect and use it.
---

# Chat with Vibe Seller in DingTalk

Once a bot is connected, message it privately or @-mention it in a group:
Vibe Seller starts tasks, reports progress and sends results back. The bot
uses DingTalk's **Stream mode**, so the computer running Vibe Seller needs no
public address.

Usage, progress updates and answering questions are described in
[Chat with Vibe Seller](chat-channels.md). To only post task results into a group, a
[group bot](chat-bots-dingtalk.md) is enough.

## Create the bot on the DingTalk developer platform

You need developer rights in your DingTalk organisation. The console is in
Chinese only; the labels to click are given as they appear.

1. Open the [DingTalk developer console](https://open-dev.dingtalk.com/),
   「应用开发」→「钉钉应用」→「创建应用」 (create app). Enter a name and a
   description, and save. Leave parentheses and similar symbols out of the
   description.

   ![Create the app](images/chat_dingtalk_create.png)

2. 「添加应用能力」→「机器人」→「添加」 (add the robot capability).

   ![Add the robot capability](images/chat_dingtalk_capability.png)

3. Switch on 「机器人配置」 and fill in name, icon, **简介** (short intro, at most
   10 characters), **描述** (description) and **消息预览图** (message preview
   image). All are required.

   ![Robot settings](images/chat_dingtalk_robot.png)

4. Set 「消息接收模式」 (message mode) to **Stream 模式**.

   ![Choose Stream mode](images/chat_dingtalk_stream.png)

5. Click 「发布」 (publish), then 「发布」 again in the confirm dialog.

   ![Confirm publishing the robot](images/chat_dingtalk_robot_publish.png)

6. 「权限管理」 (permissions): **企业内机器人发消息权限** (`qyapi_robot_sendmsg`)
   is normally already granted (已开通) once the robot is enabled. For
   **buttons** on questions and plan approvals, search `Card.Instance.Write`
   and grant **互动卡片实例写权限** (no approval needed; not the “AI 卡片” one).
   Without it questions arrive as a numbered list you answer by typing.

   ![Grant the interactive card permission](images/chat_dingtalk_card_permission.png)

7. 「版本管理与发布」→「创建新版本」 (new version): enter a version description,
   choose who can use the app under 「应用可用范围」 (全部员工 everyone /
   部分员工 selected people / 仅限管理员 admins / 仅我可见 only me), and save.

   ![Version and visibility](images/chat_dingtalk_version.png)

8. Click 「发布」→「确认发布」. Without a released version DingTalk does not say
   who sent a message.

   ![Confirm the release](images/chat_dingtalk_publish.png)

9. Copy the **Client ID** and **Client Secret** from 「凭证与基础信息」.

   ![App credentials](images/chat_dingtalk_credentials.png)

??? note "An error when saving?"

    - The app description has an unsupported symbol, such as parentheses:

      ![Description error](images/chat_dingtalk_err_desc.png)

    - The robot's short intro, description or preview image is missing:

      ![Required robot fields](images/chat_dingtalk_err_robot.png)

    - The version description is missing:

      ![Version description error](images/chat_dingtalk_err_version.png)

## Connect it to Vibe Seller

1. An admin opens **Settings → Remote Control**, clicks
   **Connect** on DingTalk, pastes the Client ID and Client Secret and clicks
   **Save and connect**.
2. Each user clicks **Link my account** there and sends the code to the bot in
   a **private chat**.

The form that **Connect** opens:

![The DingTalk connect form](images/chat_channels_form_dingtalk_en.png)

The code that **Link my account** shows (an example):

![DingTalk connected, with a bind code](images/chat_channels_code_dingtalk_en.png)

For a group: group settings → Robots → Add robot, and pick the released bot
(the group must be an internal group of the same organisation).

## Private chat

With made-up stores (Chinese interface), the messages are, in order: "List my
stores", "How much did acme-home sell today?", "Where are you with it?", "How
much did acme-outdoor spend on ads?", "Send me acme-home's sales report for the
last 7 days" and "Also check whether acme-outdoor has any delisted products".

![A private chat in DingTalk](images/chat_dingtalk_demo.gif){ width="980" }

When you give no period for ad spend, pick one with a button on the card:

![The card with period buttons](images/chat_dingtalk_demo_ask.png){ width="560" }

Results and report files come back to the same chat:

![The report file and the results](images/chat_dingtalk_demo_results.png){ width="560" }

## Group chat

@-mention the bot. Only linked people get answers, and everyone in the group
sees them.

![Asking for the store list in a group](images/chat_dingtalk_demo_group_stores.png){ width="560" }

![Asking for today's sales in a group](images/chat_dingtalk_demo_group.png){ width="560" }

## DingTalk's limits

- **Group members cannot send a bot files**: DingTalk does not deliver them.
  Send files in the private chat.
- **Voice messages use DingTalk's own speech recognition text** (private chat
  only): if there is none, the bot asks you to type instead.
- **CSV and other types arrive zipped**: a DingTalk bot can only send xlsx,
  pdf, zip, rar, doc and docx. One file is at most 20 MB.
- While a task runs, the first three updates come about every 2 minutes, then
  every 5, and you can ask at any time. Each update is a new message; nothing is edited in place.
- Do not connect one bot to two Vibe Seller installs: DingTalk hands each
  message to one of them at random.
