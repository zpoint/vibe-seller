---
description: 在 Slack 里私聊或在频道 @ 机器人，让 Vibe Seller 建任务、报进度、发结果和收发文件：创建 Slack App（Socket Mode）的步骤。
---

# 在 Slack 里和 Vibe Seller 对话

私聊机器人，或在频道里 @ 它：它会建任务、告诉你进度、把结果和文件发回来。
不需要公网地址（Socket Mode，由 Vibe Seller 主动连接 Slack）。

只想把结果单向发到频道？用更简单的[群机器人 Webhook](chat-bots-slack.md)。

## 1. 创建 Slack App

Slack 控制台只有英文界面。

1. 打开 [api.slack.com/apps](https://api.slack.com/apps)，点 **Create an App**。
2. 在 **Create new app** 里选 From scratch 下的 **Paste a manifest**，点 **Continue**。

    ![Create new app 弹窗，选 Paste a manifest](images/chat_slack_create.png)

3. 编辑框默认是 JSON，切到 **YAML** 标签，清空后粘贴下面内容；
    选择 workspace，点 **Next**，再点 **Create**。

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

![YAML 标签里粘贴好的 manifest](images/chat_slack_manifest.png)

<details markdown="1"><summary>出现红色报错、Next 点不了</summary>

粘贴的内容不完整或被改过，例如把 `socket_mode_enabled` 写成了 `false`。
整段重新复制粘贴。

![socket_mode_enabled 为 false 时的报错](images/chat_slack_manifest_error.png)

</details>

## 2. 复制两个 Token

1. **Basic Information → App-Level Tokens → Generate Token and Scopes**：
    填一个名字，**Add Scope** 选 `connections:write`，点 **Generate**。

    ![生成 App-Level Token](images/chat_slack_app_token.png)

2. 点 **Copy** 复制 `xapp-` 开头的 **App-Level Token**。

    ![复制 App-Level Token](images/chat_slack_app_token_copy.png)

3. 左侧 **Install App**，点 **Install to 你的 workspace 名**，再点 **Allow**。

    ![Install App 页面](images/chat_slack_install.png)

4. 复制 `xoxb-` 开头的 **Bot User OAuth Token**。

    ![复制 Bot User OAuth Token](images/chat_slack_bot_token.png)

## 3. 在 Vibe Seller 里连接

1. 管理员在「设置 → 远程控制」给 Slack 点**接入**，填入两个
    Token，点**保存并连接**，等状态变为**已连接**。
2. 每个要用它的人在同一处点**绑定我的账号**，把生成的绑定码（`VS-` 开头，10 分钟有效）
    **私聊**发给机器人，收到「绑定成功」即可。绑定码发到频道里会立即作废。

点「接入」后填写的表单：

![Slack 接入表单](images/chat_channels_form_slack_zh.png)

点「绑定我的账号」后显示的绑定码（图中为示例）：

![Slack 已连接和绑定码](images/chat_channels_code_slack_zh.png)

通用用法（提问、进度、回答任务的问题）见[在聊天里使用 Vibe Seller](chat-channels.md)。

一个 Slack App 只给一套 Vibe Seller 用：两套同时连接，消息会被随机分走。

任务要你回答问题或确认计划时，机器人会发按钮，点一下即可，也可以直接打字回复。
## 私聊

在左侧 **Apps** 里打开机器人，直接发消息。下面用虚构的店铺演示，依次发的是：
“列一下店铺”、“帮我看一下 acme-home 今天的销售额”、“查到哪了？”、“acme-outdoor
广告花了多少？”、“把 acme-home 近7天的销售报表发给我”、“顺便看看 acme-outdoor 有
没有下架的商品”。

![Slack 私聊演示](images/chat_slack_demo_zh.gif){ width="560" }

广告花费没说时间段时，点按钮选：

![选时间段的按钮](images/chat_slack_demo_ask_zh.png){ width="560" }

结果和报表文件发回同一个对话：

![报表文件和结果](images/chat_slack_demo_results_zh.png){ width="560" }

只发文件不写字，机器人会问你要做什么。

语音消息不读取：请发文字，或用 Slack 自带的语音转文字。

## 群聊（频道）

先在频道里输入 `/invite @vibe-seller`，之后**每条消息都要 @ 它**：

![频道里 @ 机器人](images/chat_slack_demo_channel_zh.png){ width="560" }

回复在该消息的话题里：

![话题里的回复](images/chat_slack_demo_thread_zh.png){ width="300" }

- 只有绑定过的人发的消息会被处理；回复频道里所有人都能看到。
- 发文件时，在同一条消息里附上文件并 @ 它。

## 连不上时

| 提示 | 处理 |
|---|---|
| 凭证错误 | 检查两个 Token 是否填反；改过权限后要重新 **Install to Workspace** |
| Socket Mode 已关闭 | App 设置 → **Socket Mode** 打开后重新连接 |
| 频道里没反应 | 确认已 `/invite` 机器人，并且消息里 @ 了它 |

官方说明：[Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode)
