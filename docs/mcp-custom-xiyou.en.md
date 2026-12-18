---
title: "Add the Xiyou Insight MCP server"
description: Add Xiyou Insight — copy its MCP config from the Xiyou Insight platform, paste it into Vibe Seller as a custom MCP server, let Save check the connection, then use it in a task to look up keyword data.
---

# Add Xiyou Insight

Xiyou Insight (西柚洞察) offers an MCP server. Once it is added, tasks can call
its keyword tools to look up search volume, ABA rank, suggested bids (CPC) and more.

## Step 1: Copy the MCP config from the service

Sign in to the [Xiyou Insight platform](https://platform.xydc.com/docs/mcp-access)
and open Console → MCP credentials (MCP 凭证管理). Create an MCP token if
you have none, then click **复制配置** (copy config) on its row:

![Xiyou Insight console: the MCP credentials page and its copy-config button](images/custom_mcp_xydc_console_zh.png)

What you copy is a block of JSON like:

```json
{
  "mcpServers": {
    "xydc-mcp": {
      "url": "https://mcp.xydc.com/mcp",
      "headers": { "Authorization": "Bearer <your MCP token>" }
    }
  }
}
```

## Step 2: Paste it into Vibe Seller

In Vibe Seller open **Settings → Integrations**, scroll to the **Custom
MCP servers** card at the bottom and click **Add MCP**:

![The Custom MCP servers card in Settings → Integrations](images/custom_mcp_card_empty_en.png)

Paste what you copied and click **Save**:

![Pasting Xiyou Insight's MCP config](images/custom_mcp_paste_en.png)

- A whole "install this MCP for me, here is my token {…}" blurb is fine —
  the text around the JSON is ignored.
- Give it a **name** you'll recognise, e.g. "Xiyou MCP". Later, say
  "use Xiyou MCP…" in a task and the AI knows which tools you mean.
- Pasting just the URL (Xiyou's 复制链接) works too.

## Step 3: Saving checks the connection

**Save** connects to the service first. It is saved only if it
connects, and then shows "Connected to xiyou-insight — 62 tools"; if it
can't connect you see why and nothing is saved. **Show tools** lists
everything the service offers:

![Connected, listing Xiyou Insight's tools](images/custom_mcp_connected_en.png)

## Step 4: Use it in a task

Just say so when you create a task:

> Use Xiyou Insight to look up last week's search volume, ABA rank and
> suggested bid (CPC) for the keyword *yoga mat* in the US, put them in
> a small table, and say which Xiyou tool the data came from.

While it runs, the conversation shows a "Used Xydc" step; open it to
see which of its tools ran (here, Get keyword info):

![The task calls Xiyou Insight's keyword tool and builds the table](images/custom_mcp_task_result_zh.png)
