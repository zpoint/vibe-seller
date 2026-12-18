---
title: "添加西柚洞察 MCP"
description: 添加西柚洞察：在西柚洞察开放平台复制 MCP 配置，粘贴到 Vibe Seller 的自定义 MCP，保存时自动检查连接，然后在任务里用它查关键词数据。
---

# 添加西柚洞察

西柚洞察提供 MCP 服务。接入后，任务可以直接调用它的关键词工具，查搜索量、
ABA 排名和建议竞价（CPC）等数据。

## 第一步：在服务商那里复制 MCP 配置

登录[西柚洞察开放平台](https://platform.xydc.com/docs/mcp-access)，进入
「控制台 → MCP 凭证管理」。没有 Token 就先点「创建 MCP Token」，然后在
Token 那一行点 **复制配置**：

![西柚洞察控制台：MCP 凭证管理页，「复制配置」按钮](images/custom_mcp_xydc_console_zh.png)

复制出来的是一段 JSON，形如：

```json
{
  "mcpServers": {
    "xydc-mcp": {
      "url": "https://mcp.xydc.com/mcp",
      "headers": { "Authorization": "Bearer 你的 MCP Token" }
    }
  }
}
```

## 第二步：粘贴到 Vibe Seller

打开 Vibe Seller 的「设置 → 集成」，滚到最下面的 **自定义 MCP** 卡片，点击
**添加 MCP**：

![「设置 → 集成」里的自定义 MCP 卡片](images/custom_mcp_card_empty_zh.png)

把刚才复制的内容粘贴进去，点 **保存**：

![粘贴西柚洞察的 MCP 配置](images/custom_mcp_paste_zh.png)

- 西柚「复制接入」给的整段文字（「帮我安装西柚洞察 MCP……」）直接贴就行，
  多出来的文字会被忽略。
- **名称**填一个好认的名字，例如「西柚MCP」。以后在任务里说“用西柚MCP……”，
  AI 就知道该用它。
- 只粘贴西柚「复制链接」给的网址也行。

## 第三步：保存时自动检查连接

点 **保存** 后会先连接这个服务：连得上才保存，并显示「已连接 xiyou-insight，
共 62 个工具」；连不上会提示原因，不会保存。点 **查看工具** 可以看到全部工具：

![连接成功，列出西柚洞察的工具](images/custom_mcp_connected_zh.png)

## 第四步：在任务里使用

新建任务时直接说要用它：

> 用西柚洞察查一下美国站关键词 yoga mat 最近一周的搜索量、ABA 排名和建议
> 竞价（CPC），整理成一个小表格，并注明数据来自西柚洞察的哪个工具。

任务执行时，对话里会出现「使用 Xydc」这一步，展开能看到调用了它的哪个
工具（这里是 Get keyword info）：

![任务调用西柚洞察的关键词工具并整理成表格](images/custom_mcp_task_result_zh.png)
