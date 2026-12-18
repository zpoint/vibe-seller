---
title: "添加领星 ERP MCP"
description: 添加领星 ERP：在领星启用 MCP 并复制配置，粘贴到 Vibe Seller 的自定义 MCP，在任务里查询领星的库存、Listing、销售和利润；数据范围、查询频率和密钥问题。
---

# 添加领星 ERP

领星 ERP 提供官方 MCP。接入后，任务可以直接查询领星里的数据，例如库存、
Listing、销售和利润。

!!! warning "需要领星付费账号"
    领星的 MCP 只对付费账号开放。先由领星的超级管理员在「设置 → 业务配置 →
    开放接口 → MCP」中启用 MCP。

## 第一步：在领星复制 MCP 配置

在领星 ERP 里打开 **AI 助手**，点 **MCP**，再点 **复制 JSON**。复制出来的
配置形如：

```json
{
  "mcpServers": {
    "LingXing-MCP": {
      "type": "streamableHttp",
      "url": "https://openmcp.lingxing.com/mcp-servers/lingxing-mcp",
      "headers": { "X-Mcp-Key": "你的领星 MCP 密钥" }
    }
  }
}
```

如果点的是 **复制密钥**，就把上面这段里的「你的领星 MCP 密钥」换成复制到的
密钥，再整段使用。

## 第二步：粘贴到 Vibe Seller

和[西柚洞察](mcp-custom-xiyou.md)一样：在「设置 → 集成」的 **自定义 MCP** 卡片点 **添加 MCP**，
粘贴配置，**名称**填「领星」，点 **保存**。

保存后列出的工具只有 help、search、action 等几个。这是正常的：领星把上千个
业务工具放在这几个入口后面，任务会先查到要用的工具再调用。

!!! warning "保存成功不代表密钥正确"
    领星在保存这一步不检查密钥，密钥填错也会显示连接成功。保存后先跑一个
    小任务试一下，能查到数据才算接好。

## 第三步：在任务里使用

> 用领星查一下美国站最近 7 天销量最高的 5 个 ASIN，列出销量、销售额和
> FBA 可售库存。

## 领星须知

- 任务能查到的数据，和复制密钥的那个领星账号在 ERP 里能看到的一致。只想让
  任务看部分店铺，就用一个只有这些店铺权限的领星账号复制密钥。
- 领星限制查询频率（每秒 1 次），一次查很多数据时会慢一些。
- 密钥泄露了，到领星「AI 助手 → 管理 MCP」重新生成，再按下面
  [怎么换 Token](mcp-custom.md#change-token) 换掉。

## 常见问题

**任务里提示领星「MCP Key无效或已失效」**
{: #lingxing-key-invalid }

领星密钥填错，或已在领星重新生成。到领星「AI 助手 → 管理 MCP」重新复制
密钥，按 [怎么换 Token](mcp-custom.md#change-token) 换掉。
