---
title: "Feikua browser AI automation: setup guide"
description: "Connect the Feikua browser to Vibe Seller: install it, create a team account, sign in to the client, what to enter when binding a store, one account per machine, and common sign-in questions."
---

# Feikua: Setup Guide

Feikua (飞跨浏览器) is an anti-detect browser for cross-border e-commerce ([website](https://www.feikua.net/)). Once bound, Vibe Seller opens your stores through its built-in local API, then controls the store pages over CDP to run tasks.

## Download and install

Download the client for your system from the [download page](https://www.feikua.net/download.html) and install it.

## Create a team account

Feikua signs members in with a team name, a username and a password. Sign in to the Feikua client with the main account and open **团队管理 → 成员管理** (team → members) on the left:

1. The first time, click 「升级为团队账号」 (upgrade to a team account) and enter a team name.
2. Click **▼** next to 「添加成员」 (add member), choose 「单个添加」 (add one), enter a name, username and sign-in password, pick a role, then click 「确认」 (confirm).
3. On that member's row, click **授权 → 授权店铺** (authorize → stores) and tick the stores Vibe Seller should work on.
4. Note the **team name**, **username** and **password**. You enter them when binding.

!!! tip "Need more members?"

    A team that has not completed identity verification can have up to 10 members. Verified teams have no limit.

## Sign in to the Feikua client

Sign in with a **team member account**:

1. Open the Feikua client and click 「团队成员登录」 (team member sign-in) on the sign-in page.
2. Enter the team name, username and password, then sign in.
3. Check that you can see the stores Vibe Seller should work on.

!!! warning "Before first use, sign in once by hand"

    On the computer where Vibe Seller is installed, open the Feikua client and sign in with the steps above.

## What to enter when binding

When creating a store, choose **Feikua** as the browser backend, then click **+** next to the account:

| Field | What it is |
|---|---|
| Team name | The name of your Feikua team |
| Username | The team member's sign-in username |
| Password | That member's password |

After you save, Vibe Seller loads the stores this member can see. Pick this store under **Select a store...** and click **Create**.

!!! tip "No stores in the list?"

    A member sees only the stores granted to them. Ask the Feikua team's main account to grant this member access to the stores in Feikua, then click **Refresh**.

## One Feikua account per machine

All Feikua stores on a machine share one Feikua account. To switch accounts, first delete every Feikua store under **Settings → Stores**, then add the new account.

## Common messages / errors

<details id="mac-sign-in">
<summary>A signed-out message on a Mac</summary>

Open the Feikua client on that Mac, sign in through 「团队成员登录」, then click **Refresh** (or **Retry** in a task). Saving the account again in Vibe Seller does not sign the Mac client in.
</details>

<details id="client-restarted">
<summary>On Windows, the client looks signed out right after it restarts</summary>

The client needs a few seconds to restore its session, and Vibe Seller waits for it. If the session does not come back, Vibe Seller signs in with the saved account. If you still see a signed-out message, check the team name, username and password, or sign in once in the client by hand.
</details>

<details id="first-sign-in">
<summary>Automatic sign-in did not work</summary>

Check the saved team name, username and password first. If one was wrong, save them again and Vibe Seller tries once more. If they are right, open the Feikua client, sign in once through 「团队成员登录」, then click **Refresh** or **Retry**.
</details>

<details id="hand-opened">
<summary>The store is already open in Feikua</summary>

On Windows, the task closes that store window and opens it again, so anything unsaved in it is lost. On a Mac, Vibe Seller cannot close it for you: close the store's window in Feikua first, then click **Retry**.
</details>

<details id="store-check">
<summary>The store check did not pass</summary>

Feikua checks a store's network environment every time it opens, and enters the store only after the check passes. If it does not pass, open the store by hand in the Feikua client, fix the network or device as the check page says, close the window, then click **Retry**.
</details>

<details id="blocked-site">
<summary>A page shows 「该网站暂不支持访问」 (this site cannot be visited)</summary>

This is a Feikua restriction: until the Feikua account has completed real-name verification (实名认证), its store browsers can only open sites on Feikua's allowlist. Complete the verification in Feikua's personal center (个人中心), then retry the task.
</details>

<details id="where-credentials">
<summary>Where the account and password are stored</summary>

In your local `~/.vibe-seller/data/vibe_seller.db` (SQLite). The password is encrypted at rest, decrypted only for automatic sign-in, and never returned to the frontend by the API.
</details>

| Message | Meaning / what to do |
|---|---|
| Feikua is not signed in. Open the Feikua client, sign in through 「团队成员登录」 (team member sign-in), then click Refresh. If you saved an account here, also check its team name, username and password. | The Feikua client is signed out and automatic sign-in did not work. Sign in inside the client, or save the right account. |
| The store's Feikua browser is not signed in. Open the Feikua client on this machine, sign in through 「团队成员登录」 (team member sign-in), then click Retry. If you saved an account in Settings, also check its team name, username and password. | Same, as shown inside a task. |
| The signed-in Feikua account cannot see any stores. Use the main account to grant this member access to stores in Feikua, then click Refresh. | No store has been granted to this member yet. |
| Couldn't start the Feikua client — open it manually (or check it's installed), then click Refresh. | Open the Feikua client by hand, or install it first. |
| The Feikua client is not running. Start the Feikua client on this machine, then click Retry. | Same, as shown inside a task. |
| This store was not found in the Feikua client. Check it still exists there and is visible to the signed-in account, then click Retry. | The store was deleted, or is not granted to the signed-in member. |
| The Feikua client opened this store but says it cannot be used right now. Check the store's status in the Feikua client, then click Retry. | The store check did not pass, or the store was opened by hand. See the two entries above. |
