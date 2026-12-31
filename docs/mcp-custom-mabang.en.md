---
title: "Add the Mabang ERP (马帮) MCP server"
description: Add Mabang ERP — paste the address of Mabang's Personal MCP into Vibe Seller as a custom MCP server, sign in to Mabang and click Allow, and look up Mabang orders, products, stock, sales and ads in a task; expired authorization, Open API setup and common errors.
---

# Add Mabang ERP (马帮)

Mabang ERP offers an official MCP server. Once it is added, tasks can
use the data in your Mabang account directly — orders, products, stock,
sales and ads, for example.

## Step 1: Paste the config

On the computer where Vibe Seller is installed, open **Settings →
Integrations**, click **Add MCP** on the **Custom MCP servers** card and
paste the config below. It needs no key — paste it as it is:

```json
{
  "mcpServers": {
    "mabang": {
      "url": "https://gwapi.mabangerp.com/person_mcp/mcp"
    }
  }
}
```

Name it "Mabang ERP" and click **Save**.

![Pasting the Mabang config into Vibe Seller](images/custom_mcp_mabang_paste_en.png)

## Step 2: Sign in to Mabang

1. Click **Authorize**. Mabang's page opens.
2. Choose where you normally sign in to Mabang (public or private cloud)
   and sign in to Mabang ERP.
3. Check the permissions and click **Allow** (允许).

![Click Authorize](images/custom_mcp_mabang_sign_in_en.png)

Back in Vibe Seller it shows "Connected".

![Mabang MCP connected](images/custom_mcp_mabang_connected_en.png)

You authorize once; it renews itself after that.

## Step 3: Use it in a task

> Use Mabang ERP to list my shops, then show the number of orders in each
> status and the sales trend of the last 7 days. Read only; change
> nothing.

## Mabang notes

- Tasks see the same data as the Mabang account that authorized. The
  whole team shares this one authorization, so sign in with an account
  that has the right permissions.
- When the authorization includes edit permissions, tasks can also change
  data in Mabang. If you only want to look things up, write "read only;
  change nothing" in the task.
- Mabang does not provide cost or purchase prices, and masks buyers'
  names, phone numbers and addresses.
- Ask Mabang support how to enable the Personal MCP and what it costs.
- To stop using it, cancel it under **MCP 授权** (MCP authorization) in
  your Mabang ERP profile.

<details markdown="1" id="mabang-open-api">
<summary><b>Advanced: connect with the Open API (companies)</b></summary>

Companies that have purchased Mabang's Open API can connect with an
AppKey instead. This needs no sign-in and covers more APIs, but it needs
an IP whitelist, and the key reaches your whole company's data. If you
have not purchased it, contact your Mabang sales representative; it is
enabled after payment.

**1. Get the AppKey and secret**

Sign in to the [Mabang open platform](https://gwapi.mabangerp.com/web/#/login/login)
with your company's main Mabang account and open **Control Center → Developer** (控制中台 → 开发者):

1. Copy the **appKey**.
2. On the **appToken** row click **View** and copy the full secret.
3. **IPWhitelist**: on the computer where Vibe Seller is installed, open
   [myip.ipip.net](https://myip.ipip.net), enter the IP it shows and click **Save**.

!!! warning "Update the IP when it changes"
    Your IP can change after the computer or router restarts. When a task
    says "上游限制了来源 IP" (source IP restricted), repeat item 3. On a
    cloud server with a fixed IP, entering it once is enough.

![The Developer page on Mabang's open platform](images/mabang_developer_key_en.png)

**2. Paste the config**

Click **Add MCP**, put in your own AppKey and secret, and click **Save**:

```json
{
  "mcpServers": {
    "mabang": {
      "type": "streamable-http",
      "url": "https://gwapi.mabangerp.com/mcp",
      "headers": {
        "x-mabang-app-key": "your AppKey",
        "x-mabang-app-secret": "your App secret",
        "x-mabang-enabled-modules": "order_api,commodity_api,warehouse_api,system_api"
      }
    }
  }
}
```

Mabang does not check the key when you save, so a wrong key still shows
as connected. Run a small task afterwards — it is set up once that task
gets data back.

**3. Choose the modules**

`x-mabang-enabled-modules` decides which modules tasks can use. Separate
them with commas, or enter `all` for every module. Common ones:

| Module | Value |
|---|---|
| Orders | `order_api` |
| Products | `commodity_api` |
| Warehouse | `warehouse_api` |
| Purchasing | `procurement_api` |
| Logistics | `logistics_api` |
| Finance | `financial_api` |
| Shops, employees and other basics | `system_api` |
| Amazon Professional edition | `professional_api` |

Mabang's [MCP service page](https://gwapi.mabangerp.com/web/#/mcp/index)
lists the rest.

Mabang refuses a call to a module you did not enable.

**If the secret leaks**: click **Reset** under Control Center → Developer
and expire the old secret immediately (by default it keeps working for
30 days), then swap it in as in
[Changing the token](mcp-custom.md#change-token).

</details>

## FAQ

**"Authorize this on the computer Vibe Seller is installed on"**
{: #mabang-local-only }

You opened Vibe Seller on another computer or a phone. Go to the computer
it is installed on, open `http://localhost:7777` and authorize there.
After that it works from anywhere.

**"Authorization expired"**
{: #mabang-expired }

Click **Re-authorize** on the **Custom MCP servers** card and sign in to
Mabang again. It happens after you cancel the authorization in Mabang, or
when the computer has been off for a long time.

The messages below are for an Open API connection:

**A task says "上游限制了来源 IP" (source IP restricted)**
{: #mabang-ip-whitelist }

Your IP has changed, which often happens after the computer or router
restarts. On the computer where Vibe Seller is installed, open
[myip.ipip.net](https://myip.ipip.net) again, enter the new IP in **IPWhitelist** under Control Center → Developer and
click **Save**.

**A task says "请核对账号授权和接口订购权限" (check authorization and API purchase)**
{: #mabang-not-purchased }

That API has not been purchased. Control Center → Purchased APIs lists
the ones you have; ask Mabang sales to enable the missing ones.

**A task says "上游未找到应用" (application not found)**
{: #mabang-app-key-invalid }

The AppKey is wrong. Copy it again under Control Center → Developer and
swap it in as in [Changing the token](mcp-custom.md#change-token).

**Every query says "未识别上游具体原因" (cause not recognised)**
{: #mabang-unknown-error }

Check **Expiration Date** under Control Center → Developer first; if it
has passed, renew with Mabang. If not, copy the secret again and swap it
in as in [Changing the token](mcp-custom.md#change-token).

**A task says "当前连接未启用……模块" (module not enabled)**
{: #mabang-module-disabled }

Add the module named in the message to `x-mabang-enabled-modules`, add
the config again, and choose to replace when asked about the same name.
