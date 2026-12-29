---
description: 远程控制：在飞书里和 Vibe Seller 机器人对话，远程创建和跟进任务、看进度、收结果和文件——一键创建飞书智能体应用、接入 Vibe Seller、绑定账号，以及平台限制和常见情况。
---

# 远程控制：飞书

在飞书里和 Vibe Seller 机器人对话：私聊或群里 @ 它，远程让 Vibe Seller 创建任务、
汇报进度，完成后把结果和文件发回同一个对话。

这是**远程控制**，可以双向对话。只想让任务结果单向发到群里，用
[群机器人（飞书）](chat-bots-feishu.md) 就够了。

飞书、企业微信、钉钉和 Slack 的接入方式见[总览](chat-channels.md)。

三种聊天集成（远程控制、群机器人、办公套件）怎么选，见[对比表](chat-channels.md#chat-integrations)。

## 第 1 步：一键创建飞书应用（推荐）

1. 打开[飞书开放平台](https://open.feishu.cn/app)，在页面顶部的「创建飞书智能体应用」
   处点「立即创建」。

    ![页面顶部的「创建飞书智能体应用」横幅](images/chat_feishu_banner_zh.png)

2. 选头像、填名称，点「立即创建」。

    ![创建飞书智能体应用](images/chat_feishu_create_zh.png){ width="360" }

3. 在应用的「凭证与基础信息」里复制 **App ID** 和 **App Secret**，下一步填到 Vibe Seller
   里（图中已打码）。

    ![「凭证与基础信息」里的 App ID 和 App Secret](images/chat_feishu_credentials_zh.png)

权限、长连接事件和卡片回调都已经配好，创建后即可使用。请给 Vibe Seller 单独建一个
应用，不要和其他工具共用。

<details markdown="1"><summary><b>一键创建配置了什么？</b></summary>

一键创建会开启机器人能力，订阅「接收消息」事件和「卡片回传交互」回调，并开通收私聊
和群里 @ 它的消息、发消息、读消息和文件、发卡片等权限。可以在开放平台的「权限管理」
和「事件与回调」里核对：

![一键创建时列出的配置](images/chat_feishu_preset_zh.png){ width="420" }

预置的权限比机器人实际用到的多（例如读写云文档评论、创建群）。想只开通用到的权限，
用下面的手动方式创建。

</details>

<details markdown="1"><summary><b>高级：手动创建企业自建应用</b></summary>

需要能创建企业自建应用的账号，发布版本可能要企业管理员审批。只在不能一键创建、
或想自己控制权限范围时用这种方式。

1. 打开[飞书开放平台](https://open.feishu.cn/app)，点「创建企业自建应用」，填写应用名称、
   描述和图标后创建。

    ![创建企业自建应用](images/chat_feishu_custom_zh.png){ width="520" }

2. 在「添加应用能力」里找到**机器人**，点「添加」。

    ![添加应用能力：机器人](images/chat_feishu_manual_bot_zh.png){ width="600" }

3. 在「权限管理」里开通下面五项权限：

    | 权限 | 用途 |
    |---|---|
    | `im:message.p2p_msg:readonly` | 收私聊消息 |
    | `im:message.group_at_msg:readonly` | 收群里 @ 它的消息 |
    | `im:message:send_as_bot` | 发消息 |
    | `im:message:readonly` | 读消息（如群里被回复的那条） |
    | `im:resource` | 下载你发来的文件、上传要发的文件 |

    ![权限管理里开通后的五项权限](images/chat_feishu_manual_scopes_zh.png){ width="600" }

4. 在「版本管理与发布」里点「创建版本」，填版本号和描述，在「可用范围」里选使用它的
   人，保存并发布。

    ![版本详情：在「可用范围」里选使用它的人](images/chat_feishu_manual_publish_zh.png)

5. 在「凭证与基础信息」复制 **App ID** 和 **App Secret**（图中已打码）。

    ![复制 App ID 和 App Secret](images/chat_feishu_credentials_zh.png)

6. 先在下面「第 2 步：在 Vibe Seller 里接入」把应用接好（接入之后这里才能保存），
   再回到「事件与回调 → 事件配置」，把订阅方式选为**使用长连接接收事件**，添加
   事件**接收消息**（`im.message.receive_v1`）。

    ![事件配置：长连接，已添加「接收消息」](images/chat_feishu_manual_event_zh.png){ width="600" }

7. 在「回调配置」里把订阅方式选为**使用长连接接收回调**，添加回调**卡片回传交互**
   （`card.action.trigger`）。

    ![回调配置：长连接，已添加「卡片回传交互」](images/chat_feishu_manual_callback_zh.png){ width="600" }

8. 回到「版本管理与发布」，再发布一个新版本。

    ![发布新版本](images/chat_feishu_manual_publish_zh.png){ width="600" }

</details>

## 第 2 步：在 Vibe Seller 里接入

1. 管理员打开「设置 → 远程控制」，在飞书一行点「接入」。

    ![设置 → 远程控制：飞书一行右侧是「接入」](images/chat_channels_list_zh.png)

2. 填入 App ID 和 App Secret，点「保存并连接」，状态变成「已连接」就接好了。

    ![飞书接入表单：填 App ID 和 App Secret，点「保存并连接」](images/chat_channels_form_feishu_zh.png)

## 第 3 步：绑定你的账号

1. 在「设置 → 远程控制」飞书一行点「绑定我的账号」，得到一个 10 分钟内有效的绑定码。

    ![点「绑定我的账号」后显示的绑定码（示例）](images/chat_channels_code_feishu_zh.png)

2. 在飞书里搜索这个应用的名字，打开和机器人的私聊，把绑定码**私聊**发给它。收到
   「绑定成功」的回复后，这一行会显示你的聊天账号；管理员可以点旁边红色的「解除绑定」
   解除某个人的绑定。

    ![在私聊里发送绑定码并收到绑定成功回复](images/chat_feishu_linked_zh.png)

绑定码的有效期和权限见[总览](chat-channels.md#chat-codes-permissions)。

## 第 4 步：确认能用，开始使用

### 确认能用：在飞书里私聊机器人，发一句「你好」或「列一下店铺」

收到回复就说明接入和绑定都成功了。

![在飞书私聊里收到机器人的回复](images/chat_feishu_works_zh.png)

### 任务需要你选的时候，点按钮或直接回复

例如问广告花费没说时间段，机器人会把选项做成卡片上的按钮，点一下就行；也可以打字
回复编号或文字。

![任务提问：点卡片上的按钮选择](images/chat_feishu_demo_ask.png){ width="560" }

### 进展和结果自动发回同一个对话

任务运行中会主动汇报进度，完成后把结论和报表文件发回来；也可以随时问它「查到哪了？」。

![结果和报表文件发回同一个对话](images/chat_feishu_demo_results.png){ width="560" }

### 在群里用：把机器人添加进群，每条消息 @ 它

在群设置里进入「群机器人 → 添加机器人」，搜索应用名并添加；之后提问时 @ 机器人。
只有绑定过的人能让它干活；回复和结果群里所有人都能看到，敏感数据请私聊。进群是为了和
它对话、@ 它提问；只想把任务结果发到飞书群，用[群机器人：飞书](chat-bots-feishu.md)。

![群设置里的「群机器人」](images/chat_feishu_group_settings_zh.png){ width="300" }

![搜索应用名并添加](images/chat_feishu_group_add_zh.png){ width="520" }

![群里 @ 机器人列店铺](images/chat_feishu_group_stores_zh.png){ width="560" }

![群里 @ 机器人查销售额](images/chat_feishu_group_sales_zh.png){ width="560" }

<details markdown="1"><summary><b>按钮点不动？</b></summary>

在「回调配置」确认已经添加「卡片回传交互」并发布了新版本。打字回复仍然可用。

</details>

## 发了消息机器人不回复

「设置 → 远程控制」这一行显示「已连接」，但机器人不回答？按下面三种常见原因检查。

<details markdown="1"><summary><b>「接收消息」事件被关掉了</b></summary>

没有「接收消息」这个事件，飞书不会把你的消息交给 Vibe Seller：聊天里只有你发的
消息，没有回复。

![消息发出去了，但机器人没有回复](images/chat_feishu_event_off_zh.png)

1. 打开应用的「事件与回调 → 事件配置」，确认事件列表里有**接收消息**
   （`im.message.receive_v1`）。
2. 没有的话点「添加事件」，搜索 `im.message.receive_v1`，勾选**接收消息**后点
   「添加」。

    ![添加事件：搜索 im.message.receive_v1 并选中接收消息](images/chat_feishu_fix_add_event_zh.png)

3. 发布修改：「版本管理与发布 → 创建版本」，填版本号和更新说明，点「保存」，再点
   「确认发布」。
4. 回到飞书再发一次，机器人就会回复。

</details>

<details markdown="1"><summary><b>「以应用的身份发消息」权限被移除了</b></summary>

Vibe Seller 收到了消息、也开始处理了，但飞书拒绝让机器人发送回复：聊天里同样只有
你的消息；「设置 → 远程控制」这一行虽然还显示「已连接」，但会提示「聊天平台拒绝了
机器人发送消息（缺少发消息权限）」和「查看解决办法」，下一条回复发成功后提示自动
消失：

![消息发出去了，但因为没有发消息权限而没有回复](images/chat_feishu_permission_off_zh.png)

1. 打开「权限管理」，确认**以应用的身份发消息**（`im:message:send_as_bot`）在权限
   列表里。
2. 没有的话点「开通权限」，搜索 `im:message:send_as_bot`，勾选**以应用的身份发消息**，
   再点「确认开通权限」。

    ![开通权限：搜索 im:message:send_as_bot 并选中该权限](images/chat_feishu_fix_add_scope_zh.png)

3. 回到飞书再发一次，机器人就会回复。

</details>

<details markdown="1"><summary><b>机器人没有被添加进群</b></summary>

群里没有机器人时，消息发出去没有人回复；在飞书电脑端的「群设置 → 机器人」里也
看不到它（网页端只能查看，添加机器人要用飞书电脑端）：

![群里的机器人列表是空的](images/chat_feishu_group_bots_empty_zh.png)

![群里没有机器人时，发消息没有回复](images/chat_feishu_group_no_bot_zh.png)

1. 在群设置里把机器人添加进群，并在群里确认它出现在「机器人」列表里。
2. 群里每条消息都要 **@ 机器人**。
3. @ 机器人发一条消息，机器人会在群里回复。

</details>

## 平台限制

- **群里发文件**：想让机器人处理文件：最简单的办法是私聊把文件发给它。如果要在群里处理：飞书发文件时没法同时 @ 机器人，所以先把文件发到群里，再对这条文件消息点「回复」，在回复里 @ 机器人说要做什么。这种方式需要管理员先在「权限管理」开通「获取群组中所有消息」（im:message.group_msg），并发布新版本。
- **语音消息**：飞书语音不会直接读取；请发文字，或先用飞书自带的语音转文字。
- **文件大小**：发给机器人的单个文件最大 100 MB；机器人发出的文件最大 30 MB。超过时请压缩或拆开再发。
