---
description: 在钉钉里私聊或 @ 机器人，让 Vibe Seller 查数据、建任务、发结果文件：钉钉机器人的创建、接入和用法。
---

# 在钉钉里和 Vibe Seller 对话

接好机器人后，可以在钉钉单聊里直接说话，或在群里 @ 机器人，让 Vibe Seller
开任务、汇报进度、把结果发回来。机器人使用钉钉的 **Stream 模式**，
Vibe Seller 所在的电脑不需要公网地址。

用法、进度汇报和提问回答见[在聊天软件里使用 Vibe Seller](chat-channels.md)。
只想让任务结果单向发到群里，用[群机器人](chat-bots-dingtalk.md)即可。

## 在钉钉开放平台创建机器人

需要钉钉组织的开发者权限。

1. 打开 [钉钉开发者后台](https://open-dev.dingtalk.com/)，「应用开发」→「钉钉应用」
   →「创建应用」，填写应用名称和描述，保存。描述里不要用括号等符号。

   ![创建应用](images/chat_dingtalk_create.png)

2. 「添加应用能力」→「机器人」→「添加」。

   ![添加机器人能力](images/chat_dingtalk_capability.png)

3. 打开「机器人配置」开关，填名称、图标、**简介**（最多 10 个字）、**描述**、
   **消息预览图**（这几项都必填）。

   ![机器人配置](images/chat_dingtalk_robot.png)

4. **消息接收模式选「Stream 模式」**。

   ![选择 Stream 模式](images/chat_dingtalk_stream.png)

5. 点「发布」，在确认框里再点「发布」。

   ![确认发布机器人](images/chat_dingtalk_robot_publish.png)

6. 「权限管理」：**企业内机器人发消息权限**（`qyapi_robot_sendmsg`）在启用机器人后
   一般已是「已开通」。想让提问和计划确认带**按钮**，再搜索
   `Card.Instance.Write`，开通**互动卡片实例写权限**（无需审批；不是
   “AI 卡片实例写权限”）。不开也能用，问题会以编号列表发来，回复文字即可。

   ![开通互动卡片实例写权限](images/chat_dingtalk_card_permission.png)

7. 「版本管理与发布」→「创建新版本」，填版本描述，**应用可用范围**选要使用机器人
   的人（全部员工 / 部分员工 / 仅限管理员 / 仅我可见），保存。

   ![版本与可用范围](images/chat_dingtalk_version.png)

8. 点「发布」→「确认发布」。不发布版本，机器人收不到能识别发送人的消息。

   ![确认发布版本](images/chat_dingtalk_publish.png)

9. 「凭证与基础信息」里复制 **Client ID** 和 **Client Secret**。

   ![应用凭证](images/chat_dingtalk_credentials.png)

??? note "保存时报错？"

    - 应用描述含有不支持的符号（如括号）：

      ![应用描述报错](images/chat_dingtalk_err_desc.png)

    - 机器人简介、描述、消息预览图没填：

      ![机器人必填项报错](images/chat_dingtalk_err_robot.png)

    - 版本描述没填：

      ![版本描述报错](images/chat_dingtalk_err_version.png)

## 接入 Vibe Seller

1. 管理员打开「设置 → 远程控制」，钉钉一行点「接入」，
   填入 Client ID 和 Client Secret，点「保存并连接」。
2. 每个使用的人在同一处点「绑定我的账号」，把绑定码**私聊**发给机器人。

点「接入」后填写的表单：

![钉钉接入表单](images/chat_channels_form_dingtalk_zh.png)

点「绑定我的账号」后显示的绑定码（图中为示例）：

![钉钉已连接和绑定码](images/chat_channels_code_dingtalk_zh.png)

要在群里用：群设置 →「机器人」→「添加机器人」，选刚发布的机器人
（群需属于同一组织的内部群）。

## 私聊

下面用虚构的店铺演示，依次发的是：“列一下店铺”、“帮我看一下 acme-home 今天的
销售额”、“查到哪了？”、“acme-outdoor 广告花了多少？”、“把 acme-home 近7天的销售
报表发给我”、“顺便看看 acme-outdoor 有没有下架的商品”。

![钉钉私聊演示](images/chat_dingtalk_demo.gif){ width="980" }

广告花费没说时间段时，点卡片上的按钮选：

![选时间段的按钮卡片](images/chat_dingtalk_demo_ask.png){ width="560" }

结果和报表文件发回同一个对话：

![报表文件和结果](images/chat_dingtalk_demo_results.png){ width="560" }

## 群聊

群里要 @ 机器人，只有绑定过的人会得到回答，群里所有人都看得到回复。

![群里 @ 机器人列店铺](images/chat_dingtalk_demo_group_stores.png){ width="560" }

![群里 @ 机器人查销售额](images/chat_dingtalk_demo_group.png){ width="560" }

## 钉钉的限制

- **群里不能给机器人发文件**：钉钉不会把群里的文件交给机器人，请私聊发。
- **语音消息只使用钉钉识别出的文字**（仅单聊）：识别不出文字时会提示改发文字。
- **CSV 等文件会以 zip 形式收到**：钉钉机器人只能发 xlsx、pdf、zip、rar、
  doc、docx，其他类型由 Vibe Seller 压缩后发送。单个文件上限 20 MB。
- 任务运行中前三次大约每 2 分钟汇报一次进度，之后每 5 分钟一次，也可以随时追问；每条进度是单独的
  消息，不会原地更新。
- 同一个机器人不要同时接到两套 Vibe Seller 上：钉钉会把消息随机分给其中一套。
