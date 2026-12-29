---
description: 'Steps to create a WeCom group bot: the internal-group rule, where the Message Push entry lives, copying the webhook URL, plus rate, size and file limits.'
---

# Chat bots: WeCom (企业微信)

**A chat bot posts task results to a WeCom group**: it only sends outward; once set up, the AI in a task can use it for conclusions and reports.
To give Vibe Seller instructions and get replies in the chat, use
[Remote Control](chat-channels.md); it is set up under **Settings → Remote Control**.

How Remote Control, chat bots and the office-suite CLIs compare: see the
[comparison](chat-channels.md#chat-integrations).

## Create the chat bot in a WeCom group

1. Open the WeCom **desktop** client (mobile works too) and enter the
   group that should receive the messages. Only **internal groups**
   support bots — external groups (ones with WeChat contacts) have no
   add entry at all, and a group set to "managed solely by the group
   owner" hides the entry from regular members.
2. Click **··· (More) → Message Push → Add** at the top right and
   choose "create a new bot" (older clients call it "Add group bot").
3. Name it, click add, then **copy the address**. It looks like:

    ```
    https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx
    ```

4. Optional: "publish to the company" so colleagues can add the same
   bot to their own groups.

Official docs: [How to set up Message Push](https://open.work.weixin.qq.com/help2/pc/14931) · [Message Push configuration](https://developer.work.weixin.qq.com/document/path/91770)

Good to know:

- Each bot sends at most **20 messages per minute**.
- Text up to 2 KB, markdown up to 4 KB (a reduced syntax: headings,
  bold, links, inline code, quotes, three font colours — no tables).
- Files from 5 bytes up to 20 MB (uploaded first, the material is valid
  for 3 days).
- If the group has "mute all" enabled, messages are accepted but **never
  shown**.

## Add the chat bot in Vibe Seller

1. Open Vibe Seller, go to **Settings → Integrations → Chat bots**, and
   click **Add Bot**;
2. Enter a **name** (e.g. "Ops alerts") and paste the **Webhook URL** you
   just copied — the platform is detected as WeCom automatically; the URL
   alone is the credential, so the form has no security section:

   ![The WeCom form: name + Webhook URL, no security section, Save/Cancel at the bottom](images/chatbots_form_wecom_en.png)

3. Click **Save** — the bot appears in the list, its URL masked:

   ![The list of configured bots](images/chatbots_list_en.png)

4. Click **Test** on the bot's row: the group receives
   `Vibe Seller: chat bot connection test ✅` and a green line appears under
   the row:

   ![Test succeeded: green message under the bot row](images/chatbots_test_ok_en.png)

When a test fails, the platform's real error shows under the row — fix it
and test again; meanings of common errors are in
[Chat bots](chat-bots.md#faq). All four platforms are added the same way
from **Settings → Integrations**; see the
[Chat bots overview](chat-bots.md).
