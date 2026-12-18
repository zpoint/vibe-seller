---
title: "Add the LingXing ERP (领星) MCP server"
description: Add LingXing ERP — turn on MCP in LingXing and copy its config, paste it into Vibe Seller as a custom MCP server, and look up LingXing inventory, listings, sales and profit in a task; data scope, query rate and key problems.
---

# Add LingXing ERP (领星)

LingXing ERP offers an official MCP server. Once it is added, tasks can
look up the data in your LingXing account directly — inventory,
listings, sales and profit, for example.

!!! warning "Needs a paid LingXing account"
    LingXing's MCP is available to paid accounts only. A LingXing super
    admin first turns MCP on under Settings → Business Configuration →
    Open API → MCP (设置 → 业务配置 → 开放接口 → MCP).

## Step 1: Copy the MCP config from LingXing

In LingXing ERP open **AI Assistant** (AI 助手), click **MCP**, then
**Copy JSON** (复制 JSON). What you copy looks like:

```json
{
  "mcpServers": {
    "LingXing-MCP": {
      "type": "streamableHttp",
      "url": "https://openmcp.lingxing.com/mcp-servers/lingxing-mcp",
      "headers": { "X-Mcp-Key": "<your LingXing MCP key>" }
    }
  }
}
```

If you clicked **Copy key** (复制密钥) instead, put that key in place of
`<your LingXing MCP key>` above and use the whole block.

## Step 2: Paste it into Vibe Seller

Same as for [Xiyou Insight](mcp-custom-xiyou.md): in **Settings → Integrations**, click **Add
MCP** on the **Custom MCP servers** card, paste the config, name it
"LingXing" and click **Save**.

The saved server lists only a few tools — help, search, action and the
like. That is expected: LingXing keeps its thousand-plus business tools
behind these entry points, and a task looks up the tool it needs before
calling it.

!!! warning "A successful save does not mean the key is right"
    LingXing does not check the key when you save, so a wrong key still
    shows as connected. After saving, run a small task first — it is set
    up once that task gets data back.

## Step 3: Use it in a task

> Use LingXing to find the 5 best-selling ASINs in the US over the last
> 7 days, with units sold, sales and FBA available stock.

## LingXing notes

- A task sees the same data as the LingXing account the key was copied
  from sees in the ERP. To limit a task to some stores, copy the key
  from a LingXing account that only has access to those stores.
- LingXing limits how often it can be queried (once per second), so
  pulling a lot of data takes a while.
- If the key leaks, generate a new one under AI Assistant → Manage MCP
  (AI 助手 → 管理 MCP) in LingXing, then swap it in as in
  [Changing the token](mcp-custom.md#change-token).

## FAQ

**A task says LingXing's "MCP Key无效或已失效" (MCP key invalid or expired)**
{: #lingxing-key-invalid }

The LingXing key is mistyped, or a new one was generated in LingXing.
Copy the key again under AI Assistant → Manage MCP in LingXing and swap
it in as in [Changing the token](mcp-custom.md#change-token).
