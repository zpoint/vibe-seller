---
description: "Example: at 09:00 every day, read the mailbox, sort mail into needs-a-reply, supplier and platform notices, and no action, with one suggested next step each, and post the digest to the WeCom group. Anything needing a reply is drafted, never sent."
---

# Check the mailbox every day and send what matters to the WeCom group

No more digging through the inbox first thing. Every day at 09:00 Vibe Seller
reads the mailbox on its own, sorts the mail into "needs a reply", "supplier /
platform notices" and "no action", writes one suggested next step per message,
and posts the digest to your WeCom group. Messages that need a reply are drafted
only — the draft stays in the task for you to read.

Setup takes about 10 minutes; after that it runs every day by itself.

## What you need first

- A working AI profile (first time? Start with the [Quickstart](quickstart.md));
- A mailbox and its **authorization code**: 163 / QQ Mail need IMAP turned on in
  the mailbox settings and the 16-character code, Gmail needs an app password,
  Outlook / Hotmail can't be added today — steps in [Email integration](email.md);
- A WeCom group and that group's **bot Webhook URL** (in the group:
  **··· (More) → Message Push → Add**) — steps in [WeCom bot](chat-bots-wecom.md).

## 1. Add the group bot

Open **Settings → Integrations → Chat bots** and click **Add Bot**.

- **Name**: something you'll recognize later, e.g. "Ops group";
- **Webhook URL**: paste the whole address you copied from the group.

![The WeCom form: name + Webhook URL, Save/Cancel at the bottom](images/chatbots_form_wecom_en.png)

Click **Save**, then **Test** on that bot. The group receives
`Vibe Seller: chat bot connection test ✅`, which means the address works.

## 2. Add the mailbox

Open **Settings → Email** and click **+ Add Email**.

- **Email**: the full address, e.g. ops@example.com — the server addresses fill
  in by themselves;
- **Password/App Key**: the authorization code — **not** your login password;
- Click **Test Connection**, and once it says "Connection successful", click
  **Save**.

![Adding a mailbox — servers filled in, save after the test passes](images/email_addform_en.png)

## 3. Create the schedule

On the **Tasks** page in the sidebar, select **All Stores** on the left, switch
to the **Scheduled** sub-tab and click **New Schedule**.

**Title**: "Daily inbox digest"

**Description** (copy this block, and replace the group name with yours):

> Review the last 24 hours of mail in the mailbox and sort it into "needs a
> reply", "supplier / platform notices" and "no action", with one suggested next
> step per message. Send that digest to the "Ops group" bot. For anything that
> needs a reply, draft it only - never send; leave the draft in the task for me
> to read.

**Frequency**: every 1 days; **At time**: 09:00; **Timezone**: the zone you
work in.

**Advanced**: leave it as is.

![The New Schedule form: description, every day 09:00, Advanced left as is](images/example-email-schedule_en.png)

Click **Create**. From then on it runs every day at 09:00 — nothing to confirm.

## What you get after it runs

After 09:00 the next day, open that round's run on the **Tasks** page. You see
which messages it read and which drafts it wrote, and then the digest, sorted
into three buckets:

![The finished run: three buckets, the drafts, posted to the Ops group](images/example-email-result_en.png)

At the same moment the digest lands in the WeCom group. To look at one message
closely, ask in that same task — “show me the draft for the second one”, or “make
the suggestion for the buyer email more specific”.

## Questions this example gets

**Will the AI send mail on my behalf?**
The description above tells it to draft and not send. To be completely sure,
turn off that mailbox's **"Email sending permission"** under **Settings →
Email**: afterwards the AI can read and draft, and you press send — see
[Turn off the email sending permission](email.md#turn-off-the-email-sending-permission).

**It says it didn't see a message that just arrived?**
Mail syncs every 5 minutes. Wait for the next run, or add “sync the mailbox
first, then check” to the description.

**The mailbox belongs to one store (its customer-service address, say)?**
Click **Link to Store** on that mailbox card under **Settings → Email** and pick
the store, and create the schedule under that store instead (select the store on
the left, not **All Stores**).

**Can it message the group only when something urgent comes in?**
Yes — put the bar in the description, e.g. “post to the group only for buyer
complaints and platform notices; keep everything else in the task result.” For
the first week, read the full daily digest before tightening the rule.
