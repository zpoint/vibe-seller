---
description: 远程控制：在钉钉里和 Vibe Seller 机器人对话，远程创建和跟进任务、看进度、收结果和文件——在钉钉开放平台创建机器人、接入 Vibe Seller、绑定账号，以及平台限制和常见情况。
---

# 远程控制：钉钉

在钉钉里和 Vibe Seller 机器人对话：单聊或群里 @ 它，远程让 Vibe Seller 创建任务、
汇报进度，完成后把结果和文件发回同一个对话。

这是**远程控制**，可以双向对话。只想让任务结果单向发到群里，用
[群机器人（钉钉）](chat-bots-dingtalk.md) 就够了。

钉钉、企业微信、飞书和 Slack 的接入方式见[总览](chat-channels.md)。

三种聊天集成（远程控制、群机器人、办公套件）怎么选，见[对比表](chat-channels.md#chat-integrations)。

## 第 1 步：在钉钉开放平台创建机器人

需要钉钉组织的开发者权限（可以请管理员或有权限的同事操作）。

1. 打开[钉钉开发者后台](https://open-dev.dingtalk.com/)，进入「应用开发 → 钉钉应用 →
   创建应用」，填写应用名称和描述，保存。描述里不要用括号等符号。

    ![创建应用](images/chat_dingtalk_create.png)

2. 在「添加应用能力」里添加**机器人**。

    ![添加机器人能力](images/chat_dingtalk_capability.png)

3. 打开「机器人配置」开关，填名称、图标、**简介**（最多 10 个字）、**描述**、
   **消息预览图**（这几项都必填）。

    ![机器人配置](images/chat_dingtalk_robot.png)

4. **消息接收模式选「Stream 模式」**。

    ![选择 Stream 模式](images/chat_dingtalk_stream.png)

5. 点「发布」，在确认框里再点「发布」。

    ![确认发布机器人](images/chat_dingtalk_robot_publish.png)

6. 在「权限管理」里确认**企业内机器人发消息权限**（`qyapi_robot_sendmsg`）已开通
   （启用机器人后一般已是「已开通」）。想让提问和计划确认带**按钮**，再搜索
   `Card.Instance.Write`，开通**互动卡片实例写权限**（无需审批；不是“AI 卡片实例写
   权限”）。不开也能用，问题会以编号列表发来，回复文字即可。

    ![开通互动卡片实例写权限](images/chat_dingtalk_card_permission.png)

7. 在「版本管理与发布」里点「创建新版本」，填版本描述，**应用可用范围**选要使用
   机器人的人（全部员工 / 部分员工 / 仅限管理员 / 仅我可见），保存。

    ![版本管理与发布：点「创建新版本」](images/chat_dingtalk_version_button.png)

    ![版本详情：填版本描述，在「应用可用范围」里选人](images/chat_dingtalk_version.png)

8. 点「发布」→「确认发布」。不发布版本，机器人收不到能识别发送人的消息。

    ![确认发布版本](images/chat_dingtalk_publish.png)

9. 在「凭证与基础信息」里复制 **Client ID** 和 **Client Secret**，下一步填到
   Vibe Seller 里。

    ![应用凭证](images/chat_dingtalk_credentials.png)

??? note "保存时报错？"

    - 应用描述含有不支持的符号（如括号）：

      ![应用描述报错](images/chat_dingtalk_err_desc.png)

    - 机器人简介、描述、消息预览图没填：

      ![机器人必填项报错](images/chat_dingtalk_err_robot.png)

    - 版本描述没填：

      ![版本描述报错](images/chat_dingtalk_err_version.png)

## 第 2 步：在 Vibe Seller 里接入

1. 管理员打开「设置 → 远程控制」，在钉钉一行点「接入」。

    ![设置 → 远程控制：钉钉一行右侧是「接入」](images/chat_channels_list_zh.png)

2. 填入 Client ID 和 Client Secret，点「保存并连接」，状态变成「已连接」就接好了。

    ![钉钉接入表单：填 Client ID 和 Client Secret，点「保存并连接」](images/chat_channels_form_dingtalk_zh.png)

## 第 3 步：绑定你的账号

1. 在「设置 → 远程控制」钉钉一行点「绑定我的账号」，得到一个 10 分钟内有效的绑定码。

    ![点「绑定我的账号」后显示的绑定码（示例）](images/chat_channels_code_dingtalk_zh.png)

2. 在钉钉里搜索这个机器人，打开和它的单聊，把绑定码**私聊**发给它。收到绑定成功的
   回复后，这一行会显示你的聊天账号；管理员可以点旁边红色的「解除绑定」解除某个人
   的绑定。

    ![在钉钉单聊里发送绑定码并收到绑定成功回复](images/chat_dingtalk_linked_zh.png)

    ![绑定成功：这一行显示聊天账号和「解除绑定」](images/chat_channels_linked_dingtalk_zh.png)

绑定码的有效期和权限见[总览](chat-channels.md#chat-codes-permissions)。

## 第 4 步：确认能用，开始使用

### 确认能用：在钉钉里私聊机器人，发一句「你好」或「列一下店铺」

收到回复就说明接入和绑定都成功了。

![在钉钉单聊里收到机器人的回复](images/chat_dingtalk_works_zh.png){ width="560" }

### 任务需要你选的时候，点按钮或直接回复

例如问广告花费没说时间段，机器人会把选项做成卡片上的按钮，点一下就行；也可以打字
回复编号或文字。

![任务提问：点卡片上的按钮选择](images/chat_dingtalk_demo_ask.png){ width="560" }

### 进展和结果自动发回同一个对话

任务运行中会主动汇报进度，完成后把结论和报表文件发回来；也可以随时问它「查到哪了？」。

![结果和报表文件发回同一个对话](images/chat_dingtalk_demo_results.png){ width="560" }

### 在群里用：群设置 →「机器人」→「添加机器人」，选刚发布的机器人

群需属于同一组织的内部群，之后每条消息 @ 它。只有绑定过的人能让它干活；回复和结果
群里所有人都能看到，敏感数据请私聊。进群是为了和它对话、@ 它提问；只想把任务结果发到
钉钉群，用[群机器人：钉钉](chat-bots-dingtalk.md)。

![群里 @ 机器人列店铺](images/chat_dingtalk_demo_group_stores.png){ width="560" }

![群里 @ 机器人查销售额](images/chat_dingtalk_demo_group.png){ width="560" }

## 发了消息机器人不回复

<details markdown="1"><summary><b>机器人配置开关关闭并发布后，机器人不再回复</b></summary>

钉钉开放平台「机器人」页的「机器人配置」开关关闭并发布后，组织成员无法再和机器人
对话，机器人也收不到消息；这时「设置 → 远程控制」这一行仍显示「已连接」。打开
「机器人配置」开关并点「发布」，再在钉钉里发一句消息试试。

</details>

## 平台限制

- **群里不能发文件**：钉钉不会把群里的文件交给机器人，请私聊发送。
- **CSV 等文件为什么收到的是 zip**：钉钉机器人只能发 xlsx、pdf、zip、rar、doc、docx，其他类型由 Vibe Seller 压缩后发送；单个文件上限 20 MB。
- **进度是好几条消息**：任务运行中前三次大约每 2 分钟汇报一次进度，之后每 5 分钟一次，也可以随时追问；每条进度是单独的消息，不会原地更新。
- **语音消息**：单聊发语音会使用钉钉识别出的文字；识别不出时请发文字或重发语音。
- **文件大小**：发给机器人的单个文件最大 100 MB；机器人发出的单个文件最大 20 MB。超过时请压缩或拆开再发。
