---
title: "Add the LingXing ERP (领星) MCP server"
description: Add LingXing ERP — turn on MCP in LingXing and copy its config, paste it into Vibe Seller as a custom MCP server, and look up LingXing inventory, listings, sales and profit in a task; data scope, write access and key problems.
---

# Add LingXing ERP (领星)

LingXing ERP offers an official MCP server. Once it is added, tasks can
look up the data in your LingXing account directly — inventory,
listings, sales and profit, for example.

!!! warning "Needs a paid LingXing account"
    A free LingXing account does not show the Open Interface menu. Ask
    LingXing to enable it first.

## Step 1: Turn on MCP in LingXing

As the LingXing super admin, open **Settings → Business Configuration →
Basic → Open Interface** (设置 → 业务配置 → 基础 → 开放接口). The first visit
asks for a notification email; enter it and click **Enter the open
interface backend**. On the **MCP** row click **Edit**, choose **On**
and save.

![The MCP switch on LingXing's Open Interface page](images/lingxing_mcp_switch_en.png)

## Step 2: Copy the JSON config from LingXing

Open **AI Assistant** (top right), click **MCP**, scroll to the bottom,
expand **Advanced: JSON configuration** and click **Copy JSON**.

![The JSON config in LingXing's AI Assistant](images/lingxing_mcp_json_en.png)

## Step 3: Paste it into Vibe Seller

In **Settings → Integrations**, click **Add MCP** on the **Custom MCP
servers** card, paste what you copied as it is (no edits needed), name it
"LingXing ERP (Amazon ads, orders, stock)" and click **Save**.
The name tells the AI what the service does, so saying it there makes
tasks much more likely to use it.

![Pasting the LingXing config into Vibe Seller](images/custom_mcp_lingxing_paste_en.png)

After saving, click **Test**, then **Show tools**: you see 4 tools, such
as help, search and action. That is expected: LingXing keeps its
thousand-plus business tools behind these entry points, and a task looks
up the tool it needs before calling it.

![LingXing MCP connected](images/custom_mcp_lingxing_connected_en.png)

!!! warning "A successful save does not mean the key is right"
    LingXing does not check the key when you save, so a wrong key still
    shows as connected. After saving, run a small task first — it is set
    up once that task gets data back.

## Step 4: Use it in a task

> Use LingXing to show which marketplaces sold anything in the last 7
> days, with units and sales, and the FBA available stock of the 5
> best sellers. Read only; change nothing.

## LingXing notes

!!! warning "Tasks can also change data in LingXing"
    LingXing's MCP can create and update data as well as read it, with
    the permissions of the account the key was copied from. If the AI
    should only read, create an account without write permission under
    Role Management (角色管理) and copy the key from it. LingXing's MCP
    page also offers **Enable approval**.

- That account also decides which stores a task can see.
- Pulling a lot of data takes a while.
- If the key leaks, click **Reset** on the **Access key** row under
  AI Assistant → MCP in LingXing, then swap it in as in
  [Changing the token](mcp-custom.md#change-token).

## FAQ

**A task says LingXing's "MCP Key无效或已失效" (MCP key invalid or expired)**
{: #lingxing-key-invalid }

The LingXing key is mistyped, or a new one was generated in LingXing.
Copy the key again under AI Assistant → MCP in LingXing and swap
it in as in [Changing the token](mcp-custom.md#change-token).
