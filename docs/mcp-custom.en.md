---
description: Add a custom MCP server — connect an outside MCP service (e.g. Xiyou Insight keyword data, Sorftime, LingXing ERP, SellerSprite) so the AI in your tasks can use its tools. Copy the config, paste and save, use it in a task; connecting Sorftime's, LingXing ERP's and SellerSprite's MCP; and how it differs from MCP setup.
---

# Add a Custom MCP Server

Many data services offer MCP (a common way for an AI to call outside
tools): keyword and competitor data, category research, ERP data, translation,
your own internal systems… Add such a service as a **custom MCP
server** and every task in Vibe Seller can call its tools. With Xiyou
Insight (西柚洞察) added, for example, you just say "use Xiyou to look up
last week's search volume for *yoga mat* in the US" and the AI calls
Xiyou's keyword tool to fetch it.

## Two directions — don't mix them up

Vibe Seller works with MCP in two directions, set up in different places:

| | Add a custom MCP server (this page) | [MCP setup](mcp.md) |
|---|---|---|
| Who calls whom | Vibe Seller's tasks **call an outside service** | An outside AI tool **calls Vibe Seller** |
| Example | A task pulls keyword data from Xiyou Insight | Codex asks Vibe Seller to create a task |
| Where to set it up | Settings → Integrations → Custom MCP servers | Settings → Integrations → API Key, then in the outside tool |
| What you need | The service's MCP config (with its token) | A Vibe Seller API key (starts with `vst_`) |

In one line: **to give Vibe Seller a new ability, add a custom MCP
server; to drive Vibe Seller from another AI tool, see MCP setup.**

## Example: Xiyou Insight

### Step 1: Copy the MCP config from the service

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

Other services work the same way: look for an "MCP setup", "MCP config"
or "Claude Code config" page and copy the `{"mcpServers": …}` block.

### Step 2: Paste it into Vibe Seller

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

### Step 3: Saving checks the connection

**Save** connects to the service first. It is saved only if it
connects, and then shows "Connected to xiyou-insight — 62 tools"; if it
can't connect you see why and nothing is saved. **Show tools** lists
everything the service offers:

![Connected, listing Xiyou Insight's tools](images/custom_mcp_connected_en.png)

### Step 4: Use it in a task

Just say so when you create a task:

> Use Xiyou Insight to look up last week's search volume, ABA rank and
> suggested bid (CPC) for the keyword *yoga mat* in the US, put them in
> a small table, and say which Xiyou tool the data came from.

While it runs, the conversation shows a "Used Xydc" step; open it to
see which of its tools ran (here, Get keyword info):

![The task calls Xiyou Insight's keyword tool and builds the table](images/custom_mcp_task_result_zh.png)

## Connect Sorftime

Sorftime offers an official MCP server. Once it is added, tasks can look
up Sorftime's cross-border market data directly — best-selling
products, market trends, product details, buyer reviews and keywords —
for 14 Amazon marketplaces, Walmart US, Shopee, Temu, TikTok Shop and
1688.

!!! warning "Sorftime MCP has to be activated"
    Sorftime MCP is activated on the Sorftime open data platform: you
    can try it for free after signing up, and buy it for continued use.

### Step 1: Get your Sorftime MCP key

Sign in to the [Sorftime open data platform](https://open.sorftime.com/mcp),
activate the MCP service and copy your MCP key (Account-SK).

### Step 2: Paste it into Vibe Seller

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

### Step 3: Use it in a task

> Use Sorftime to list the top 10 best-selling products in the
> *bamboo cutting board* category in the US, with price, monthly sales
> and rating.

## Connect LingXing ERP (领星)

LingXing ERP offers an official MCP server. Once it is added, tasks can
look up the data in your LingXing account directly — inventory,
listings, sales and profit, for example.

!!! warning "Needs a paid LingXing account"
    LingXing's MCP is available to paid accounts only. A LingXing super
    admin first turns MCP on under Settings → Business Configuration →
    Open API → MCP (设置 → 业务配置 → 开放接口 → MCP).

### Step 1: Copy the MCP config from LingXing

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

### Step 2: Paste it into Vibe Seller

Same as for Xiyou Insight: in **Settings → Integrations**, click **Add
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

### Step 3: Use it in a task

> Use LingXing to find the 5 best-selling ASINs in the US over the last
> 7 days, with units sold, sales and FBA available stock.

### LingXing notes

- A task sees the same data as the LingXing account the key was copied
  from sees in the ERP. To limit a task to some stores, copy the key
  from a LingXing account that only has access to those stores.
- LingXing limits how often it can be queried (once per second), so
  pulling a lot of data takes a while.
- If the key leaks, generate a new one under AI Assistant → Manage MCP
  (AI 助手 → 管理 MCP) in LingXing, then swap it in as in
  [Changing the token](#change-token).

## Connect SellerSprite (卖家精灵)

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

### Step 1: Copy your SellerSprite MCP key

Sign in to SellerSprite, open MCP → Key management (密钥管理) at the top
([direct link](https://www.sellersprite.com/v3/mcp-manager?tab=keys))
and click **Copy key** (复制密钥).

### Step 2: Paste it into Vibe Seller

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

### Step 3: Use it in a task

> Use SellerSprite to find keywords related to *under sink organizer* in
> the US, list the top 20 by search volume, and show their purchase rate
> and competition.

### SellerSprite notes

- You pay per call: each successful data lookup a task makes counts as
  1 call, reviews count 1 call per 20, and failed lookups are free. One
  task can make many calls, so before a batch of ASINs or keywords,
  check what is left under MCP → Usage (用量信息) on the SellerSprite
  site.
- Each key can make only so many calls per minute, and everything that
  shares a key shares that limit. For a team, give Vibe Seller a key of
  its own in Key management — its usage is then easy to see too.

## Good to know

- Only an admin can add, turn off or delete servers.
- Once added, every user's tasks can use it, scheduled ones included;
  changes apply from a task's next run.
- **Turn off** a server to pause it — no need to delete it.
- Only add services you trust: when a task calls one of its tools, what
  the call carries (keywords, say) goes to that service and is billed by
  its rules.

## FAQ

**Saving says "the token is wrong or no longer valid"**
{: #token-invalid }

The token is mistyped, deleted or switched off, or your plan with the
service has run out. Check it in the service's console, copy the config
again and paste it.

**A task says LingXing's "MCP Key无效或已失效" (MCP key invalid or expired)**
{: #lingxing-key-invalid }

The LingXing key is mistyped, or a new one was generated in LingXing.
Copy the key again under AI Assistant → Manage MCP in LingXing and swap
it in as in [Changing the token](#change-token).

**It says a header still has the sample text**
{: #sample-header }

You pasted the sample from the service's docs, with its "your token here"
text still in place. Copy the config with your real token from the
service's console.

**It says the service needs an OAuth sign-in**
{: #oauth-sign-in }

Tasks run on their own, so nobody is there to authorize. Use the
token / API key option the service offers instead.

**It says the config has a `${…}` variable**
{: #config-variable }

Replace the `${…}` with the real token and save again.

**Changing the token**
{: #change-token }

Copy the config from the service again, click **Add MCP** and paste it;
when asked about the existing name, choose to replace.

**A task doesn't use it**

Name it in the task with the name you gave it ("use Xiyou MCP…").

**Sorftime's tool list shows only NotAuthorization**
{: #sorftime-not-authorized }

Sorftime did not recognise the key: it was copied incompletely or
mistyped, or the MCP service isn't active yet or has expired. Check the
service on the [Sorftime open data platform](https://open.sorftime.com/mcp),
copy the key again and swap it in as in
[Changing the token](#change-token).
