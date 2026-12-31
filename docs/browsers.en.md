---
title: "Supported anti-detect browsers: Ziniao, AdsPower, HubStudio and more"
description: Which browsers Vibe Seller supports, how to choose, and how the store browser and auxiliary browser split the work. Ziniao, AdsPower, HubStudio, Zhanfu, BitBrowser, Wenmai, Yuehulian and Feikua setup each have their own page.
---

# Browsers

Vibe Seller drives a **real browser** over CDP (Chrome's low-level
remote-control protocol) — the AI acts on the page exactly as you would.
Each store binds one browser backend; an anti-detect store (Ziniao /
AdsPower / HubStudio / Zhanfu / BitBrowser / Wenmai / Yuehulian / Feikua) also gets a Chrome auxiliary
browser automatically. This page covers which browsers are supported, how
to choose, and [how the two browsers split the work](#store-browser--auxiliary-browser);
each browser's download and setup lives in its own guide.

## Supported browsers

Eight browser backends are supported. Download and team-account registration
go through each vendor's own site:

| Backend | What it is | Good for | Platforms | Site / download | Create a team account | Setup guide |
|---|---|---|---|---|---|---|
| Chrome | Vibe Seller's own Chromium (launched by Playwright) | Running a single store yourself; public-web work | Windows / macOS / Linux, plus WSL | Built in, no install | — | [Chrome setup](chrome.en.md) |
| Ziniao | Third-party anti-detect browser (developer / WebDriver mode, driven over CDP) | One team managing many accounts; strict risk control | Windows / macOS / Linux, plus WSL | [ziniao.com](https://www.ziniao.com) · [download](https://www.ziniao.com/download) | Register an enterprise account → BOSS enables developer mode on the [Open Platform](https://open.ziniao.com/docSupport?docId=99) and ticks WebDriver login for the sub-account | [Ziniao setup](ziniao.en.md) |
| AdsPower | Anti-detect browser (API-key integration) | One team managing many accounts | Windows and macOS (WSL also supported) | [adspower.net](https://www.adspower.net/download) | Paid plan + generate an API key (API & MCP page); profiles must use the SunBrowser kernel | [AdsPower setup](adspower.en.md) |
| HubStudio | Chinese anti-detect browser integrated through API credentials | One team managing many accounts; unlimited environments | Windows and macOS; WSL is also supported | [hubstudio.cn](https://www.hubstudio.cn/) · [download](https://www.hubstudio.cn/download) | A VIP-or-above plan (includes the API); environments use the ChroBrowser kernel | [HubStudio setup](hubstudio.en.md) |
| Zhanfu (站斧) | Anti-detect browser from the Ziniao family | One team managing many accounts; stores authorized per member | Windows and macOS; WSL is also supported | [zhanfubrowser.com](https://www.zhanfubrowser.com/) | Register an account; the boss authorizes stores to members; stores use a Chrome kernel | [Zhanfu setup](zhanfu.en.md) |
| BitBrowser | Chinese anti-detect browser | One team managing many accounts; the free plan works | Windows and macOS; WSL is also supported | [bitbrowser.net](https://www.bitbrowser.net/) · [download](https://www.bitbrowser.net/download/) | Register an account (10 profiles on the free plan); sub-accounts need profiles authorized by the main account | [BitBrowser setup](bitbrowser.en.md) |
| Wenmai (稳卖) | Anti-detect e-commerce browser | One team managing many accounts | Windows / macOS, plus WSL | [wenmai-ai.com](https://www.wenmai-ai.com) | Create an enterprise sub-account in the client and authorise stores (enterprise login = company + username + password); each store needs a device bound | [Wenmai setup](wenmai.en.md) |
| Yuehulian | Chinese anti-detect e-commerce browser | One team managing many accounts | Windows / macOS / WSL | [kj.chinafic.com](https://kj.chinafic.com/) · client download on the site | Register an enterprise account → create sub-accounts and grant store permissions in the console (team login = team name + sub-account + password) | [Yuehulian setup](yuehulian.en.md) |
| Feikua (飞跨浏览器) | Anti-detect browser for cross-border e-commerce | One team managing many accounts; stores granted per member | Windows and macOS; WSL is also supported | [feikua.net](https://www.feikua.net/) · [download](https://www.feikua.net/download.html) | A Feikua team and member account (team name + username + password), with stores granted to the member | [Feikua setup](feikua.en.md) |

## Store Browser & Auxiliary Browser

This is Vibe Seller's browser design: an anti-detect store's (Ziniao /
Yuehulian and the like) tasks have two browsers, each with its own job.

| | Store browser (main — Ziniao / Yuehulian and the like) | Chrome auxiliary browser |
|---|---|---|
| Used for | The seller center: listings, inventory, reports, ads | Everything outside the seller center: carrier tracking, overseas sites, search engines, supplier sites, public product pages |
| Strength | Fingerprint and IP isolation, holds the store's login — the safest way into the seller center | No restrictions; opens any site |
| Limits | Only some sites open; many overseas and logistics sites are blocked | Not signed in to the seller account, and **never** used for seller-center work |

The anti-detect browser protects the store account but blocks a lot; Chrome
covers exactly the sites it can't open, so the two complement each other.
For example, a task that "checks the delivery status of recent orders"
reads the orders from the seller center in the store browser and looks up
the tracking on the carrier's site in Chrome, then puts both into one
report.

All of this is automatic: the auxiliary browser starts the first time it's
needed, there's one per store (never shared between stores), and cookies
for public sites survive across tasks. The AI decides which URL goes to
which browser; you don't choose. To pin certain URLs to one browser, write
rules in `browser-routing.md` in the store's folder — they take precedence
over the defaults.

A Chrome store is plain Chrome with none of these limits, so it uses a
single browser.

## Stores must use a Chrome kernel

Anti-detect browsers such as Ziniao, Wenmai and Yuehulian usually let you choose a browser kernel per store. **Vibe Seller can only drive stores that use a Chrome (Chromium) kernel.** Stores on a Firefox kernel, or any other non-Chrome kernel, are not supported: a task cannot open them and reports that the store does not use a Chrome kernel.

Before you bind a store, open its settings in the anti-detect browser and set the browser kernel to Chrome (some apps call it Chromium or "Chrome kernel"). If the store is already bound, you do not need to bind it again after changing the kernel; just run the task again.

## Which browser backend?

| | Chrome | Ziniao (Browser Backend) | AdsPower (Browser Backend) | HubStudio (Browser Backend) | Zhanfu (Browser Backend) | BitBrowser (Browser Backend) | Wenmai (Browser Backend) | Yuehulian (Browser Backend) | Feikua (Browser Backend) |
|---|---|---|---|---|---|---|---|---|---|
| What it is | Vibe Seller's own Chromium, launched by Playwright | A third-party anti-detect browser driven over CDP through its developer (WebDriver) mode | An anti-detect browser integrated through an API key | A Chinese anti-detect browser integrated through API credentials | An anti-detect browser from the Ziniao family | A Chinese anti-detect browser with a free plan | An anti-detect e-commerce browser with a built-in local API | A Chinese anti-detect e-commerce browser | Third-party anti-detect browser |
| Good for | Running a single store yourself; public-web work | One team managing many accounts; strict risk control | One team managing many accounts | One team managing many accounts | One team managing many accounts; stores authorized per member | One team managing many accounts | One team managing many accounts | One team managing many accounts | One team managing many accounts |
| What you need | Nothing extra; on a headless Linux box you need a virtual display such as Xvfb | A Ziniao enterprise account with developer mode enabled | A paid plan and API key; profiles must use the SunBrowser kernel | A HubStudio VIP-or-above plan (includes the API) | A Zhanfu account | A BitBrowser account; sub-accounts need profiles authorized by the main account | A Wenmai enterprise account (company + username + password); each store needs a device bound | A Yuehulian team account (team + sub-account + password) | A Feikua team member account (team name + username + password), with the stores granted to that member |
| Where logins live | In this store's own Chrome profile directory, kept across tasks | Inside Ziniao's own profile | Inside the AdsPower client (the API key must match the signed-in account) | Inside the HubStudio client (Vibe Seller auto-signs-in with the API credentials) | Inside the Zhanfu client (Vibe Seller auto-signs-in) | Inside the BitBrowser client (Vibe Seller auto-signs-in) | Inside the Wenmai client (Vibe Seller auto-signs-in) | Inside the Yuehulian client (Vibe Seller auto-signs-in) | Inside the Feikua client (sign in by hand once; after that Vibe Seller auto-signs-in on Windows, and on a Mac you sign in inside the client) |
| Several stores at once | No such limit | A machine can connect to only one Ziniao account at a time | One AdsPower login per machine | One HubStudio login per machine | One Zhanfu login per machine | One BitBrowser account per machine | One Wenmai account per machine | One Yuehulian account per machine (stricter: a second account can't even be added) | One Feikua account per machine |
| Platforms | Windows / macOS / Linux, plus WSL | Windows / macOS / Linux, plus WSL | Windows / macOS, plus WSL | Windows / macOS, plus WSL | Windows / macOS, plus WSL | Windows / macOS, plus WSL | Windows / macOS / WSL | Windows / macOS / WSL | Windows / macOS; WSL is also supported |

- **Chrome**: for one store or public-web work, with no extra software.
- **Ziniao**: for a team managing many accounts under strict risk control, with developer mode enabled.
- **AdsPower**: for a team managing many accounts, with a paid plan and API-key access.
- **HubStudio**: for a team with many environments that are opened a few
  times a day (billed per open); requires a VIP-or-above plan.
- **Zhanfu**: for a team already on the Ziniao family tools that wants
  per-member store authorization.
- **BitBrowser**: for a team managing many accounts, to start on the free plan.
- **Wenmai**: for a team managing many accounts, with a device bound to each store.
- **Yuehulian**: for a team managing many accounts, with automatic client startup and sign-in.
- **Feikua**: for a team that already manages its stores in Feikua.

## A task cannot open the store: error quick reference

A task opens the store's browser first. When that fails, the task ends
with a red banner saying why (the AI gets the same message and is
stopped — it does not keep trying on its own). Match the banner text:

<details markdown="1" id="error-login-required"><summary><b>"The browser client is signed out"</b></summary>

The browser client the store lives in (Ziniao, Yuehulian and the like)
was signed out, and no saved login exists to sign it back in
automatically. Open that client on this machine, sign in once, then
retry the task.

</details>

<details markdown="1" id="error-client-not-running"><summary><b>"The browser client is not running"</b></summary>

The browser client the store lives in isn't open, or is still starting.
Open it and retry the task; if it keeps happening, restart the client.

</details>

<details markdown="1" id="error-account-mismatch"><summary><b>"The client is signed into a different account than the saved one"</b></summary>

The client is signed into a different account than the one saved when
the store was bound (a teammate may have switched accounts). Sign out
in the client and sign back into the account used at binding time; or
delete the store here and re-bind it under the current account.

</details>

<details markdown="1" id="error-api-not-enabled"><summary><b>"The client's local API is switched off"</b></summary>

These clients ship a "local API" for automation, usually switched off
by default. Turn it on in the client's settings (look for API /
automation / local API), then retry the task.

</details>

<details markdown="1" id="error-plan-required"><summary><b>"The client's local API needs a paid plan"</b></summary>

This browser's local API is a paid feature the current account's plan
does not include. Upgrade the account on the vendor's site (or pick a
plan with API access), then retry the task.

</details>

<details markdown="1" id="error-store-unavailable"><summary><b>"The client opened this store but says it cannot be used"</b></summary>

The store exists in the client but cannot be opened — for example no
device is bound to it, or it is expired or disabled. The banner quotes
the client's own words; open the client, find the store, fix what it
asks for and retry.

</details>

<details markdown="1" id="error-store-not-found"><summary><b>"The store was not found in the browser client"</b></summary>

The store bound here no longer exists in the client (deleted, or not
visible to the signed-in account). Check it is still there and visible;
if not, delete the store in Vibe Seller and bind it again.

</details>


<details markdown="1" id="error-browser-start-failed"><summary><b>"The store browser could not be started; cause unknown"</b></summary>

The banner quotes what the client replied. Match it against the cases
that have really happened, then press Retry:

- **"此账号未开通 WebDriver 权限"** (Ziniao, WebDriver not enabled): the main account enables WebDriver login for this sub-account on the Ziniao Open Platform; see the [Ziniao guide](ziniao.en.md#prerequisites-developer-mode-and-webdriver-login).
- **"检测到您在新终端登录"** (Ziniao, new device): same steps as a first sign-in; see ["检测到您在新终端登录"](ziniao.en.md#检测到您在新终端登录-when-binding-a-store).
- **"This store's Ziniao window from an earlier run is still open"** (Ziniao): close that store's window in Ziniao (or quit Ziniao completely).
- **The start call got no answer** (the reply says `HTTP 000` / no answer): restart Vibe Seller, then retry the task.

</details>


## Per-browser setup guides

- [Chrome: Setup Guide](chrome.en.md) — built in, nothing to install;
  creating a store, the first sign-in, where the profile lives, common
  issues.
- [Ziniao: Setup & Common Errors](ziniao.en.md) — enable developer mode,
  binding, errors, the WSL launcher, credential storage.
- [AdsPower: Setup Guide](adspower.en.md) — download, generate an API key,
  binding, profiles must use the SunBrowser kernel, auto-start.
- [HubStudio: Setup Guide](hubstudio.en.md)
- [Zhanfu: Setup Guide](zhanfu.en.md) — download, a plan with API
  access, binding, auto-login, Windows and macOS.
- [BitBrowser: Setup Guide](bitbrowser.en.md) — download, sign in once,
  binding, Windows and macOS.
- [Wenmai: Setup Guide](wenmai.en.md) — download, create an enterprise
  account and authorise stores, bind a device, binding, one account per
  machine, auto-login.
- [Yuehulian: Setup Guide](yuehulian.en.md) — download, create a team
  account, binding, one account per machine, auto-login, Windows and
  macOS plus WSL.
- [Feikua: Setup Guide](feikua.en.md)
