---
description: 在飞书里私聊或在群里 @ 机器人，让 Vibe Seller 建任务、查进度、收结果和传文件：一键创建飞书智能体应用、接入并绑定账号。
---

# 在飞书里和机器人对话

机器人使用飞书的长连接，不需要公网地址或域名。用法示例见
[总览](chat-channels.md#怎么用)。

## 第 1 步：一键创建应用（推荐）

1. 打开[开放平台](https://open.feishu.cn/app)，在页面顶部的「创建飞书智能体应用」
   处点「立即创建」。

    ![页面顶部的智能体应用横幅](images/chat_feishu_banner_zh.png)

2. 选头像、填名称，点「立即创建」。

    ![创建飞书智能体应用](images/chat_feishu_create_zh.png){ width="360" }

3. 复制 **App ID** 和 **App Secret**。

    ![创建成功后复制 App ID 和 App Secret](images/chat_feishu_credentials_zh.png){ width="360" }

权限、长连接事件和卡片回调都已配好，创建后即可使用。

<details markdown="1"><summary><b>自动配置了什么？</b></summary>

机器人能力；长连接订阅「接收消息」事件和「卡片回传交互」回调；收私聊和群里
@ 它的消息、发消息、读消息和文件、发卡片等权限。

预置的权限比机器人实际用到的多（例如读写云文档评论、创建群）。在意的话，用下面
的手动方式创建。

![创建时列出的配置](images/chat_feishu_preset_zh.png){ width="420" }

</details>

<details markdown="1"><summary><b>手动创建企业自建应用</b></summary>

需要能创建企业自建应用的账号，发布版本可能要企业管理员审批。

1. 打开[开放平台](https://open.feishu.cn/app)，点「创建企业自建应用」。
2. 「添加应用能力」里添加**机器人**。

    ![添加应用能力：机器人](images/chat_feishu_manual_bot_zh.png){ width="600" }

3. 「权限管理」里开通：

    | 权限 | 用途 |
    |---|---|
    | `im:message.p2p_msg:readonly` | 收私聊消息 |
    | `im:message.group_at_msg:readonly` | 收群里 @ 它的消息 |
    | `im:message:send_as_bot` | 发消息 |
    | `im:message:readonly` | 读消息（如群里被回复的那条） |
    | `im:resource` | 下载你发来的文件、上传要发的文件 |

    ![权限管理里开通后的五项权限](images/chat_feishu_manual_scopes_zh.png){ width="600" }

4. 「版本管理与发布」里创建版本并发布，**可用范围**要包含使用它的人。

    ![版本管理与发布](images/chat_feishu_manual_publish_zh.png){ width="600" }

5. 在「凭证与基础信息」复制 **App ID** 和 **App Secret**。
6. 先做下面的「第 2 步」第 1 条（连上后长连接方式才保存得了）。
7. 「事件与回调 → 事件配置」订阅方式选**使用长连接接收事件**，添加事件
   **接收消息**（`im.message.receive_v1`）。

    ![事件配置：长连接，已添加「接收消息」](images/chat_feishu_manual_event_zh.png){ width="600" }

8. 「回调配置」订阅方式选**使用长连接接收回调**，添加回调**卡片回传交互**
   （`card.action.trigger`）。

    ![回调配置：长连接，已添加「卡片回传交互」](images/chat_feishu_manual_callback_zh.png){ width="600" }

9. 发布一个新版本。

</details>

## 第 2 步：接入并绑定

1. 打开 Vibe Seller「设置 → 远程控制」，飞书一行点
   「接入」，填入 App ID 和 App Secret，点「保存并连接」（需要管理员）。
2. 点「绑定我的账号」，在飞书里搜索应用名，把绑定码**私聊**发给机器人。

点「接入」后填写的表单：

![飞书接入表单](images/chat_channels_form_feishu_zh.png)

点「绑定我的账号」后显示的绑定码（图中为示例）：

![飞书已连接和绑定码](images/chat_channels_code_feishu_zh.png)

请给 Vibe Seller 单独建一个应用，不要和其他工具共用。

## 使用演示

下面用虚构的店铺演示私聊。

![飞书私聊演示](images/chat_demo_zh.gif){ width="600" }

广告花费没说时间段时，点卡片上的按钮选：

![选时间段的按钮卡片](images/chat_feishu_demo_ask.png){ width="560" }

结果和报表文件发回同一个对话：

![报表文件和结果](images/chat_feishu_demo_results.png){ width="560" }

## 群聊

把机器人添加进群（群设置 → 群机器人 → 添加机器人），提问时 **@ 机器人**。

![群设置里的「群机器人」](images/chat_feishu_group_settings_zh.png){ width="300" }

![搜索应用名并添加](images/chat_feishu_group_add_zh.png){ width="520" }

![群里 @ 机器人列店铺](images/chat_feishu_group_stores_zh.png){ width="560" }

![群里 @ 机器人查销售额](images/chat_feishu_group_sales_zh.png){ width="560" }

<details markdown="1"><summary><b>群里怎么发文件？</b></summary>

群里发文件时带不了 @：先发文件，再**回复那条文件消息**并 @ 机器人。这需要敏感
权限 `im:message.group_msg`（一键创建不含）：在「权限管理」开通后发布新版本。没开
的话，请私聊把文件发给它。

</details>

语音消息不读取：请发文字，或用飞书自带的语音转文字。

## 常见问题

<details markdown="1"><summary><b>搜不到应用，或发了消息没有回复</b></summary>

检查「版本管理与发布」：版本已发布，可用范围包含你；群里要 @ 机器人。

</details>

<details markdown="1"><summary><b>按钮点不动</b></summary>

检查「回调配置」里有「卡片回传交互」并已发布版本。打字回复仍然可用。

</details>

<details markdown="1"><summary><b>有时回、有时不回</b></summary>

同一个应用有多个程序在用长连接时，飞书把每条消息随机交给其中一个。

</details>

<details markdown="1"><summary><b>文件大小有限制吗？</b></summary>

机器人发出的文件最大 30 MB，接收的文件最大 100 MB。

</details>
