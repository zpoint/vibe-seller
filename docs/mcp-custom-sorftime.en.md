---
title: "Add the Sorftime MCP server"
description: Add Sorftime — activate the Sorftime MCP service, get your key, paste it into Vibe Seller as a custom MCP server, check the tool list, then look up market data for Amazon and other platforms in a task.
---

# Add Sorftime

Sorftime offers an official MCP server. Once it is added, tasks can look
up Sorftime's cross-border market data directly — best-selling
products, market trends, product details, buyer reviews and keywords —
for 14 Amazon marketplaces, Walmart US, Shopee, Temu, TikTok Shop and
1688.

!!! warning "Sorftime MCP has to be activated"
    Sorftime MCP is activated on the Sorftime open data platform: you
    can try it for free after signing up, and buy it for continued use.

## Step 1: Get your Sorftime MCP key

Sign in to the [Sorftime open data platform](https://open.sorftime.com/mcp),
activate the MCP service and copy your MCP key (Account-SK).

## Step 2: Paste it into Vibe Seller

In **Settings → Integrations**, click **Add MCP** on the **Custom MCP
servers** card and paste the config below with `<your Sorftime MCP key>`
replaced by the key you copied (keep `Bearer` and the space). Name it
"Sorftime" and click **Save**:

```json
{
  "mcpServers": {
    "sorftime": {
      "url": "https://mcp.sorftime.com/",
      "headers": { "Authorization": "Bearer <your Sorftime MCP key>" }
    }
  }
}
```

The whole JSON block Sorftime's own page gives you (with `?key=` in the
address) works too.

!!! warning "Check the tool list after saving"
    Sorftime does not refuse a wrong key when you save. Click **Show
    tools**: the server is set up when it lists Sorftime's data tools.
    If the only tool is **NotAuthorization** (授权失败), the key is wrong
    or the MCP service isn't active yet — see
    [Only NotAuthorization](#sorftime-not-authorized).

## Step 3: Use it in a task

> Use Sorftime to list the top 10 best-selling products in the
> *bamboo cutting board* category in the US, with price, monthly sales
> and rating.

## FAQ

**Sorftime's tool list shows only NotAuthorization**
{: #sorftime-not-authorized }

Sorftime did not recognise the key: it was copied incompletely or
mistyped, or the MCP service isn't active yet or has expired. Check the
service on the [Sorftime open data platform](https://open.sorftime.com/mcp),
copy the key again and swap it in as in
[Changing the token](mcp-custom.md#change-token).
