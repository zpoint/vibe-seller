---
description: Platforms and stores — whether China-domestic stores work, using Taobao/Tmall (Qianniu), what to do when a store's sign-in expires, and whether sign-in is automatic.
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
