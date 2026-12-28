---
description: 远程控制：在 Slack 里和 Vibe Seller 机器人对话，远程创建和跟进任务、看进度、收结果和文件——创建 Slack App、接入 Vibe Seller、绑定账号，以及平台限制。
---

# 远程控制：Slack

在 Slack 里和 Vibe Seller 机器人对话：私聊或频道里 @ 它，远程让 Vibe Seller 创建任务、
汇报进度，完成后把结果和文件发回同一个对话。

这是**远程控制**，可以双向对话。只想让任务结果单向发到频道，用更简单的
[群机器人（Slack）](chat-bots-slack.md) 就够了。

Slack、企业微信、飞书和钉钉的接入方式见[总览](chat-channels.md)。Slack 控制台只有
英文界面，下面的按钮名称按英文给出。

三种聊天集成（远程控制、群机器人、办公套件）怎么选，见[对比表](chat-channels.md#chat-integrations)。

## 第 1 步：创建 Slack 应用

1. 打开 [api.slack.com/apps](https://api.slack.com/apps)，点 **Create an App**。

    ![Your Apps 页面：点 Create an App](images/chat_slack_create.png)

2. 在 **Create new app** 弹窗里，选 From scratch 下的 **Paste a manifest**，点
   **Continue**。

    ![Create new app：选 Paste a manifest 后点 Continue](images/chat_slack_create_new.png)

3. 编辑框默认是 JSON，切到 **YAML** 标签，清空后粘贴下面内容；选择 workspace，
   点 **Next**。核对下一页后点 **Create**。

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

![YAML 标签里粘贴好的 manifest，点 Next](images/chat_slack_manifest.png)

![核对页面：点 Create 创建应用](images/chat_slack_review.png)

<details markdown="1"><summary><b>出现红色报错、Next 点不了</b></summary>

粘贴的内容不完整或被改过，例如把 `socket_mode_enabled` 写成了 `false`。整段重新
复制粘贴。

![socket_mode_enabled 为 false 时的报错](images/chat_slack_manifest_error.png)

</details>

## 第 2 步：复制两个令牌

1. 在 **Basic Information → App-Level Tokens → Generate Token and Scopes** 里填一个
   名字，**Add Scope** 选 `connections:write`，点 **Generate**。

    ![生成 App-Level Token：填名字、Add Scope、点 Generate](images/chat_slack_app_token.png)

2. 点 **Copy** 复制 `xapp-` 开头的 **App-Level Token**。

    ![复制 App-Level Token](images/chat_slack_app_token_copy.png)

3. 左侧打开 **Install App**，点 **Install to …**，在 Slack 授权页点 **Allow**。

    ![Install App 页面：点 Install to your workspace](images/chat_slack_install.png)

    ![Slack 授权页：点 Allow](images/chat_slack_oauth_allow.png)

4. 回到 **Install App** 页面，复制 `xoxb-` 开头的 **Bot User OAuth Token**。

    ![复制 Bot User OAuth Token](images/chat_slack_bot_token.png)

## 第 3 步：在 Vibe Seller 里接入

1. 管理员打开「设置 → 远程控制」，在 Slack 一行点「接入」。

    ![设置 → 远程控制：Slack 一行右侧是「接入」](images/chat_channels_list_zh.png)

2. 填入两个 Token，点「保存并连接」，等状态变成「已连接」。

    ![Slack 接入表单：填两个 Token，点「保存并连接」](images/chat_channels_form_slack_zh.png)

## 第 4 步：绑定你的账号

1. 在「设置 → 远程控制」Slack 一行点「绑定我的账号」，得到一个 `VS-` 开头、10 分钟内
   有效的绑定码。

    ![点「绑定我的账号」后显示的绑定码（示例）](images/chat_channels_code_slack_zh.png)

2. 在 Slack 左侧 **Apps** 里打开机器人，把绑定码**私聊**发给它，收到「绑定成功」即
   可。绑定码发到频道里会立即作废。绑定成功后这一行会显示你的聊天账号；管理员可以
   点旁边红色的「解除绑定」解除某个人的绑定。

    ![在 Slack 私聊里发送绑定码并收到绑定成功回复](images/chat_slack_linked_zh.png)

绑定码的有效期和权限见[总览](chat-channels.md#chat-codes-permissions)。

## 第 5 步：确认能用，开始使用

### 确认能用：在 Slack 左侧 Apps 里打开机器人，私聊发一句「你好」或「列一下店铺」

收到回复就说明接入和绑定都成功了。

![在 Slack 私聊里收到机器人的回复](images/chat_slack_works_zh.png){ width="560" }

### 任务需要你选的时候，点按钮或直接回复

例如问广告花费没说时间段，机器人会把选项做成卡片上的按钮，点一下就行；也可以打字
回复编号或文字。

![任务提问：点卡片上的按钮选择](images/chat_slack_demo_ask_zh.png){ width="560" }

### 进展和结果自动发回同一个对话

任务运行中会主动汇报进度，完成后把结论和报表文件发回来；也可以随时问它「查到哪了？」。
只发文件不写字时，机器人会问你要做什么。

![结果和报表文件发回同一个对话](images/chat_slack_demo_results_zh.png){ width="560" }

### 在频道里用：先 `/invite @vibe-seller`，之后每条消息 @ 它

机器人会在那条消息的话题里回复；只有绑定过的人发的消息会被处理，回复频道里所有人
都能看到，敏感数据请私聊。发文件时，在同一条消息里附上文件并 @ 它。

![频道里 @ 机器人](images/chat_slack_demo_channel_zh.png){ width="560" }

![话题里的回复](images/chat_slack_demo_thread_zh.png){ width="300" }

## 平台限制

- **语音消息**：Slack 语音不会直接读取；请发文字，或先用 Slack 自带的语音转文字。
- **文件大小**：发给机器人的单个文件最大 100 MB；更大的文件请压缩或拆开再发。

官方说明：[Using Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode)
