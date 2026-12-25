---
description: Email integration — connect your store mailboxes so the AI picks out lost Buy Boxes, restricted listings, inbound shortages, case replies and deal deadlines every day, sorted by store and marketplace.
---

# Email Integration

Amazon, noon and other platforms send everything about a store to the
mailbox it is registered with: lost Buy Boxes, restricted listings, inbound
shortages, case replies, deal deadlines, refunds, buyer messages… The few
that matter are easily buried under routine notices.

Connect the store's mailbox to Vibe Seller and link it to the store, and the
AI can read it for you every day, pick out what needs handling, and send you
a summary sorted by store and marketplace.

## What it can do

### Pick out what needs handling

| Mail in the store mailbox | What the AI gives you |
|---|---|
| **Buy Box and listings**: lost Buy Box, listing restricted or removed, item made unbuyable after complaints | Marketplace, ASIN / SKU, the reason and a suggested fix |
| **Cases**: support replies, requests for more documents | Case number, what they want and when to reply by |
| **Inbound and shipping**: shortages, delivery appointments, shipment problems | Shipment number, expected and received units, which SKU is short |
| **Inventory**: low stock, removal or disposal deadlines for unsellable units | The products, quantities and deadline |
| **Deals and events**: submission deadlines, deal prices that don't qualify | The deadline and which products to adjust |
| **Money**: refunds, reimbursements, payouts | Amount, order number, refund reason and the refund total per marketplace |
| **Account and compliance**: account security, tax and document requests | What to do and by when |
| **Buyer messages** | What the buyer asks, with a draft reply |

You can tell the AI to skip routine notices and marketing mail.

### Draft and send mail

The AI can draft replies, and send them when you ask. To check first, add
“show me before sending” to the task; to stop it sending at all, see
[Turn off the email sending permission](#turn-off-the-email-sending-permission).

## Example: check every store's mailbox daily

First [add your mailboxes](#add-a-mailbox) and link them to their stores. Then
open **Tasks**, pick **All Stores** on the left, switch to **Scheduled**,
create a new schedule and set it to every day at 09:00. You can copy this
description and change the group name to your own:

> Check the last 24 hours of new mail in every store's mailbox, pick out the
> problems that need attention and send them to the "Ops group" bot.
>
> Problems include: lost Buy Box, listings restricted or removed, inbound
> shortages, cases and buyer messages that need a reply, deal submission
> deadlines, removal or disposal deadlines, and refunds, reimbursements and
> payouts. Skip routine notices and marketing mail.
>
> Sort by store, then marketplace. For each item give the ASIN / SKU, the
> deadline and a suggested fix. Put items with a deadline first.

The message in the group looks roughly like this (sample data):

> **Daily mail check · 2 stores · 40 new emails · 6 need attention**
>
> **With a deadline**
>
> - 🔴 Today | Store A · Amazon SA | Item unbuyable after a buyer complaint:
>   B0EXAMPLE1, reply to case 10000000001 within 24 hours
> - 🟡 Mar 20 | Store B · Amazon SA | 5 unsellable units will be disposed of
>   unless a removal order is created
>
> **Store A**
>
> - Amazon SA
>     - 🔴 Lost Buy Box: B0EXAMPLE2 / WIDGET-006. Check the current price
>     - 🟠 Inbound shortage: shipment FBA00EXAMPLE, WIDGET-007 expected 100,
>       received 90
> - noon AE
>     - 🟡 Delivery appointment: Mar 5, 10:00–12:00, deliver on time
>
> **Store B**
>
> - Amazon AE
>     - 🟡 2 refunds, 100 AED in total: 1 refused by the buyer, 1 address
>       undeliverable

To follow up on an item, just reply in that task, for example “draft a reply
to the case about the inbound shortage”.

To check one store only, create the schedule under that store. For adding a
group bot, with screenshots of every step, see
[Daily email digest to WeCom](example-email-wecom.md).

## Add a mailbox

163 / 126 / yeah.net, QQ Mail, company mail on Tencent Exmail, Alibaba Mail or
NetEase, Gmail and other mailboxes that
offer IMAP / SMTP are supported. Outlook / Hotmail is
[not supported](#outlook-not-supported).

### Get an authorization code

You don't use your login password here. Mail providers issue a separate
*authorization code* for other software (Gmail calls it an *app password*).
Pick your provider:

=== "163 / 126 / yeah.net"

    1. Sign in to the [web mail](https://email.163.com/) (126: [email.126.com](https://email.126.com/),
       yeah.net likewise), click **Settings → POP/SMTP/IMAP** at the top;
    2. Turn **IMAP/SMTP service** on (IMAP is recommended — it stays in
       sync with the web mail);
    3. Click "Continue" in the dialog and verify by SMS (scan the QR code
       or send the message manually);
    4. A **16-character authorization code** appears — it is shown **once**,
       so copy it right away. One code can serve several clients; use
       "Add authorization password" whenever you need a fresh one.

    Full illustrated steps: NetEase help
    [How to enable client protocols](https://help.mail.163.com/faqDetail.do?code=d7a5dc8471cd0c0e8b4b8f4f8e49998b374173cfe9171305fa1ce630d7f67ac2a5feb28b66796d3b).

=== "QQ Mail"

    1. Sign in to [QQ Mail on the web](https://mail.qq.com/), open
       **Settings → Account & Security** at the top;
    2. Find "POP3/IMAP/SMTP/Exchange/CardDAV service" and turn
       **IMAP/SMTP** on;
    3. Verify by SMS with your bound phone number, then click "I have sent
       it";
    4. A **16-character authorization code** pops up — this, **not your QQ
       password**, is what third-party clients sign in with. Copy and save
       it.

    Forgot or leaked it? Reset under **Settings → Account & Security →
    Device management → Authorization codes** — old codes stop working
    immediately. ([official guide](https://help.mail.qq.com/detail/0/1087))

=== "Tencent Exmail"

    1. Ask your mail administrator to open IMAP/SMTP in the admin console;
    2. In the web mail, turn on IMAP/SMTP under
       **Settings → Sending/Receiving Settings**;
    3. Generate a client code under **Settings → Email Associating** and
       copy it.

    ([official guide](https://open.work.weixin.qq.com/help2/pc/19886))

=== "Alibaba Mail"

    1. New Alibaba Mail accounts don't allow other software to sign in. Ask
       your administrator to allow it in the admin console under
       安全 → 账号安全 → 访问策略 (Security → Account security → Access policy)
       ([official guide](https://help.aliyun.com/zh/document_detail/606337.html), in Chinese);
    2. Sign in to the [web mail](https://qiye.aliyun.com/), open
       设置 → 查看更多设置 → 账户与安全 → 账户安全 (Settings → More settings →
       Account and security → Account security) and turn on 三方客户端安全密码
       (third-party client password);
    3. Click 生成新密码 (generate), verify with the SMS code and copy the
       16-character password. It is shown **once**; use it when you add the
       mailbox.

    ([official guide](https://help.aliyun.com/zh/document_detail/444269.html), in Chinese)

=== "NetEase company mail"

    1. Sign in to the [web mail](https://mail.qiye.163.com/static/login/) and
       open 设置 → 账户与安全 → 客户端设置 (Settings → Account and security →
       Client settings);
    2. Check that IMAP/SMTP is on (it is by default) and generate a client
       authorization code;
    3. Click 确认 (confirm) and copy the code. It is shown **once**.

    By default only the last 30 days of mail are available; change 收取范围
    (sync range) on the same page to get older mail.
    ([official guide](https://office.163.com/helpCenter/mail/d/2057123645218729986.html), in Chinese)

=== "Gmail"

    **First turn on 2-Step Verification**

    1. Open your [Google Account security page](https://myaccount.google.com/security);
    2. Under "How you sign in to Google", start **2-Step Verification**
       and follow the prompts
       ([official guide](https://support.google.com/mail/answer/185839)).

    **Then create an app password**

    1. With 2-Step Verification on, open the
       [App passwords](https://myaccount.google.com/apppasswords) page;
    2. Pick "Other (custom name)", name it something recognisable (e.g.
       `vibe-seller`) and click **Generate**;
    3. Google shows a **16-character password** in four groups — copy it.
       When you paste it into Vibe Seller, **ignore the spaces** and enter
       it as one unbroken string.

    ([official guide](https://support.google.com/mail/answer/185833))

    !!! note "Google Workspace (work / school) accounts"
        On a managed Google Workspace
        account the administrator may have **disabled IMAP or app
        passwords**. If you cannot find the "App passwords" page or the
        "Forwarding and POP/IMAP" tab, ask your administrator.

### Add it in Vibe Seller

Open **Settings → Email** and click **+ Add Email**:

1. Type the full address, e.g. `yourname@163.com`; the servers are filled in
   for you, also for company mail on your own domain;
2. Paste the authorization code into "Password/App Key";
3. Click **Test Connection**. Once it says "Connection successful", click
   **Save**.

![Adding a mailbox — servers auto-detected](images/email_addform_en.png)

### Link it to a store

On the mailbox card, pick its store and click **Link to Store**. That store's
tasks can then read the mailbox, and in a summary the AI knows which store
each message belongs to.

- One store with several mailboxes (say, one per marketplace): link them all
  to that store;
- One mailbox for several marketplaces: link it once; the AI tells the
  marketplaces apart from the messages.

![Picking a store on the mailbox card](images/email_linked_en.png)

## Turn off the email sending permission

Every mailbox **can send** by default. If you only want the AI to read and
draft, go to **Settings → Email** and turn off **"Email sending permission"**
on that mailbox's card. It takes effect at once: the AI gives you the draft
and you send it yourself. Other mailboxes are not affected.

![The "Email sending permission" switch: off for the top mailbox, on for the bottom one](images/email_allow_send_en.png)

Only you can change this switch, on the web page; the AI in a task cannot.
Keep login turned on in Vibe Seller, or this can't be guaranteed.

## FAQ

<details markdown="1" id="test-connection-failed"><summary><b>"Test Connection" fails with "LOGIN Login error or password error"?</b></summary>

The mail server rejected the sign-in. Almost always one of:

- **Wrong authorization code** — or you entered the login password.
  For 163 / QQ Mail the field must hold the 16-character code;
- **IMAP/SMTP is switched off** — check the provider's web settings.

Fix it and test again — the exact reason is shown in the red box.

![A failed test shows the provider's real error](images/email_testfail_en.png)
</details>

<details markdown="1" id="already-added"><summary><b>It says "This mailbox is already added"?</b></summary>

The mailbox is already in the list. To rotate the authorization code,
delete the old entry first, then add it again with the new code.
</details>

<details markdown="1"><summary><b>QQ Mail only shows the last 30 days?</b></summary>

QQ Mail hands third-party clients the last 30 days by default. In the
web mail under **Settings → Account & Security**, change the fetch
option from "Last 30 days" to "All".
</details>

<details markdown="1" id="servers-not-detected"><summary><b>What if the servers are not auto-detected?</b></summary>

Auto-detection covers the common providers (163 / 126 / yeah.net, QQ,
Gmail, …) and company domains on Tencent Exmail, Alibaba Mail, NetEase and
Google Workspace. For other domains it guesses `imap.yourdomain.com`, which is
often wrong. It can also miss a company that puts a mail security gateway in
front of its mailbox. In those cases, fill in the servers your provider documents instead.
IMAP is usually port 993 (SSL); SMTP is 465 (SSL) or 587.
</details>

<details markdown="1"><summary><b>The AI says it found no new mail?</b></summary>

Mail syncs automatically every 5 minutes — wait a moment or ask the
task to “sync now” and check again. Also make sure the mailbox is
**linked to the store**: unlinked mailboxes are invisible to that
store's tasks.
</details>

<details markdown="1"><summary><b>The AI says it can't send email?</b></summary>

If the AI replies that sending from a mailbox has been turned off, that
mailbox's **"Email sending permission"** switch was turned off (mailboxes start with it on, so someone switched it off in
Settings). Go to **Settings → Email**, turn it back on on that mailbox's
card, and ask the task to send again.

If the switch is on and sending still fails, check two things: the card
shows an SMTP server (with "No SMTP" it cannot send), and the
authorization code / app password is still valid (sending uses it too).
</details>

<details markdown="1"><summary><b>How do I rotate the code or remove a mailbox?</b></summary>

When the code changes: **delete** the old entry, then add the mailbox
again with the new code. Deleting also unlinks its stores; the mail
itself is untouched.
</details>

<details markdown="1"><summary><b>Where is my mail stored?</b></summary>

Mail is synced to and kept on the computer running Vibe Seller, and the
authorization code is stored encrypted. When the AI works on a message, its
content is sent to the AI model you configured.
</details>

<details markdown="1" id="outlook-not-supported"><summary><b>Does Outlook / Hotmail work?</b></summary>

Not at the moment. Microsoft has retired password sign-in for these mailboxes,
so **Test Connection** fails with `Basic authentication is disabled.` You can
forward your Outlook mail to a supported mailbox and connect that one instead.
</details>
