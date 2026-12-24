---
description: 'Connect Vibe Seller to DSH (DeepSeek Harness): turn on Connectors, add an MCP server with the address and API key, test the connection, then check, change or remove it.'
---

# Connect Vibe Seller to DSH

Once it's connected, you can ask DSH (DeepSeek Harness) to create Vibe Seller
tasks, follow their progress and answer their questions.

Two things to get ready first:

1. An API key — see [First: create an API key](mcp.md#first-create-an-api-key).
   Right after you create it, the dialog shows your server address and the
   ready-made values for DSH;

    ![The DSH card in the dialog](images/mcp_dsh_00_dialog_en.png)

2. The DSH desktop app, installed and signed in, from
   [deepseek.com/download](https://www.deepseek.com/en/download/).

## Connect

=== "In the app"

    1. Open **Plugins** in the left column, scroll to **Experimental plugins**
       and turn on **Connectors**.

        ![The Connectors switch](images/mcp_dsh_01_enable_connectors_en.png)

    2. The Plugins page now has a **Connectors** tab. Open it and click
       **Add MCP server**.

        ![The Add MCP server button](images/mcp_dsh_02_add_server_en.png)

    3. Fill in the form, then click **Save**. Every value to copy is in the
       dialog, each with its own copy button.

        | Field in DSH | What to enter | Example (fake) |
        |---|---|---|
        | Name | **Name** from the dialog | `vibe-seller` |
        | Connection | **URL** | — |
        | URL | **URL** from the dialog | `http://192.168.1.10:7777/api/mcp` |
        | Authentication | **Bearer token** | — |
        | Token | **Token** from the dialog, without `Bearer` | `vst_AbC123xYz` |

        ![The empty form](images/mcp_dsh_03_form_en.png)

    4. `vibe-seller` now appears in the list, already switched on. To check
       the connection first, click the gear on that row and use the
       connection test button.

## Check that it works

Start a new session and ask: "How many stores does vibe-seller have?" If DSH
lists your stores, you're connected.

## Change or remove

To switch it off for a while, turn off the switch in the list. To change the
address or key, click the gear on the `vibe-seller` row and save. Delete it
from the same page and confirm.

## Next

See [things you can ask](mcp.md) and the step-by-step [examples](examples.md).
