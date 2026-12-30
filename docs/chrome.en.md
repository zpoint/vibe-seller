---
title: "Chrome Browser AI Automation: Setup Guide"
description: Chrome in Vibe Seller — the built-in browser with nothing to install, when to pick it over an anti-detect browser, creating a store and proxy settings, the first sign-in (one-time codes and passkeys are yours), where the profile lives and how to reset it, and common messages and errors.
---

# Chrome: Setup Guide

Chrome is Vibe Seller's built-in ordinary browser: the Chromium that comes with Vibe Seller, started by Vibe Seller whenever a task needs it. There is nothing to install and no account to register, and it never touches the Chrome you use day to day.

**The Chrome option supports Windows, macOS and Linux, and WSL is also supported** (showing the browser window from WSL needs WSLg).

Not using a Chrome store? Skip this page; Vibe Seller supports other browsers too — see [Browsers](browsers.en.md).

## When to pick Chrome

- For one store you run yourself, or public-web work (search, tracking lookups, supplier sites), when you don't want another browser to install.
- Each Chrome store has its own profile: its login stays with that store and survives across tasks; several Chrome stores can run at the same time, with no one-account-per-machine limit.
- Chrome gives you **no per-store browser fingerprint or IP isolation**: every Chrome store on the same computer looks to a site like the same browser environment from the same network exit, unless you set a proxy for that store. To manage several seller accounts on one computer with anti-detect isolation, pick an anti-detect browser — see [Which browser backend?](browsers.en.md#which-browser-backend).
- A Chrome store has a single browser and no Chrome auxiliary browser — see [Store Browser & Auxiliary Browser](browsers.en.md#store-browser--auxiliary-browser).

## Creating a Chrome store

1. Click "**+ New Store**" in the home page's left sidebar and type a "**Store Name**";
2. Under "**Browser Backend**", pick "**Chrome**" (it is the default);
3. To route the store through a proxy, tick "**Use proxy**" and fill "**Proxy Server**" and "**Proxy Bypass**"; skip this and the browser follows this computer's system proxy;
4. Click "**Create**".

If you normally open the store in a fingerprint (anti-detect) browser, choose that browser when you create the store instead of filling in a proxy here. Not sure? See [Which browser should a store use?](faq-platforms.md#which-browser).

How to fill in the proxy:

- **Proxy Server**: **if you never set up a proxy for this store, leave it empty; with a VPN there is no proxy address to look for either**. If you did, enter the same address, written like `http://127.0.0.1:7890`; `socks5://host:port` works too, and one that needs a login is written `http://user:password@host:port`;
- **Proxy Bypass**: hosts that skip the proxy, comma-separated, e.g. `.amazon.com,.google.com`.

From then on Vibe Seller opens the store's browser by itself when the AI runs a task for the store — you never have to open it. To change the proxy later: "**Settings → Stores**" → "**Edit**" on the store. The browser backend cannot be changed after creation; to switch, create a new store.

## First sign-in

The Chrome store's profile remembers your logins, but the first time you reach a seller center (or any other site that needs a login) you usually sign in once:

1. When a task reaches a page that needs a login, the browser window opens; if the page is waiting for you to sign in, or shows a slider or SMS check, the AI stops and leaves you a question card in the task;
2. Complete that step yourself in the store's browser window that opened: type the account and password, drag the slider, enter the SMS or email code, finish the passkey check. Whatever the browser already holds — an existing login, a remembered password — the AI uses; one-time codes and passkeys it does not do for you, and it never looks on this computer for your password;
3. Once you're signed in, reply in the task (e.g. "Signed in, go ahead") and the AI carries on from where it stopped.

After the sign-in, cookies (session cookies included) and localStorage stay in the profile: after the task ends, the browser closes or Vibe Seller restarts, the next task uses that login until the site expires it or asks for verification again (common after a sensitive action or long inactivity). When the site asks again, complete that step the same way.

!!! note "Don't see the browser window?"
    The browser window opens by default. If "**Run browsers in the background**" was turned on under "**Settings → General**", browsers run with no window; turn it off before a manual sign-in (browsers restart when you switch it, and running tasks may be interrupted).

## Where the profile lives and how to reset it

Each Chrome store keeps its browser profile on the computer running Vibe Seller:

- macOS / Linux: `~/.vibe-seller/browser_profiles/<store folder>/`
- Windows: `C:\Users\<your-name>\.vibe-seller\browser_profiles\<store folder>\`

To clear a store's login (switch accounts, sign in from scratch): delete the store under "**Settings → Stores**" and create a new store with the same name — it starts from a clean profile. Ticking "**Also delete local files**" in the delete dialog removes the store's knowledge files and browser profile right away (a Chrome store will need to sign in again afterwards). Renaming a store under Settings → Stores keeps its login: the profile moves with the store.

## Common messages / errors

<details markdown="1" id="browser-engine">
<summary><b>"Chrome browser engine … is still being downloaded" or "Executable doesn't exist"</b></summary>

The browser engine is not ready yet. The first start after a Vibe Seller upgrade downloads about 250 MB of engine — wait a few minutes and retry; or run `vibe-seller install-browser` on this computer to install it right away. The engine is also checked and installed at every startup, with logs under `~/.vibe-seller/logs/`.

</details>

<details markdown="1" id="no-display">
<summary><b>A Linux server fails to start: no XServer</b></summary>

A Linux server without a desktop has nowhere to show the browser window, and the task reports the browser was launched headed without a XServer running. Turn on "**Run browsers in the background**" under "**Settings → General**" and retry, or give the server a virtual display such as Xvfb. Not needed on Windows or macOS.

</details>

<details markdown="1" id="window-closed">
<summary><b>The browser window was closed during a task</b></summary>

Nothing to fix: the next time the browser is used Vibe Seller reopens it with the same profile, login included.

</details>

<details markdown="1" id="proxy">
<summary><b>Pages won't load after ticking "Use proxy"</b></summary>

Check the proxy server's address and port are reachable from this computer; if it needs a login, write it as `http://user:password@host:port`. To go without the store proxy, untick "**Use proxy**" — the browser then follows this computer's system proxy. Save with "**Edit**" under "**Settings → Stores**", then retry the task.

</details>

<details markdown="1" id="wsl2-server">
<summary><b>Running Vibe Seller as a server in WSL2 and you need the Chrome window on Windows</b></summary>

The Chrome option runs Vibe Seller's own Chromium, and a WSL2 service has no WSLg display to show its window. The deployment guide covers a native Windows Chrome backend, `winchrome`, set at deployment time (it is not offered in the new-store form): see [Windows + WSL2 Deployment Guide](windows-setup.md#7-browser-automation--native-windows-chrome-winchrome-backend).

</details>
