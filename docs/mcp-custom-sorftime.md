---
title: "添加 Sorftime MCP"
description: 添加 Sorftime：开通 Sorftime MCP 服务、拿到密钥、粘贴到 Vibe Seller 的自定义 MCP，保存后检查工具列表，然后在任务里查询亚马逊等平台的市场数据。
---

# 添加 Sorftime

Sorftime 提供官方 MCP。接入后，任务可以直接查询 Sorftime 的跨境电商市场数据，
例如热销产品、市场趋势、产品详情、买家评论和关键词，覆盖亚马逊 14 个站点、
沃尔玛美国站、Shopee、Temu、TikTok Shop 和 1688。

!!! warning "需要开通 Sorftime MCP 服务"
    Sorftime MCP 在 Sorftime 开放数据平台开通：注册后可以免费体验，正式使用要
    购买开通。

## 第一步：拿到 Sorftime MCP 密钥

登录 [Sorftime 开放数据平台](https://open.sorftime.com/mcp)，激活 MCP 服务，
复制 MCP 密钥（Account-SK）。

## 第二步：粘贴到 Vibe Seller

在「设置 → 集成」的 **自定义 MCP** 卡片点 **添加 MCP**，粘贴下面这段配置，
把「你的 Sorftime MCP 密钥」换成刚复制的密钥（`Bearer` 和空格保留），**名称**
填「Sorftime」，点 **保存**：

```json
{
  "mcpServers": {
    "sorftime": {
      "url": "https://mcp.sorftime.com/",
      "headers": { "Authorization": "Bearer 你的 Sorftime MCP 密钥" }
    }
  }
}
```

Sorftime 页面上给的整段 JSON（地址里带 `?key=`）直接粘贴也可以。

!!! warning "保存后看一眼工具列表"
    Sorftime 在保存这一步不会拒绝错误的密钥。点 **查看工具**：列出的是
    Sorftime 的数据工具才算接好；如果只有一个 **NotAuthorization**（授权失败），
    说明密钥不对或 MCP 服务还没开通，见
    [只有 NotAuthorization](#sorftime-not-authorized)。

## 第三步：在任务里使用

> 用 Sorftime 查一下美国站 bamboo cutting board 类目热销前 10 的产品，列出
> 价格、月销量和评分。

## 常见问题

**Sorftime 的工具列表只有 NotAuthorization**
{: #sorftime-not-authorized }

Sorftime 没认出这个密钥：密钥复制不完整、填错，或者 MCP 服务还没开通或已到期。
到 [Sorftime 开放数据平台](https://open.sorftime.com/mcp) 检查服务状态，重新复制
密钥，按 [怎么换 Token](mcp-custom.md#change-token) 换掉。
