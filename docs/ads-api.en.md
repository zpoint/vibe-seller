---
description: Move Amazon ad work from clicking the seller console in a browser to the Amazon Ads API — measured comparison, step-by-step binding, what happens after binding, troubleshooting (incl. unbinding).
---

# Amazon Ads API setup

Once bound, the agent's Amazon ad work stops clicking through the seller console in a browser and goes **straight to the Ads API** — steadier for tuning and bulk operations. **Amazon stores only, for now. Each store authorizes separately.**

Where each integration is configured and how they divide up: see the [Integrations overview](integrations.en.md).

## What binding buys you

|  | Browser path (unbound) | Ads API (bound) |
|---|---|---|
| How work runs | The agent clicks through the ad console in the store's browser | The agent calls the API — no browser |
| Stability | Depends on pages; redesigns and slow loads break it | Plain API calls; bulk operations stay steady |
| History | Only what the page shows right now | Historical bids and states, negatives, before/after of every change (no Amazon report carries these) |
| Change log | None | The service records every write and its outcome |

In our test the same ad task went from **147 minutes to 11**, with far fewer errors and far less need for a person to step in.

You never pick the path per task — the routing follows the **store's binding state**: authorized stores go over the API, unbound ones stay on the browser.

## Measured comparison

One store (Store A, AE marketplace), one report-only ad-optimization task, one model (MiniMax-M3.1-Flash) — run once over the Ads API and once through the browser:

| Metric | Ads API path | Browser path | Ratio |
|---|---|---|---|
| Total time (task created → done) | **11.1 min** | 147 min | 13× |
| Net execution (excl. user-wait & external pause) | **11.0 min** | 90.5 min | 8.2× |
| Assistant turns | **130** | 710 | 5.5× |
| Tool calls (of which browser / ads API) | 69 (0 / **21**) | 361 (**123** browser commands / 0) | 5.2× |
| Tokens (in / out / cache-read) | 0.68M / 0.19M / 15.4M | 2.34M / 0.99M / **151.6M** | cache-read 9.8× |
| Estimated model cost | **≈ 0.45 USD** | ≈ 3.2 USD | 7× |
| Campaign coverage | every campaign (incl. zero-spend/paused) | same complete list, all drilled | **equal** |
| Report output | one 24 KB report | 103 KB report + PDF (full per-target / per-term tables) | richer |
| Interruptions | none | 1 operator question (breakeven-ACOS) + 1 model-quota pause (36 min) | |

Cost is estimated at MiniMax-M3.1-Flash's official pay-as-you-go prices at
the time of the run. On a MiniMax subscription plan, the run uses plan quota
instead of being billed per token.

This was a heavy run: the store has 20-plus campaigns and about 450 search
terms, and the task drilled into every campaign and every term over the past
14 days. Cost grows roughly with the number of campaigns and terms; for a
typical store with 10 campaigns or fewer, one API-path run comes to roughly
0.20 USD estimated the same way (less on a token plan, just a few cents).

![One ad-optimization task: where the time goes](images/ads_time_en.png)

The browser path loses time in two places: **28 minutes opening and waiting for pages**, against 13.8 seconds for all 21 API calls; and because it reads the console page by page, it takes 5.5× the turns, so **LLM time grows from 10.6 to 62.1 minutes** too.

## Prerequisites and binding (4 steps)

### Prerequisites

- A vibe-seller **admin** account (authorize / unbind are admin-only).
- An Amazon store (only Amazon is supported so far).
- **That store's Amazon Seller Central login** — the consent has to be completed inside the store's own browser environment (the Ziniao window, or whatever browser the store uses).
- **Nothing to type or configure**: no API key, client id or secret. The first time the Integrations page opens, this machine registers itself with the ads service and keeps the returned key encrypted locally; the whole Amazon consent round trip happens on the service's own domain.

### 1. Open the panel

`Settings → Integrations` → the **Vibe Seller Ads API** card. The table lists every store, one row each, with its authorization status.

### 2. Click Authorize

Click **Authorize** next to the store:

![Click Authorize next to a store](images/ads_panel_en.png)

The authorization section opens under that store, with the link **already copied to the clipboard**:

![The authorization section: open the browser, or copy the link](images/ads_link_en.png)

The link is short-lived — the page shows how many minutes are left. Expired: click Authorize / Re-authorize for a fresh one.

### 3. Complete the Amazon consent in the store's browser

Click **Open the browser to authorize**. The consent page opens **in this store's own browser** (its Ziniao window, or the browser this store uses); sign in as **this store's** Amazon seller and approve.

<details markdown="1"><summary>It doesn't open, or opens with an error?</summary>

- "Could not open the browser": paste the link that was copied for you into the store's browser.
- Ziniao says the page "may contain content that does not comply with laws, regulations and policies": see [Ziniao blocks the consent page](#ziniao-blocked).

</details>

### 4. Come back and click Done authorizing

Once Amazon has the consent, the page **notices by itself** and turns the store to authorized:

![Authorization done](images/ads_done_en.png)

### After binding: how to use it

Create ad tasks on that store as usual — nothing to choose or specify. A store bound to the Ads API has its ad tasks read and write through the API; an unbound store keeps going through the browser.

**A freshly bound store needs about 30 minutes to sync its history.** Until then, history questions (spend, orders, ACOS trends) answer "syncing"; live data — campaigns, targets, bids, Amazon's recommendations — works right away.

The three tasks below can be used as they are; replace "Store A" with your store. The screenshots show sample data.

**① What is running, and what Amazon recommends**

> Show which campaigns Store A is running now, with their keywords and bids, then pick an ad group and see which categories and competitor products Amazon recommends targeting.

![The finished task and its report (sample data)](images/ads_example1_en.png)

**② Analyse only, change nothing: spend with a high ACOS**

> Look at Store A's SA ads for the last 14 days. Find the 10 keywords or targets with the most spend and an ACOS above 35%; list their spend, orders, ACOS and current bid, and suggest new bids. Suggestions only — change nothing.

![The finished task and its report (sample data)](images/ads_task_result_en.png)

**③ Change what you confirm**

> Apply the suggested bids for items 1 and 3 above; leave the rest.

Before changing anything it lists what it will change (which target, from what to what) and stops until you reply; it then changes only the items you named, and every change is recorded with its before and after values. The full flow is in [Example: analyse ad ACOS and apply fixes](example-ads-acos.md).

![Demo: create an ad task and read the report (sped up)](images/ads_task_en.gif)

### When an authorization ends, and renewing it

An authorization is valid for one year and has to be renewed before it ends. From two months before, a bar at the top of the page reminds you:

![The reminder before it ends](images/ads_renew_en.png)

Renewing is the same as authorizing: click **Re-authorize** next to the store in the settings.

## Troubleshooting

<details markdown="1" id="ziniao-blocked"><summary><b>Ziniao says the page "may contain content that does not comply with laws, regulations and policies" (您所访问的网页可能涉及不符合相关法律法规和政策的内容)</b></summary>

The consent page's domain, listwizard.cloud, is still going through its ICP filing, and Ziniao blocks it until the filing is done. Allowlist it yourself on the block page first:

1. At the bottom of the block page, tick **同意免责声明** (accept the disclaimer) and click **申请加白** (apply for allowlisting).

    ![Ziniao's block page: tick 同意免责声明, click 申请加白](images/ads_ziniao_blocked.png)

2. Once allowlisted, go back to Vibe Seller and click **Authorize** → **Open the browser to authorize** again. The link is short-lived; if it has expired, click **Authorize** once more for a new one.

3. If self-service allowlisting is not accepted, the block page offers **申请人工加白** (ask for a manual review); submit it and check progress with **获取审核结果** (get the review result).

If the review does not come through, ask Ziniao's human support to allowlist the domain:

1. In the Ziniao client, click **客服** (Support) at the bottom left, then **在线咨询** (online chat; staffed 9:00–22:00 China time).

    ![Ziniao's support center: 客服 at the bottom left, then 在线咨询](images/ziniao_support.png){ width="640" }

2. For the topic, pick **紫鸟购买/使用教程** (buying / using Ziniao).

    ![Pick the 紫鸟购买/使用教程 topic](images/ziniao_support_type.png){ width="420" }

3. In the chat, send **人工** (human agent), then click **联系人工客服** (contact a human agent).

    ![Send 人工, then click 联系人工客服](images/ziniao_support_human.png){ width="640" }

4. Send the agent this line, as is ("https://listwizard.cloud/ is the ERP service we use, but it can't be reached — please allowlist it"):

    ```text
    https://listwizard.cloud/ 是我们使用的ERP服务，但是无法访问，帮我们加白
    ```

    ![What to send the agent (illustration)](images/ziniao_support_message.png){ width="640" }

5. Once it is allowlisted, go back to Vibe Seller, click **Authorize** again and open the new link in Ziniao. The link is short-lived: if it has timed out, click **Authorize** once more to generate a new one.

</details>

<details markdown="1"><summary><b>How do I choose which store uses the Ads API?</b></summary>

You don't — it's automatic. The path follows the **store's binding state**: a store bound to the Ads API gets its ad data through the API, an unbound store keeps going through the browser. Just create tasks as usual.

</details>

<details markdown="1" id="ads-service-unreachable"><summary><b>The panel opens with a red "Could not reach the ads service …"</b></summary>

This machine cannot reach the ads service (firewall / proxy / the service is briefly down). Reopen the page once connectivity is back — every open re-runs the sync and registration.

</details>

<details markdown="1" id="not-yet-authorized"><summary><b>"Done authorizing" says "Authorization not completed"</b></summary>

The Amazon consent hasn't finished, or you clicked before the success page. Finish the consent in the store's browser, then click again.

If Ziniao showed a "does not comply with laws, regulations and policies" page instead of the success page, see [Ziniao blocks the consent page](#ziniao-blocked).

</details>

<details markdown="1"><summary><b>A task says the store isn't bound, or its authorization died</b></summary>

Click Authorize / Re-authorize in Settings → Integrations.

</details>

<details markdown="1"><summary><b>A task says the store has to be re-authorized</b></summary>

The grant the service held is dead (password changed, or the authorization was revoked on Amazon's side). A **person** re-authorizes in Settings — the agent cannot do it for you.

</details>

<details markdown="1"><summary><b>A task says Amazon is rate-limiting</b></summary>

Wait and try again later rather than burning the quota on retries.

</details>

<details markdown="1"><summary><b>A freshly bound store answers "syncing"</b></summary>

The first history pull takes ~30 minutes; ask again later. Live data is unaffected.

</details>

<details markdown="1"><summary><b>One store advertising on several marketplaces</b></summary>

Numbers are kept per marketplace (e.g. `US` / `AE`). Say which marketplace you mean when you ask — nothing gets guessed, so marketplace A's numbers never get read as marketplace B's.

</details>

<details markdown="1"><summary><b>The link won't open / has expired</b></summary>

Link lifetime is whatever the page shows (not long), and the link must be opened **inside the store's own browser environment** (the Ziniao window, or the store's browser) — not your everyday browser, or you may bind the wrong seller account. Expired links: click Authorize again.

</details>

<details markdown="1"><summary><b>How do I unbind a store?</b></summary>

Click **Revoke** on the store's row; an inline confirm section spells out the consequences:

![Revoke authorization](images/ads_unbind_en.png)

- After revoking, the ads service stops working on this store's ads for this machine and agents **fall back to the browser**. You can authorize again at any time.
- "Also delete this store's ad history" is **off by default** — history is kept so a later re-authorization carries on where it stopped. Check it to delete the history too (it is kept for other machines if another vibe-seller has authorized the same Amazon ads account).
- Once no store remains authorized, the ads API skill is removed from the workspace.

</details>

<details markdown="1"><summary><b>Security</b></summary>

Vibe Seller never stores your Amazon password. The OAuth consent happens on the ads service's own domain; this machine keeps one encrypted installation key, which no HTTP endpoint ever returns.

</details>
