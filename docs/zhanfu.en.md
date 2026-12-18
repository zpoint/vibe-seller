---
title: "Zhanfu Browser AI Automation: Setup Guide"
description: One page on connecting Zhanfu to Vibe Seller — download and install, create a member and authorize stores, what to fill in when binding (account and password), one account per machine, auto sign-in, and how to read the common messages and errors.
---

# Zhanfu: Setup Guide

Zhanfu (站斧) is an anti-detect browser from the Ziniao family ([site](https://www.zhanfubrowser.com/), Chinese only). Once bound, Vibe Seller opens your stores through the client's built-in local API and then drives the store pages over CDP.

**The Zhanfu backend supports Windows and macOS, including WSL.**

If you don't use Zhanfu, skip this page. Vibe Seller supports other browsers too — see [Browsers](browsers.en.md).

## Download and Install

1. Open the [download page](https://www.zhanfubrowser.com/) and install the client for your system (Windows / Mac). The client must be **5.2.12 or newer**.
2. Start it and sign in at least once by hand, to confirm the account works and you can see your store list. After that Vibe Seller launches the client automatically, and signs an expired session back in with the saved account.

The client can keep starting the normal way — no special automation setup is needed; Vibe Seller finds its API on its own.

## Create a Member and Authorize Stores

Zhanfu accounts have roles: **boss**, **manager** and **member**. Vibe Seller signs the client in with the account you saved, and operates the stores that account can see:

1. With the boss account, open **企业管理 (Enterprise) → 成员管理 (Members) → 全部成员 (All members)** in the client and create (or pick an existing) member account.
2. Authorize the stores this member may operate: click **授权 (Authorize)** in the member's row and tick the stores. A member sees only its authorized stores; with none authorized, Vibe Seller lists no stores.
3. Note the account's **username and password** — that is what you fill into Vibe Seller.

!!! warning "Stores must use a Chrome kernel"

    A store's browser kernel must be a **Chrome kernel** (Zhanfu's 126 / 130 / 137 / 140 kernels are all Chrome kernels); Firefox-kernel stores cannot be automated. Set it when creating or editing the store — see [Stores must use a Chrome kernel](browsers.en.md#stores-must-use-a-chrome-kernel).

## What to Fill In When Binding

When creating a store, pick「Zhanfu」as the browser backend, in the same form as Ziniao:

1. Click「+」at the right of the account bar, fill in two fields and save:

| Field | What it is |
|---|---|
| Username | The username of your Zhanfu account (boss or member) |
| Password | That account's password |

2. After saving, Vibe Seller loads the store list this account can see. If the client exited or the session expired, it signs back in automatically — tasks are not interrupted by a signed-out client.
3. Pick the store for this shop in「Select a store...」and click Create.

## One Zhanfu Login per Machine

Like Yuehulian, Vibe Seller stores one Zhanfu account per machine: the account bar has **a single「+」** with no edit / delete — clicking「+」again with a new account **overwrites** the saved one.

If this machine already has Zhanfu stores bound, adding a new account is refused. To switch accounts: delete every Zhanfu store in Settings → Stores first, then click「+」and bind stores under the new account.

## Common Messages / Errors

<details id="not-logged-in">
<summary>Told you are not logged in</summary>

Check the username / password saved under「+」and that the client can be signed into by hand, then click Refresh. Five consecutive wrong passwords lock the account for a while — Vibe Seller signs in at most once per save and never retries in a loop.
</details>

<details id="no-stores">
<summary>The store list is empty</summary>

The signed-in account has no stores authorized. Ask the boss to authorize stores for the member in the Zhanfu client (企业管理 → 成员管理 → 全部成员), then click Refresh.
</details>

<details id="first-task-reopen">
<summary>The Zhanfu client closed and reopened once on the first task</summary>

Normal: when Zhanfu was opened normally and is not yet serving its automation API, Vibe Seller closes it and reopens it once (open store windows close with it), like Ziniao; the client then keeps running that way.
</details>

<details id="closed-mid-task">
<summary>Closed the Zhanfu client during a task</summary>

Nothing to do: the next browser use relaunches the client, reopens the store and reconnects.
</details>

<details id="hand-opened">
<summary>Opened a store by hand in the client</summary>

The task attaches to that already-open window — it does not reopen it, and it does not close and reopen it.
</details>

<details id="cannot-start">
<summary>Told the Zhanfu client could not be started</summary>

Open Zhanfu by hand; if it is installed in an unusual location, save the client path in Settings, then click Refresh.
</details>

<details id="firefox-kernel">
<summary>Told the store does not use a Chrome kernel</summary>

The store uses a Firefox kernel in Zhanfu. Edit the store in the client and switch its kernel version to a Chrome kernel (126 / 130 / 137 / 140), then retry.
</details>

<details id="one-account">
<summary>Want to switch to another Zhanfu account</summary>

See One Zhanfu Login per Machine above: delete every Zhanfu store first, then add the new account.
</details>

<details id="where-credentials">
<summary>Where credentials are stored</summary>

The username and password are stored in your local `~/.vibe-seller/data/vibe_seller.db` (SQLite). The password is encrypted at rest and decrypted in memory only at the moment of auto sign-in; the API never returns it to the frontend. Because one Zhanfu account is stored per machine, every Zhanfu store shares this credential.
</details>

| Message | Meaning / what to do |
|---|---|
| Not logged in — sign in to the Zhanfu client once (that is enough), then Refresh. | The session expired. Check the saved credentials, or sign in by hand once. |
| The store's Zhanfu client is not signed in. Open the Zhanfu client on this machine and sign in, then click Retry. | Same, in the task view. |
| 站斧未登录且没有保存的账号密码。请在设置里填写站斧账号和密码，或在站斧客户端里手动登录 | Save the account and password as above, or sign in by hand once. |
| 站斧账号或密码不对，请在设置里重新填写（保存后只会再自动登录一次） | Wrong password (the message carries Zhanfu's own error text, e.g. 「还有4次将锁定」). Re-enter the account and password; only one more attempt is made per save, to avoid the lockout. |
| 自动登录已暂停：在站斧客户端里登录一次，或重新保存站斧账号后会再试一次。 | Zhanfu refused the auto sign-in (its own text rides along, e.g. a rate limit or an account lock). Sign in by hand once, or re-save the account. |
| 这个站斧账号可能已在另一台电脑登录，本机自动登录已暂停。请在站斧客户端里重新登录（或确认只在一台电脑上使用），然后重试 | Use the account on one computer only, then sign in by hand once. |
| 站斧自动登录没有成功，请手动打开站斧客户端登录一次，然后重试任务 | Sign in by hand once, then retry the task. |
| Couldn't start the Zhanfu client — open it manually (or check it's installed), then click Refresh. | Open the client by hand, or save the correct client path. |
| The Zhanfu client is not running. Start the Zhanfu client on this machine, then click Retry. | Same, in the task view. |
| No visible stores for this login — a member account needs stores authorized by the boss in the Zhanfu client (企业管理 → 成员管理). | Have the boss authorize stores for the member. |
| Store not found — check the name, or that it is visible to this login. | The account cannot see this store (deleted or not authorized). |
| This store was not found in the Zhanfu client. Check it still exists there and is visible to the signed-in account, then click Retry. | Same, in the task view. |
| 站斧里找不到这个店铺，或它一直没能打开：可能被删了，或者不在当前登录账号的可授权范围内。 | The store does not exist or never finished opening: confirm it exists and is visible to the account. |
| The store exists but cannot be opened right now — the message says why. | The client named the reason (e.g. a Firefox kernel, a device problem); fix it in the client. |
| The Zhanfu client opened this store but says it cannot be used right now. Check the store's status in the Zhanfu client, then click Retry. | Same, in the task view. |
| This store doesn't use a Chrome kernel, so it can't be automated. Switch its kernel to Chrome in the client. | Switch the store's kernel version to a Chrome kernel. |
| This store does not use a Chrome kernel in the Zhanfu client, so it cannot be automated. Switch the store's kernel to Chrome in the Zhanfu client, then click Retry. | Same, in the task view. |
| This browser doesn't support this system. | The Zhanfu backend supports Windows, macOS, including WSL. |
