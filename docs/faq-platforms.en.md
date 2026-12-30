---
description: Platforms and stores — whether China-domestic stores work, using Taobao/Tmall (Qianniu), running several stores at once, whether stores get linked, which browser a store should use and whether it needs a proxy, repeated verification, what to do when a store's sign-in expires, and whether sign-in is automatic.
---

# Platforms & Stores

<details markdown="1" id="which-platforms">
<summary><b>Which platforms are supported? Is any setup needed?</b></summary>

Any platform you can open and operate in a browser. What differs is whether there
is a built-in skill (a ready-written way of doing the job):

| Platform | Built-in skills |
|---|---|
| Amazon | Ads, reports, listings, FBA inbound, invoices, main images, review collection and more |
| Noon | Ads, report export, listings, FBN, review collection |
| Taobao / Tmall (Qianniu) | Ads (Wanxiangtai), product listing and editing |
| Others (Mercado Libre, AliExpress, Shopee, TikTok Shop…) | No dedicated skill; the AI still works through the browser |

Built-in skills work by themselves: nothing to install or switch on. A new store
needs only a name and a browser, not a platform — just describe the job in the task.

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

- **Anti-detect browsers** (Ziniao, Zhanfu, BitBrowser, Wenmai, Yuehulian, AdsPower,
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
<summary><b>Which browser should a store use? Does it need a proxy?</b></summary>

Match the way you normally open the store's seller center:

- **You use Ziniao or another fingerprint (anti-detect) browser**: choose the same browser
  when you create the store and bind the store's existing profile. The proxy stays as set in the
  browser software; there is nothing to fill in here.
- **You use the ordinary browser on your computer, with no proxy set up for it**: choose
  Chrome and leave **Use proxy** unticked.
- **You use an ordinary browser with a proxy set up for this store**: choose Chrome, tick
  **Use proxy** and enter the same proxy address.

Not sure whether you use a proxy? Then you most likely never set one up, so leave it empty
for now. Without a proxy, a Chrome store follows this computer's network; if you normally
work on the store with a VPN on, keep it on.

A store's browser cannot be changed later; if you chose the wrong one, create a new store.
For the differences, see [Which browser backend?](browsers.md#which-browser-backend).

</details>

<details markdown="1" id="domestic-stores">
<summary><b>Do China-domestic stores work? Which skills do they have?</b></summary>

Yes. Among China-domestic platforms, **Taobao / Tmall (Qianniu)** currently has
built-in skills:

- **Ads**: analyses Wanxiangtai campaigns and reports and recommends changes;
  creating, editing or deleting a campaign is left for you to confirm, never done
  automatically.
- **Products**: lists and edits price, stock, titles and so on through Qianniu's
  Excel bulk export and import; you confirm the changes before the import.

Other domestic platforms (JD, Pinduoduo, Douyin Shop, for example) have no
dedicated skill but work through the browser too. The first run may take a few
more steps; what works is written into the store's knowledge for next time.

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
<summary><b>My Taobao (or other platform) sign-in expired. What now?</b></summary>

Sign in once more. The sign-in is kept in the store's browser and later tasks
use it.

1. Run a task in that store. When the AI finds it has to sign in, it stops and
   asks you;
2. Complete the sign-in in the store browser window it opened (QR code, slider,
   SMS code);
3. Reply "Signed in, continue" in the task.

If you see no browser window, turn off **Run browsers in the background** under
**Settings → General**.

Platforms asking you to sign in again from time to time is normal.

</details>

<details markdown="1" id="store-auto-login">
<summary><b>Can it sign in to the store platform automatically?</b></summary>

Not for Taobao / Qianniu: you scan the QR code yourself. For other platforms it is
not guaranteed. There are two different sign-ins:

- **The browser software's own account** (the Ziniao, Zhanfu… client): for some
  browsers Vibe Seller signs in by itself; see each
  [setup guide](browsers.md).
- **The store platform account** (Taobao, Amazon and so on): a sign-in the browser
  still holds is used as it is; when the browser fills a saved password or code by
  itself (Ziniao, for example), the AI carries on; otherwise it stops and asks you.

QR codes and sliders are for you to complete. The AI never searches your computer
for passwords.

</details>
