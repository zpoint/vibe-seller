---
description: Platforms and stores — having the AI list products, listing through an ERP, whether China-domestic stores work, using Taobao/Tmall (Qianniu), running several stores at once, whether stores get linked, which browser a store should use and whether it needs a proxy, what the proxy address is, repeated verification, what to do when a store's sign-in expires, whether sign-in is automatic, and syncing cookies to avoid scanning a QR code.
---

# Platforms & Stores

<details markdown="1" id="which-platforms">
<summary><b>Which platforms are supported? Do China-domestic stores work?</b></summary>

Any platform you can open and operate in a browser. What differs is whether there
is a built-in skill (a ready-written way of doing the job):

| Platform | Built-in skills |
|---|---|
| Amazon | Ads, reports, listings, FBA inbound, invoices, main images, review collection and more |
| Noon | Ads, report export, listings, FBN, review collection |
| Taobao / Tmall (Qianniu) | Ads (Wanxiangtai), product listing and editing |
| Mercado Libre (Global Selling) | Spreadsheet and one-by-one listing, seller center pages, fulfillment and fees, Mercado Ads eligibility and campaign planning |
| Others (AliExpress, Shopee, TikTok Shop…) | No dedicated skill; the AI still works through the browser |

Built-in skills work by themselves: nothing to install or switch on. A new store
needs only a name and a browser, not a platform — just describe the job in the task.

China-domestic stores work too. The built-in skills for **Taobao / Tmall (Qianniu)**:

- **Ads**: analyses Wanxiangtai campaigns and reports and recommends changes;
  creating, editing or deleting a campaign is left for you to confirm, never done
  automatically.
- **Products**: lists and edits price, stock, titles and so on through Qianniu's
  Excel bulk export and import; you confirm the changes before the import.

For **Mercado Libre**, the AI first checks whether the store is a Global Selling
(cross-border) or a local account. New products are shown to you before they go live.

On platforms with no built-in skill (JD, Pinduoduo, Douyin Shop, for example), the
first run may take a few more steps; what works is written into the store's knowledge
for next time.

</details>

<details markdown="1" id="auto-listing">
<summary><b>How do I have the AI list products? Does it work on platforms with no built-in skill?</b></summary>

Yes, on both. The easiest way is to **give the AI a reference link** and let it read and
organise the details itself:

- **A supplier link** (1688, for example): the AI opens the page, collects the title,
  specifications, material, images and so on, then fills in the listing in the seller center.
- **A competitor link**: have the AI analyse how their title, selling points and attributes are
  written, as a reference.
- **What you already have**: upload images, documents or spreadsheets to the task.

You only add what the link does not say, such as the price and which colours to sell. A task can
read like this:

```
List a cup on AliExpress for me.
1688 link: https://detail.1688.com/offer/xxx.html
- 3 colours, priced at 13 USD
- Base the title and description on the 1688 page, in the style of similar products in my store
- Ask me about any attribute you are not sure of
- Save it as a draft first; publish after I have checked it
```

**When there are many attributes**: you do not have to list them one by one. The AI looks in the
link first and asks you about anything missing or unclear, then carries on with your answer.

If 1688 asks for a sign-in, the AI stops and asks you to scan the QR code in the browser window.

Amazon, Noon and Taobao / Tmall have built-in skills. AliExpress, Shopee and others do not, so
the first run takes a few more steps; what works is written into the store's knowledge.

</details>

<details markdown="1" id="erp">
<summary><b>Can I list products through my ERP (Dianxiaomi 店小秘, Miaoshou 妙手, Mabang 马帮, LingXing 领星 and others)?</b></summary>

Yes. The AI can work in any web-based system, an ERP included. You handle the login:

1. Create a task under the store and say what to do, e.g. "Open https://erp.example.com and list WIDGET-006 on the US site";
2. When the AI opens the ERP it stops and asks you to log in. Type your username, password and any verification code in the browser window it opened;
3. Once you're in, reply "Logged in, go ahead" in the chat and the AI carries on.

The browser usually remembers the login, so you won't need to sign in every time. If it expires, just log in again the same way. The AI never searches the computer for your password.

</details>

<details markdown="1" id="parallel-stores">
<summary><b>Can several stores run at once? Can I mix browsers?</b></summary>

Yes to both. Each store uses its own browser window and they do not affect each other:

- **Several stores under one browser account** can run together. With 5 stores in one
  Ziniao account, for example, add them as 5 stores in Vibe Seller and their tasks can
  run at the same time.
- **Several kinds of browser at once** also works. Store A on Ziniao, store B on Zhanfu,
  store C on BitBrowser and store D on Chrome can all run at the same time.
- **One task for several stores** works too. Select **All Stores** in the store list on
  the left, then create the task: the AI starts one sub-task for each store whose
  seller center it needs and puts the results together at the end. To check yesterday's
  sales in five stores, for example, one task is enough. See
  [how sub-tasks work](using-tasks.md#when-an-all-stores-task-needs-a-seller-center-it-sends-sub-tasks).

There is one limit: **for each kind of anti-detect browser, one computer uses one account
at a time**. Stores under two different Ziniao accounts cannot run together; the first
account's stores have to stop first. One account each in Ziniao, Zhanfu and BitBrowser is
fine. Chrome stores have no account limit.

By default 2 tasks run at once and the rest wait in a queue. With many stores, raise the
number of tasks that run at once under **Settings → General**, in the task defaults, up to
10; the more you run, the more memory the computer needs.

For what else makes a task wait, see
[Concurrency and queueing](using-tasks.md#concurrency-and-queueing).

</details>

<details markdown="1" id="store-association">
<summary><b>Will stores run on one computer be linked to each other?</b></summary>

That depends on the store's browser; Vibe Seller itself provides no isolation:

- **Anti-detect browsers** (Ziniao, Zhanfu, BitBrowser, Wenmai, Yuehulian, Feikua, AdsPower,
  HubStudio): the browser software isolates each store's fingerprint and network
  address, as you set it up there.
- **Chrome**: each store's sign-in is kept apart. The network can be too: give each
  store its own proxy and they use different addresses; without one they share this
  computer's network. The browser fingerprint is **not** isolated, with or without a
  proxy. It suits a single store or public web pages.

To manage several seller accounts that must stay separate on one computer, use an
anti-detect browser. Platforms also look at registration details, payout accounts and
more, which no browser can change, so no browser can guarantee that stores are never
linked.

To choose one, see [Which browser backend?](browsers.md#which-browser-backend).

</details>

<details markdown="1" id="which-browser">
<summary><b>Which browser should a store use? Does it need a proxy, and what is the proxy address?</b></summary>

Match the way you normally open the store's seller center:

1. **In Ziniao or another fingerprint (anti-detect) browser**: choose the same browser when
   you create the store and bind the store's existing profile. The proxy stays as set in the
   browser software; there is nothing to fill in here.
2. **In an ordinary browser, with no proxy set up for it**: choose Chrome and leave the proxy
   empty; it follows this computer's network. If you normally work on the store with a VPN on,
   keep it on; there is no proxy address to look for.
3. **In an ordinary browser with a proxy set up for this store**: choose Chrome, tick **Use
   proxy** and enter the same proxy address. It is in your proxy provider's console or your
   purchase details; with proxy software such as Clash it is `http://127.0.0.1:port`, with the
   port shown in the software's settings.

A Chrome store's proxy can be changed later under **Settings → Stores → Edit**. The browser
itself cannot be changed; if you chose the wrong one, create a new store. For the differences,
see [Which browser backend?](browsers.md#which-browser-backend).

</details>

<details markdown="1" id="qianniu">
<summary><b>How do I use Qianniu (Taobao / Tmall)?</b></summary>

1. Add a store and pick **Chrome** as its browser (the Qianniu skills are written
   for Chrome stores). Naming the store as Qianniu shows it is recommended; the AI
   checks that the signed-in shop is this one;
2. Create a task in that store and say what you want, for example "Review the ad
   campaigns of the last 7 days and recommend changes, do not change anything";
3. The first time it stops and asks you to sign in: scan the QR code with the
   Taobao or Qianniu app in the window it opened; any slider or SMS check is yours
   to complete too;
4. Reply "Signed in, continue" in the task.

</details>

<details markdown="1" id="repeated-verification">
<summary><b>The browser keeps asking for verification (slider, captcha) when it opens the seller center. What now?</b></summary>

Being asked to sign in or verify the first time is normal: Vibe Seller's Chrome does not
carry over the sign-in from your everyday browser. Complete it once by hand in the window
it opens, and it is kept.

If it keeps asking, start from how you normally open this seller center:

1. **In an anti-detect browser**: use that browser instead; create a new store and bind
   the existing profile.
2. **In an ordinary browser**: open the same seller center there again and compare:
    - **It keeps asking there too**: the cause is the platform or the current network. If a
      proxy or VPN is on, turn it off or switch node, then try again.
    - **It does not ask there**: check that both use the same network. If you normally use
      no proxy, untick **Use proxy** in the store; if you do, enter the same one.

Do not buy a proxy just to get past verification; a changed network can trigger even more
of it.

</details>

<details markdown="1" id="store-login-expired">
<summary><b>A store's sign-in expired. What now, and can it sign in to the store platform automatically?</b></summary>

The sign-in is kept in the store's browser and used as long as it is valid. Platforms asking
you to sign in again from time to time is normal. When that happens:

1. The AI stops and asks you. When the browser fills in a saved password by itself (Ziniao, for
   example), the AI carries on;
2. QR codes, sliders and SMS codes are for you to complete in the store browser window.
   Signing in to Taobao / Qianniu again always needs you to scan the QR code;
3. Reply "Signed in, continue" in the task.

If you see no window, turn off **Run browsers in the background** under **Settings → General**.
The AI never searches your computer for passwords.

With Ziniao or another anti-detect browser you can [sync cookies](#sync-cookie) instead of
signing in or scanning each time.

For the account of the browser software itself (the Ziniao, Zhanfu… client), some support
automatic sign-in; see each [setup guide](browsers.md).

</details>

<details markdown="1" id="sync-cookie">
<summary><b>How do I avoid signing in or scanning a QR code every time? Can I sync cookies (an admin signs in, the robot's sub-account uses it)?</b></summary>

A sign-in or verification page appears because nobody has signed in to this store in this browser
yet, or because the sign-in expired. One sign-in leaves cookies: until they expire, tasks open the
seller center with no login, QR code or verification code.

**Ziniao and most other anti-detect browsers** can sync cookies between members: an admin or a
colleague signs in to the store and syncs it to the sub-account Vibe Seller uses, and the robot
opens the store already signed in.

1. Give the sub-account Vibe Seller uses access to the store;
2. As the admin (or any account that can sign in), open the store in the anti-detect browser and
   sign in;
3. Sync the cookies. Each browser has its own place for it:
    - **Ziniao**: right-click in the store window and choose **ziniao browser → 上传最新cookie**
      (upload the latest cookies). Or, when adding the account, set **同步方式** (sync mode) to
      **按账号同步cookie** (by account): from then on, signing in and closing the store syncs it
      ([Ziniao's own page](https://www.ziniao.com/help/docs/account/account_FAQ/why-need-login-again),
      in Chinese);
    - **WenMai**: in the store's **编辑** (edit), set Cookie to **按店铺同步Cookie** (by store);
    - **Others**: look for cookie sync in the store's settings in the client, or ask its support;
4. Reply "signed in, continue" in the task, or run it again.

**Chrome stores** have no such function: sign in once by hand in the store window, and it is
remembered in the same way.

Cookies expire too, and some platforms ask again whenever the browser was closed: sync or sign in
once more. Never paste cookies or passwords into the conversation.

</details>
