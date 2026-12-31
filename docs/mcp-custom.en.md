---
description: Add a custom MCP server — connect an outside MCP service (e.g. Xiyou Insight, Sorftime, LingXing ERP, Mabang ERP, SellerSprite) so the AI in your tasks can use its tools. How to add one, the page for each service, good-to-know notes, FAQ, and how it differs from MCP setup.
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

## How to add one

Every service is added the same way:

1. Copy the service's MCP config. A service that uses a key usually gives
   JSON (`{"mcpServers": …}`); one you sign in to usually gives just a
   server URL. Paste either as it is.
2. In Vibe Seller open **Settings → Integrations**, click **Add MCP** on the
   **Custom MCP servers** card, paste the config, give it a **name**
   ("LingXing ERP") and click **Save**.
3. Saving connects to the service first and saves only if it connects;
   **Show tools** lists everything it offers. Some services ask you to
   sign in instead of giving you a key: click **Authorize**, sign in on
   the page that opens and allow access.
4. Name it in a task ("use Xiyou MCP…").

[Add Xiyou Insight](mcp-custom-xiyou.md) walks through these four steps
with screenshots.

## Pages for each service

| Service | What it can look up | Page |
|---|---|---|
| Xiyou Insight | Keyword search volume, ABA rank, suggested bids and more | [Add Xiyou Insight](mcp-custom-xiyou.md) |
| Sorftime | Market data for Amazon, Walmart, Shopee, Temu, TikTok Shop and 1688 | [Add Sorftime](mcp-custom-sorftime.md) |
| LingXing ERP | Inventory, listings, sales and profit in your LingXing account | [Add LingXing ERP](mcp-custom-lingxing.md) |
| Mabang ERP | Orders, products, stock, sales and ads in your Mabang account | [Add Mabang ERP](mcp-custom-mabang.md) |
| SellerSprite | Amazon's public product, keyword, category and review data | [Add SellerSprite](mcp-custom-sellersprite.md) |

Other services work the same way: look for an "MCP setup", "MCP config"
or "Claude Code config" page and copy the `{"mcpServers": …}` block.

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

**It says a header still has the sample text**
{: #sample-header }

You pasted the sample from the service's docs, with its "your token here"
text still in place. Copy the config with your real token from the
service's console.

**It says to remove `oauth` from the config**
{: #oauth-sign-in }

Remove the `oauth` entry, keep the address, and save again. If the
service needs you to sign in, **Authorize** appears.

**"Authorize this on the computer Vibe Seller is installed on"**
{: #sign-in-local-only }

You can only authorize on the computer Vibe Seller is installed on, at
`http://localhost:7777`. After that it works from anywhere.

**"Authorization expired"**
{: #sign-in-expired }

Click **Re-authorize** and sign in again. It normally renews itself; you
only need this after cancelling the authorization at the service, or when
the computer has been off for a long time.

**It says the config has a `${…}` variable**
{: #config-variable }

Replace the `${…}` with the real token and save again.

**Changing the token**
{: #change-token }

Copy the config from the service again, click **Add MCP** and paste it;
when asked about the existing name, choose to replace.

**A task doesn't use it**

Name it in the task with the name you gave it ("use Xiyou MCP…").
