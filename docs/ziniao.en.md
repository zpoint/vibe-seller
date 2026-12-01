---
description: Ziniao with Vibe Seller in one page — how this differs from using the Ziniao CLI directly, developer-mode and WebDriver prerequisites, what to fill in when binding a store, the WSL launcher, and common statuses / errors (including where the credentials are stored).
---

<a id="ziniao-setup-guide"></a>

# Ziniao: Setup Guide {#ziniao-setup--common-errors}

Ziniao is a third-party anti-detect browser; Vibe Seller drives it over CDP through its developer (WebDriver) mode, and browser fingerprints stay isolated between Ziniao accounts — the right choice for stores on marketplaces with strict risk control. Before your first Ziniao store, the BOSS (admin) account has to do two one-time setups on the Ziniao side.

A Ziniao store's tasks also get a Chrome auxiliary browser for the logistics and overseas sites Ziniao can't open — see [Two browsers working together](browsers.en.md#store-browser--auxiliary-browser).

If you don't use Ziniao, skip this page. Vibe Seller supports other browsers too; see [Browsers](browsers.md).

**How to use this page:**

- **Connecting Ziniao for the first time**: read [Prerequisites](#prerequisites-developer-mode-and-webdriver-login) and have the main account grant the two permissions; then read [What you fill in](#what-you-fill-in-when-binding-a-store) and [Picking a Ziniao account reopens Ziniao](#picking-a-ziniao-account-reopens-ziniao), and go create the store.
- **An error while binding**: find the matching entry in [Common statuses / errors](#common-statuses--errors) at the bottom — ["无权限通过 webdriver 登录"](#无权限通过-webdriver-登录-when-binding-a-store) or ["检测到您在新终端登录"](#检测到您在新终端登录-when-binding-a-store).
- **Vibe Seller runs inside WSL**: also read [getting Ziniao into developer mode (ziniao_webdriver.bat)](#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat).
- The rest (install folder, where credentials are stored) is detail; read it when you need it.

## How is this different from using the Ziniao CLI directly?

At the "open a page and operate it" layer both drive the same browser backend (Vibe Seller rides Ziniao too), but the attachment differs: the Ziniao CLI never connects to the browser itself — every browser action goes through a fixed command table exposed by a bridge service built into the Ziniao client, and what that table lists is all it can do; Vibe Seller speaks native CDP straight to the store browser kernel, where the full protocol is available, unbounded by any command table. So everything the Ziniao CLI can do to a webpage, Vibe Seller can do too — and the reverse does not hold: some operations Vibe Seller performs are simply not in the Ziniao CLI's command table. A few concrete scenarios:

- **Hover**: many backends have menus that only open when the mouse rests on them, and report charts that only show their values on hover — the AI dispatches real mouse events the page cannot tell apart from a human's
- **Downloading a report**: the agent clicks "export" and the file lands in the store's own folder, ready to be opened and crunched into a conclusion; the Ziniao CLI has no download command, so the report drops into the system downloads folder where the agent cannot reach it
- **Several tasks on one store**: in one store's browser, one task tunes ads while another checks stock, side by side in separate tabs

Vibe Seller is bounded by nothing but the browser kernel itself. On top of that, Vibe Seller is a whole framework — a memory per store, built-in Skills and integrations, a team panel — none of which the Ziniao CLI has. See [Core Concepts](concepts.md).

While a task runs, Vibe Seller takes over that store's browser window — don't operate the same window by hand. Several stores can run at the same time (the one queue: tasks on different countries of the same platform within one store wait their turn, because switching country reopens the session). See [Running several stores at once](stores.en.md#running-several-stores-at-once).

## Prerequisites: developer mode and WebDriver login

The BOSS (admin) account has to do two one-time things before a sub-account can bind a store:

1. **Enable developer mode for the company on the [Ziniao Open Platform](https://open.ziniao.com/docSupport?docId=99)**. Without it, Ziniao rejects the login with `statusCode: -10003` — Ziniao's own error for "developer mode isn't enabled for this company".
2. **Tick the WebDriver-login option for the sub-account** that will log in via WebDriver. Without it, binding a store shows "无权限通过 webdriver 登录" — see ["无权限通过 webdriver 登录"](#无权限通过-webdriver-登录-when-binding-a-store) below.

Why developer mode: Ziniao runs in exactly one mode at a time:

- **Normal mode** — what you get when you double-click the Ziniao icon. UI-only, designed for manual daily work. No remote control.
- **Developer mode (WebDriver)** — same Ziniao install, launched with extra flags so it exposes an HTTP API on `127.0.0.1:16851`. This is the only mode Vibe Seller (or any external tool) can drive.

The two modes share one Ziniao process, so they can't run side by side. Switching requires restarting Ziniao:

- **Windows / macOS**: Vibe Seller handles the swap itself. When a task first uses a Ziniao store's browser, and when store setup loads the store list, if Ziniao isn't answering in developer mode (closed, opened by hand in normal mode, or leftovers from a crash) it closes every Ziniao process and relaunches it with `--run_type=web_driver` — no questions asked. So a Ziniao window you opened yourself gets closed and reopened — but only then: a task that never opens the browser leaves it alone. It waits up to 2 minutes for Ziniao to answer, and if it doesn't, closes it and tries once more.
- **WSL**: WSL can't restart a Windows-side app across the VM boundary, so the Windows side runs a one-line `.bat` launcher that does the kill + relaunch (double-click it once). The steps are in [WSL: getting Ziniao into developer mode](#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat) below.

## What you fill in when binding a store

Add a Ziniao account with the "+" button in the new-store form (backend "Ziniao") — three fields:

| Field | What it is |
|---|---|
| Company | Your Ziniao enterprise company identifier |
| Username | The sub-account username under that company — Ziniao's own console calls it the "enterprise username" |
| Password | That sub-account's password |

Same credentials you use to log into Ziniao — Vibe Seller passes them to the developer-mode HTTP API to list your browser profiles and start sessions.

Why the password at all: developer-mode auth is plain account-and-password — no OAuth / token flow exists on the Ziniao side today. If that's a deal-breaker, use plain Chrome instead (new-store form, backend "Chrome").

## Picking a Ziniao account reopens Ziniao

When you create or edit a store, picking a Ziniao account (or clicking **Refresh**) loads that account's store list. If Ziniao isn't running in developer mode at that moment (closed, or in normal mode because you are using it by hand), Vibe Seller first closes Ziniao and reopens it in developer mode, without asking.

!!! warning "Ziniao windows you opened by hand are closed"
    Store windows you opened in Ziniao by hand close with it, and unsaved work in them is lost. Save and finish what you are doing in Ziniao before binding a store.

Reopening usually takes from a few seconds to a couple of minutes; the page shows how long it has waited, and the store list appears when Ziniao is ready. A Ziniao already running in developer mode is not restarted. On WSL, Vibe Seller never closes Ziniao itself; follow the [launcher steps](#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat) instead.

## WSL: getting Ziniao into developer mode (ziniao_webdriver.bat) {#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat}

Ziniao is installed on the Windows side while Vibe Seller runs inside WSL, and WSL can't restart a Windows app across the VM boundary — so a launcher does it on Windows:

1. Once you pick the Ziniao account, a "**Ziniao is not running or not in WebDriver mode.**" banner appears — click "**Download ziniao_webdriver.bat**" inside it.
2. Double-click it on Windows.
3. Back in WSL, hit "**Refresh**" on the Ziniao page in Vibe Seller — your accounts pop in automatically, no manual fields to fill. The on-screen steps read "Steps: 1) Download the .bat file below 2) Double-click it on Windows 3) Wait until it shows "ready" 4) Click Refresh".

![Download ziniao_webdriver.bat](images/setup_store_wsl_en.png)

If a task starts before Ziniao is ready, the error reads "Ziniao is not running. Please download and run ziniao_webdriver.bat on Windows, then retry." When Ziniao is open but in normal mode, Vibe Seller closes it for you — but WSL can't open it again, so double-click the `.bat` once more. Full Windows + WSL2 deployment, including this backend, is in the [Windows setup guide](windows-setup.md).

## Common statuses / errors

<details markdown="1" id="无权限通过-webdriver-登录-when-binding-a-store"><summary><b>"无权限通过 webdriver 登录" when binding a store</b></summary>

The BOSS (admin) account hasn't enabled WebDriver login for your sub-account yet. Follow [Ziniao's official guide](https://open.ziniao.com/docSupport?docId=99#%E7%AC%AC%E4%B8%80%E6%AD%A5%EF%BC%9A%E7%99%BB%E5%BD%95%E5%BC%80%E6%94%BE%E5%B9%B3%E5%8F%B0%E6%8E%A7%E5%88%B6%E5%8F%B00) and tick the WebDriver-login option in the Open Platform console:

![Ziniao Open Platform — enable WebDriver login](images/ziniao_webdriver_login.png)

The admin (BOSS) account has to do this once. After it's saved, your sub-account can log in via WebDriver and Vibe Seller will bind the store on the next refresh.

In the app this shows as Ziniao's own message (for example "无权限通过webdriver登录"), or, when Ziniao gives none, "WebDriver is not enabled for this account." followed by "The BOSS account must enable WebDriver in the developer console." Under it, **How to fix this** opens this section, and the **How to enable WebDriver** button opens Ziniao's guide above.

</details>

<details markdown="1" id="检测到您在新终端登录-when-binding-a-store"><summary><b>"检测到您在新终端登录" when binding a store</b></summary>

Ziniao's new-device check: this account is logging in on this computer for the first time, and
Ziniao wants one manual approval first. Do this:

1. **Quit Ziniao**: right-click the Ziniao icon in the taskbar (the menu bar / Dock on a Mac) and quit;
2. **Open Ziniao yourself** by double-clicking it — that starts the Ziniao you use by hand, not
   the one Vibe Seller launches;
3. **Log in to the same account by hand**: Ziniao says it's a new device — submit the approval
   request it offers;
4. **Have the admin (BOSS) account approve** the device in the Ziniao back office;
5. **Once the login works**, go back to Vibe Seller and click **Refresh**.

From then on Ziniao trusts this computer and the prompt doesn't come back.

</details>

<details markdown="1" id="any-install-folder-works-windows"><summary><b>Any install folder works (Windows)</b></summary>

On Windows, Vibe Seller needs the full path of `ziniao.exe` to launch it with flags. The default `C:\Program Files\ziniao` works, and so does anywhere else you installed it — `D:\紫鸟\ziniao`, a folder with spaces or Chinese characters, another drive. The lookup order:

1. the install path of the Ziniao process that was alive just before launch (recorded before the auto-restart closes it);
2. the registry App Paths / Uninstall entries (`InstallLocation`, `DisplayIcon`, …);
3. what the Desktop and Start-Menu shortcuts point at (Ziniao's own shortcut points wherever you installed it);
4. the conventional folders on every fixed drive (`X:\Program Files\ziniao`, `X:\Program Files (x86)\ziniao`, `X:\ziniao`, …).

Every hit is validated to really be `ziniao.exe` — an uninstaller is never mistaken for the client. If nothing checks out, the error lists everything that was searched; **open Ziniao once by hand from its shortcut and retry** (the next start records where it lives), or reinstall to the default folder.

</details>

<details markdown="1" id="where-the-credentials-are-stored"><summary><b>Where the credentials are stored</b></summary>

Everything lives in `~/.vibe-seller/data/vibe_seller.db` (local SQLite). Nothing is uploaded, and no telemetry path carries credentials out.

- **Password** is encrypted at rest with a key derived from your local install — decrypted in memory only when Vibe Seller calls the Ziniao HTTP API. The field is a password box that never echoes it back, and normal endpoints never hand it out: the one way to recover it is an admin clicking "Show / Copy" inside **Edit Ziniao Account**; ordinary users don't get that control and an external agent holding an API key is refused.
- **Company** and **username** are plain strings — identifiers, not secrets (same shape as an email address).
- If you ever see "The stored password can't be decrypted on this machine…" (for example after the database was copied to another install), click "**Edit Ziniao Account**" and type the password again.

Contributors curious about the exact encryption implementation can check the [developer guide](dev-guide.md).

</details>

| Message | Meaning / what to do |
|---|---|
| WebDriver is not enabled for this account. | The admin hasn't enabled WebDriver login for this sub-account. See ["无权限通过 webdriver 登录"](#无权限通过-webdriver-登录-when-binding-a-store) above. |
| Ziniao detected a login from a new device. Please open Ziniao manually to complete login verification, then come back and retry. | Ziniao's new-device check; approve the device once. See ["检测到您在新终端登录"](#检测到您在新终端登录-when-binding-a-store) above. |
| Ziniao is not running or not in WebDriver mode. | On WSL, run the launcher. See [WSL: getting Ziniao into developer mode](#windows-wsl-getting-ziniao-into-developer-mode-ziniao_webdriverbat) above. |
| Ziniao is not running. Please download and run ziniao_webdriver.bat on Windows, then retry. | Same fix: double-click `ziniao_webdriver.bat`, then retry. |
| Cannot launch Ziniao. Download and run ziniao_webdriver.bat on Windows. | Same fix. |
