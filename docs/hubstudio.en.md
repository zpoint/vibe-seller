---
description: One page for connecting HubStudio to Vibe Seller — download, a plan with API access, what to fill in (APP ID / APP Secret / team code), one login per machine, and common messages and errors.
---

# HubStudio: Setup Guide

HubStudio is an anti-detect browser ([official site](https://www.hubstudio.cn/)). Once bound, Vibe Seller opens environments through its local API and controls the store page through CDP to run tasks.

**The HubStudio backend supports Windows and macOS; WSL is also supported.**

Not using HubStudio? Skip this page; Vibe Seller supports other browsers too — see [Browsers](browsers.en.md).

## Download and install

1. Open the [download page](https://www.hubstudio.cn/download), download the client for your system (Windows / Mac) and install it.
2. Start and sign in once by hand to confirm the account works and you can see your environment list.

## Plan and API access

HubStudio's local API is only available to paid teams: the free plan opens 20 environments a day but has **no API access**; VIP and above include the API (500+ opens a day) and 1 API seat.

To upgrade: click 升级 (Upgrade) at the bottom left of the client, or open **费用 (Billing) → 团队账户 (Team account) → 升级套餐 (Upgrade plan)**; Alipay, WeChat and balance payments are accepted.

## What to fill in when binding

When creating a store, pick HubStudio as the browser backend — the same form as Ziniao:

![Creating a store with HubStudio](images/hubstudio_form_zh.png)

1. Click the **+** next to the account row, fill in three fields and save:

![The HubStudio credential form](images/hubstudio_credentials_zh.png)

| Field | What it is | Where to get it |
|---|---|---|
| APP ID | The team's API application id | Client top navigation **开发者中心 (Developer Center) → 浏览器&云手机API (Browser & Cloud Phone API)**, the Local API section |
| APP Secret | The matching application secret | Same place — click the copy icon |
| Team code | The team to operate on | Click your **avatar (top right) → 用户中心 (User Center) → 团队信息 (Team Info)** |

2. After saving, Vibe Seller loads the environment list this team can see. When the client's session expires, it signs back in **automatically** with these three fields, so tasks are not interrupted by a signed-out client — that is why the form asks for API credentials, never your account password.
3. Pick this store's environment in the picker and click Create.

!!! warning "Stores must use a Chrome kernel"

    Set the environment's browser to **ChroBrowser** (the Chrome kernel): a FireBrowser (Firefox kernel) environment cannot be opened by a task. Choose it in the 浏览器 (browser) field when creating or editing an environment — see [Stores must use a Chrome kernel](browsers.en.md#stores-must-use-a-chrome-kernel).

## One HubStudio login per machine

Like Yuehulian, Vibe Seller keeps one HubStudio team's credentials per machine, so the account row has **only a +** — no edit or delete. Clicking + with a new set of credentials **overwrites** the saved one.

If any HubStudio stores are already bound on this machine, adding new credentials is refused. To switch teams: delete every HubStudio store under Settings → Stores first, then click + and bind stores again.

## Common messages / errors

<details id="free-plan">
<summary>“The local API requires a paid plan”</summary>

The team's plan has no API access (the free plan does not). Upgrade to VIP or above in the client (费用 → 团队账户) and retry.
</details>

<details id="not-logged-in">
<summary>Signed out, or auto-login did not work</summary>

Check that the APP ID / APP Secret / team code saved under + match what the client shows (see the table under “What to fill in when binding”), then click Refresh. Signing in inside the HubStudio client once also works.
</details>

<details id="cannot-start">
<summary>Could not start the HubStudio client</summary>

Open HubStudio by hand; if it is installed in an unusual location, save the client path in Settings, then click Refresh.
</details>

<details id="closed-mid-task">
<summary>HubStudio was closed during a task</summary>

Nothing to do: the next browser use relaunches the client, opens the environment and restores the connection.
</details>

<details id="hand-opened">
<summary>An environment was opened by hand in the client</summary>

The task attaches to that already-open window — it is not reopened, and never closed-and-reopened.
</details>

<details id="daily-opens">
<summary>An environment stopped opening, the client says opens are used up</summary>

The plan's daily open count is exhausted (VIP: 500 a day). It resets the next day; if that happens often, raise the count in the client (费用 → 团队账户 → 更改套餐).
</details>

<details id="firefox-kernel">
<summary>“The environment does not use a Chrome kernel”</summary>

The environment uses FireBrowser (the Firefox kernel) in HubStudio. Edit it in the client and switch 浏览器 (browser) to ChroBrowser, then retry.
</details>

<details id="one-account">
<summary>Switching to another HubStudio team</summary>

See “One HubStudio login per machine” above: delete every HubStudio store first, then add the new credentials.
</details>

<details id="where-credentials">
<summary>Where credentials are stored</summary>

The APP ID, APP Secret and team code are stored in your local `~/.vibe-seller/data/vibe_seller.db` (SQLite). The APP Secret is encrypted at rest, decrypted in memory only for the moment of auto-login, and never returned to the frontend by the API. One set of HubStudio credentials is kept per machine and shared by every HubStudio store.
</details>

| Message | Meaning / what to do |
|---|---|
| The client is signed out and auto-login failed. Check the HubStudio APP ID / APP Secret / team code in Settings (client: Developer Center → Browser & Cloud Phone API for the first two, User Center → Team Info for the team code), or sign in inside the HubStudio client, then click Refresh. | The session expired and auto-login failed. Check the three credentials, or sign in once by hand. |
| The client is signed out and auto-login failed. Check the HubStudio APP ID / APP Secret / team code (client: Developer Center → Browser & Cloud Phone API for the first two, User Center → Team Info for the team code), or sign in inside the HubStudio client, then click Retry. | Same, as shown inside a task. |
| HubStudio 的本地 API 需要付费套餐：在客户端「费用」→「团队账户」升级 VIP 或以上（含 API 权限与 API 坐席）后重试。/ The HubStudio local API needs a paid plan: upgrade to VIP or above in the client (费用 → 团队账户), then retry. | The team's plan has no API access. Upgrade, then retry. |
| Couldn't start the HubStudio client — open it manually (or check it's installed), then click Refresh. | Open the client by hand, or save the correct client path. |
| The HubStudio client is not running. Start the HubStudio client on this machine, then click Retry. | Same, as shown inside a task. |
| The HubStudio client's local API needs a paid plan. Get a plan that includes API access for the HubStudio account, then click Retry. | Same, as shown inside a task. |
| This store was not found in the HubStudio client. Check it still exists there and is visible to the signed-in account, then click Retry. | Confirm the environment exists and is visible to this team. |
| The HubStudio client opened this store but says it cannot be used right now. Check the store's status in the HubStudio client, then click Retry. | Check the environment's status (e.g. daily opens exhausted), fix it, retry. |
| This store does not use a Chrome kernel in the HubStudio client, so it cannot be automated. Switch the store's kernel to Chrome in the HubStudio client, then click Retry. | Switch the environment's browser to ChroBrowser. |
| This browser doesn't support this system. | The HubStudio backend supports Windows and macOS; WSL is also supported. |
