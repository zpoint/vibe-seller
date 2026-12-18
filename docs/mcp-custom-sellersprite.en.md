---
title: "Add the SellerSprite (卖家精灵) MCP server"
description: Add SellerSprite — buy SellerSprite MCP, copy your key, paste it into Vibe Seller as a custom MCP server, and look up public Amazon product, keyword and category data in a task; billing and call limits.
---

# Add SellerSprite (卖家精灵)

SellerSprite offers an official MCP server. Once it is added, tasks can
look up Amazon's public market and competitor data directly: product
details and sales estimates, keyword and ABA data, category markets,
competitor reviews, Keepa price history and more, for 10 marketplaces —
US, JP, UK, DE, FR, IT, ES, CA, IN and MX. It cannot see your own
store's orders, ads or inventory.

!!! warning "SellerSprite MCP is bought separately"
    SellerSprite MCP is a separate purchase (monthly, yearly or a top-up
    pack, counted in calls); you don't need a SellerSprite membership
    first. Buy it and check usage under **MCP** at the top of the
    SellerSprite site.

## Step 1: Copy your SellerSprite MCP key

Sign in to SellerSprite, open MCP → Key management (密钥管理) at the top
([direct link](https://www.sellersprite.com/v3/mcp-manager?tab=keys))
and click **Copy key** (复制密钥).

## Step 2: Paste it into Vibe Seller

In **Settings → Integrations**, click **Add MCP** on the **Custom MCP
servers** card and paste the config below with `<your SellerSprite MCP
key>` replaced by the key you copied. Name it "SellerSprite" and click
**Save**:

```json
{
  "mcpServers": {
    "ss_mcp": {
      "url": "https://mcp.sellersprite.com/mcp",
      "headers": { "secret-key": "<your SellerSprite MCP key>" }
    }
  }
}
```

Saving checks the key: a wrong key shows "the token is wrong or no
longer valid" and nothing is saved.

## Step 3: Use it in a task

> Use SellerSprite to find keywords related to *under sink organizer* in
> the US, list the top 20 by search volume, and show their purchase rate
> and competition.

## SellerSprite notes

- You pay per call: each successful data lookup a task makes counts as
  1 call, reviews count 1 call per 20, and failed lookups are free. One
  task can make many calls, so before a batch of ASINs or keywords,
  check what is left under MCP → Usage (用量信息) on the SellerSprite
  site.
- Each key can make only so many calls per minute, and everything that
  shares a key shares that limit. For a team, give Vibe Seller a key of
  its own in Key management — its usage is then easy to see too.
