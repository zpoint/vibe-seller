---
description: 在企业微信里和 Vibe Seller 机器人对话：创建智能机器人、选长连接、接入并绑定账号，私聊和群聊里下达任务。
---

# 在企业微信里和机器人对话

下面的界面为企业微信电脑端。机器人使用「长连接」，不需要公网地址或域名。
用法示例见[总览](chat-channels.md#怎么用)。

## 第 1 步：创建智能机器人

左侧栏进入「智能机器人 → 创建机器人」。默认是「普通模式」，要改选
**API 模式**。

![创建智能机器人](images/chat_wecom_create.png)

## 第 2 步：选长连接，复制 Bot ID 和 Secret

- 连接方式选**使用长连接**；
- Secret 点「点击获取」；
- **名称和简介都是必填**，缺一个无法保存。简介可以直接用：
  `在聊天里管理 Vibe Seller 任务`

![长连接与密钥](images/chat_wecom_longconn.png)

保存前把 **Bot ID** 和 **Secret** 复制下来。

## 第 3 步：在 Vibe Seller 里接入

打开 **设置 → 远程控制**，在企业微信一行点「接入」，
填入 Bot ID 和 Secret，点「保存并连接」。状态变为「已连接」即可（需要管理员）。

点「接入」后填写的表单：

![企业微信接入表单](images/chat_channels_form_wecom_zh.png)

## 第 4 步：绑定自己的账号

每位要使用机器人的同事各绑定一次：

1. 在 Vibe Seller 里点「绑定我的账号」，得到一个绑定码；
2. 在企业微信「通讯录 → 智能机器人」里找到机器人，点「发消息」，把绑定码发给它。

点「绑定我的账号」后显示的绑定码（图中为示例）：

![企业微信已连接和绑定码](images/chat_channels_code_wecom_zh.png)

![在通讯录里找到机器人](images/chat_wecom_contacts.png)

绑定码的有效期和权限见[总览](chat-channels.md#接入和绑定)。

语音消息只使用企业微信转出的文字（仅私聊支持）；没有转出文字时，机器人会提示改发文字。

## 使用演示

下面用虚构的店铺演示私聊：列店铺、查今天的销售额和进度、查广告花费（机器人发来
选时间段的按钮卡片）、要销售报表、查下架商品。

![企业微信私聊演示](images/chat_wecom_demo.gif){ width="560" }

广告花费没说时间段时，点卡片上的按钮选：

![选时间段的按钮卡片](images/chat_wecom_demo_ask.png){ width="560" }

结果和报表文件发回同一个对话：

![报表文件和结果](images/chat_wecom_demo_results.png){ width="560" }

## 群聊

把机器人添加到群里（机器人详情页「添加到群聊」），提问时 **@ 机器人**。

![群聊里 @ 机器人](images/chat_wecom_demo_group.png){ width="480" }

<details markdown="1"><summary><b>群里怎么发文件？</b></summary>

企业微信不支持在群里把文件发给机器人，请私聊发送。

</details>
