---
name: noon-ads
description: "Noon Ad Manager — campaigns (Auto / Manual / Brand), tuning audits, keyword research, negatives, Vantage analytics. Covers Targets / Customer Queries / Export Data flows. Load for any noon ads work — review, audit, tune, create. References under references/ for the tuning playbook (ads-tuning.md), applying approved changes (applying-changes.md), exports (exports.md), the campaign editor (campaign-editor.md), creation guide (ads-creation.md), and keyword research (ads-keyword-research.md)."
requires: [noon-shared]
gates: [ad_changes, ad_coverage]
---

# Noon — Ad Manager

Load the `noon-shared` skill first (Skill tool): login, project id,
page structure and the shared UI patterns all live there. Ad Manager
labels and classes below were observed live on 2026-12-21 (SA and AE);
read the page when it differs.

## 0. Declare what the task is for

Before any browser action, call `vibe_seller_declare_ad_task` (already
in your tool list as `mcp__vibe-seller__vibe_seller_declare_ad_task`;
ToolSearch only lists deferred tools, so it will not show it). The
declaration decides what the run owes, so read it off what the person
asked for, not off what you expect to find:

| They asked for | `kind` | `scope` |
|---|---|---|
| "审计一下广告" / "review our ads" | `audit` | omit `combos` — whole store |
| "复核 widget-006 在 noon AE 的广告" | `audit` | that platform+country, those campaign ids |
| "把这三个词的出价降下来" | `audit` | those campaigns (they named the rows, you pick the value) |
| "把 widget-006 的出价降到 1.00" / "lower widget-006 to 1.00" | `change` | those campaigns |
| "帮 widget-006 建关键词广告" | `create` | the market you are creating in |
| "执行刚才确认的调整" | `execute` | the campaigns being changed |
| "我们 AE 的 ROAS 大概多少" | `investigate` | the market asked about |

- **Figures or changes?** A question whose answer is a number (spend,
  ROAS, how last month went) is `investigate`, however many markets it
  spans: read the figures, answer with `vibe_seller_set_task_result`,
  done — no drill, no TSVs, and no proposals. A request about what to
  change, or "is this right?", is `audit`.
- **They named the row and the value?** ("把 widget-006 的出价降到
  1.00") That is `change`, not an audit — they already answered the
  question. Declare it scoped to that campaign, read the one page the row
  lives on, write `CHANGES.tsv` with exactly those rows at their value
  (noon: `ad_group` is the SKU), and end your turn showing them:
  "widget-006 1.20 → 1.00; reply to apply". No `CAMPAIGNS.tsv`, no drill,
  and no store rule judges their number. Their reply opens `execute`,
  which freezes that file and holds every change to what they saw — the
  confirmation is not skipped, only the audit around it.
- **The scope trap: omitting `combos` means every marketplace the store
  sells on.** Omit it only for a genuinely store-wide request.
- **A product, not a campaign?** Declare the market first, enumerate,
  find the campaigns carrying that SKU, then declare again with the same
  kind and markets plus `campaigns: [...]`. Inside a turn a declaration
  may only narrow, or move `investigate` → `audit` at the same or a
  narrower scope (it adds the coverage you owe). Anything wider needs a
  new message from the user; if you think the scope is wrong, say so in
  the result.
- **A new user message that changes the work is a new phase** — declare
  again (`create` → "now review them" is `audit`; "apply 2a, 3b" is
  `execute`). A recommendation the person asked for stays in the result:
  declare the phase that covers it rather than drop it to fit a
  declaration.

## What an audit produces

The server checks an ad task from fixed-header TSVs, not from the
report's prose. The files, columns, store rules, shared procedure and
report spec are in [`references/data-contract.md`](references/data-contract.md),
[`../amazon-ads/references/audit-quickref.md`](../amazon-ads/references/audit-quickref.md)
and [`../amazon-ads/references/output-spec.md`](../amazon-ads/references/output-spec.md).
What is different on noon:

- **Countries.** `./AUDIT_TARGETS.json` (written by the server) lists
  every marketplace the store is configured for; you owe the ones you
  declared. A declared country with no campaigns still gets its
  `CAMPAIGNS.tsv` row with a `note`.
- **`CAMPAIGNS.tsv` comes from the scrolled list** (§ 2), with the
  `All N` chip as the count to reach. `state` is the console's status
  word in lower case (`live`, `paused`, `out of budget`). Drill `Live`
  and `Out of budget` campaigns — both are spending.
- **`ad_group` is the SKU.** noon has no ad groups; its export groups by
  `SKU`, so an invented group name matches nothing on the console.
- **`source_target`**: the console's **Customer Queries** table has a
  `Target` column (which target served the query); the export's `Queries`
  sheet has none. Take it from the page's `Target` column when you read
  it; write `—` only when you hold the export alone. Two otherwise
  identical rows differing only by `source_target` become duplicates
  (one is dropped), and the attribution is lost either way.
- **Both layers come from one per-campaign Export** (§ 6), so search-term
  spend reconciles with targeting spend by construction
  (`noon_reconcile_floor` in the data contract); a low ratio means the
  capture is incomplete — usually the 15-row tab was read instead.
- **ROAS is noon's headline metric** (no ACOS column on the console);
  compute `acos = spend / sales × 100` for the TSVs.
- **Our own noon SKU/product code in a query is not a competitor term**
  (including its variant-suffixed form): propose neither harvest (as a
  keyword) nor negation for it; a competitor's code in a query can
  become a product target.

Tuning judgement for noon (drill priority, SOI, head vs modified terms,
category targets) is in [`references/ads-tuning.md`](references/ads-tuning.md).

## 1. Ad Manager layout

**URL**: `https://admanager.noon.partners/en-{cc}/home?mpCode=noon&project=PRJ{project_id}`

An `/en-{cc}/home` URL **without** `tab` redirected to
`/home?…&advertiserCode=…` (the `en-{cc}` segment was dropped; the
page's country flag stayed on the market). A URL carrying `en-{cc}` +
`advertiserCode` + `tab=campaigns` stayed on `en-ae`. The header tabs
link to `/home?…&tab=…` (segment-less), and `tab=campaigns` is what
opens the campaign list instead of the Overview. In the account seen
(2026-12-21) one `advertiserCode` covered SA and AE — do not assume it
is shared across accounts.

The country is the page's **flag** (`[class*=CountrySwitcher_flagImage]`,
src `…/flags/<cc>-icon.svg`); read it before quoting any figure. The
other portals' country mechanisms: `noon-shared` § 2.

The left nav is an icon rail — **Campaigns**, **Billing**, **Vantage**,
**Access Management**, **Settings** — whose labels are `SPAN`s
(`ProductSidebar_*`), so match by text. The old **Budget** entry is gone;
`/en-{cc}/budget` now says "Budget Management Is No Longer Available"
(2026-12-21). `/settings` works; `/billing` and `/vantage` returned 404
as direct paths — use the nav items.

**The toolbar overlay.** Every Ad Manager page embeds the cross-origin
`toolbar.noon.partners` iframe, fixed at the top. On load it can cover
the whole viewport for the first seconds and then collapse to the top
bar by itself (observed 2026-12-21) — a coordinate click landing before
it collapses is swallowed. Before a coordinate click, check
`document.elementFromPoint(x, y)` is your control (an `IFRAME` means it
is covered), or wait until the iframe's height is the top bar's; a JS
click on a page button is not blocked.

`/home` opens the **Overview**: KPI blocks (Today so far / Yesterday /
Last 7 days) with Revenue, ROAS, Ad Spend, Orders, Views and a
Recommendations panel. The header tabs are **Overview | Performance |
Campaigns | Recommendations | Automated Rules (NEW!) | Product Max
(Beta)**, each an `<a href="/home?…&tab=dashboard|performance|campaigns|`
`recommendations|automated-rules">`; the campaign list is
`tab=campaigns`. The left-nav "Campaigns" item is not the tab.

Overview KPI labels (live):

| Metric | Meaning |
|---|---|
| ROAS | Revenue / Ad Spend |
| Revenue | Ad-attributed revenue |
| Ad Spend | Ad spend (Targets table calls it `Spends`) |
| eCPC / CTR / CvR | Cost per click / Clicks ÷ Views / conversion rate (detail) |
| Orders, Clicks, Views, ATC | Ad-attributed orders, clicks, impressions, add-to-cart |

## 2. Campaign list

Filters above the list on the **Campaigns** tab (live 2026-12-21):

- **Search campaigns** (input `placeholder="Search campaigns"`),
  **Date range** (default `Last 30 days`)
- **Ad Type**: `All types` / `Product` / `Brand` / `Display`
- **Targeting**: `All targeting` / `Auto` / `Manual`
- **Status chips**: `Live N` · `Paused N` · `All N`, plus `More status
  filter`, then **Bulk Update (NEW!)** and **Export campaigns**. The
  numbers are the true totals for the current filter.
- **Export campaigns** (top-right) — the list-level workbook
  ([`references/exports.md`](references/exports.md)).

Columns scroll horizontally: Campaign, Status, Budget, Revenue, ROAS,
Ad Spend, eCPC, Orders, Views, Clicks, ATC, CTR, CVR, Actions /
Recommendations.

### Enumerate every campaign

The list is a lazy-loaded table inside its own scroll container
(`CampaignListRevamp_tableWrapper__*`; about 15–20 rows render on first
paint and `window.scroll` does nothing). A read without scrolling the
container can miss more than half of the campaigns, and nothing on the
page tells you so — only the chip count does. Enumerate live each time;
a leftover `Campaign_*.csv` or `Export campaigns` file in the downloads
folder holds whatever rows were loaded when it was written.

Per country:

1. **Read the chip totals.** Rely on the number and on the
   `/campaign/details/` links, both language-neutral, rather than on the
   chip label:
   ```bash
   browser-use <<'PY'
   print(js("return JSON.stringify([...document.querySelectorAll('*')].filter(e=>e.children.length<=2 && /^(Live|Paused|All)\\s*\\d+$/i.test(e.textContent.replace(/\\s+/g,' ').trim())).map(e=>e.textContent.replace(/\\s+/g,' ').trim()))"))
   # → e.g. ["Live12","Paused3","All15"]  (label and count are separate spans)
   PY
   ```
2. **Scroll the list's container to the bottom** until the link count
   stops growing. The snippet scrolls every inner `overflow-y:auto`
   scroller taller than its viewport:
   ```bash
   browser-use <<'PY'
   for _ in range(12):
       js("[...document.querySelectorAll('*')].filter(e=>{var s=getComputedStyle(e);return (s.overflowY==='auto'||s.overflowY==='scroll') && e.scrollHeight>e.clientHeight+50;}).forEach(e=>e.scrollTop=e.scrollHeight)")
       wait(1)
   print("links:", js('return document.querySelectorAll("a[href*=\\"/campaign/details/\\"]").length'))
   PY
   ```
3. **Extract ids** (§ 3) and de-duplicate. The list is complete when the
   distinct count equals the chip for the status filter you used (`All N`
   for `CAMPAIGNS.tsv`). If it is short, rows are still unloaded: keep
   scrolling. The chip is the true total, so it stays the number to reach.
4. Re-run the loop after every country switch — and re-read the flag.

### An "empty" Ad Manager that contradicts the store profile

The Ad Manager sometimes renders a transient *"No data available /
Showing 0 items per page"* for a country that has live campaigns.
`stores/<slug>/metadata.json` (`platform_countries.noon`) and
`stores/<slug>/notes.md` are the durable record. When a listed country
shows zero campaigns:

1. Open a fresh navigation to the same URL (`new_tab(url)` +
   `wait_for_load()`, not a refresh).
2. Clear the Status and Ad Type filters.
3. Open `…/home?…&tab=campaigns` directly and scroll the container.
4. Only if all three still show zero with a fresh "Last Updated" stamp,
   record the country as empty — with the contradiction in the
   `CAMPAIGNS.tsv` `note` and in the result so the user can resolve it.

Dropping a country that has live campaigns is a far worse outcome than
the minute this check costs.

## 3. Campaign detail page

**URL**: `admanager.noon.partners/en-{cc}/campaign/details/{campaign_id}?mpCode=noon&project=PRJ{project_id}`

Campaign ids look like `C_` plus 10 alphanumerics (`C_DEMO0001`). They
live in `<a href>` attributes, not visible text; the list's links also
carry `adType`, `start`, `end`, `returnTo` and `advertiserCode`. The
detail page adds `&campaignCode={id}`.

```bash
browser-use <<'PY'
print(js("""
  var links = document.querySelectorAll('a[href*="/campaign/details/"]');
  var data = [];
  links.forEach(function(l) {
    var m = l.href.match(/\\/campaign\\/details\\/([^?]+)/);
    if (m) data.push({name: l.textContent.trim(), id: m[1]});
  });
  return JSON.stringify(data);
"""))
PY
```

This returns only the rows currently rendered — run it after the § 2
scroll.

**Navigate by id, not name.** Names in a report often differ from the
live name; the `C_` id does not. Names can also mislead about the
product: check the **Products** tab for what a campaign really
advertises.

Page header: campaign name, ad-type tag (`Product Ad` / `Brand Ad`),
status badge, *Last updated*. Below it a **Campaign Settings** strip with
**Pause** (or Resume) and **Duplicate**, then the setting cards:

`DURATION` · `PRODUCTS` · `TARGETING & BIDDING` · `TOP OF SEARCH BID`
(Top of Search N% / Product Detail Page N%) · `NEGATIVE TARGETING` ·
`DAILY BUDGET` · `AUTOMATED RULES (NEW!)`

Each card's title button opens that setting's modal. The full editor is
at `…/campaign/v2?…&campaignCode={id}&mode=edit`
([`references/campaign-editor.md`](references/campaign-editor.md)). The
**Campaign Performance** card has its own date range and, in the
2026-12-21 build, the page's only **Export** button. It shows Revenue,
ROAS, Ad Spend, eCPC, Orders,
Views, Clicks, ATC, CTR, CVR.

Sub-tabs (live 2026-12-21): **Products** (per-SKU metrics) ·
**Placements** · **Targets** (keywords, match types, bids) ·
**Customer Queries** (search terms) · **Recommendations (NEW!)** ·
**Day on Day Trends**. They are `[role=tab]` elements.

The sub-tabs have no stable selector. Scroll the tab bar into view
(it sits below the fold; brand-video pages have a taller player above
it) and click by label:

```bash
browser-use <<'PY'
js("var t=Array.from(document.querySelectorAll('[role=tab],a,button')).find(e=>/^Products$/i.test(e.textContent.trim())); if(t){t.scrollIntoView({block:'center'}); t.click();}")
PY
```

Things to check on this page:

- **Brand Ads have their own norms.** Brand-video CTR is measured
  differently; compare Brand Ads only with other Brand Ads or with their
  own history.
- **A Brand Ad "Creative" row** collects clicks with no attributable
  orders. If it carries more than ~20% of the campaign's spend, flag it
  and show ROAS with and without it.
- **"No SKUs found" on a Live, spending campaign** means the linked SKUs
  were deleted or delisted: the campaign spends without attributable
  revenue. Also check for variants showing "View Issues" instead of
  "Buy Box Won" — one broken variant can sink a campaign's ROAS.
- **`Last updated: just now` in the header is the page's render time**, not
  the campaign's modification time — judge whether anything changed by
  the values (targets, negatives, budget).

## 4. Targets tab

Verify activation by URL — it contains `tab=target` (plus
`&target_filter=all`; `target_filter=negative` shows negatives).
`aria-selected` lags after the click.

The targeting table is small (auto: 2–4 group rows such as `auto
keyword` / `auto category`; manual: 10–30 targets) and renders all rows
on first paint, so a DOM read is complete:

```bash
browser-use <<'PY'
print(js('return JSON.stringify(Array.from(document.querySelectorAll("table tr")).map(r => Array.from(r.cells).map(c => c.innerText.trim())))'))
PY
```

If the count looks short, scroll the table and read again. Its rows sum
to the campaign's Ad Spend — that is how you know you have them all.
Keep paused targets that spent in the window: their spend is still in
the campaign total.

Columns, read positionally (live 2026-12-21):

```
Targets | Bid | (blank) | Revenue | ROAS | Spends | eCPC |
Orders | Views | Clicks | ATC | CTR | CVR | SOI | (blank) | Actions
```

The **Target** cell carries the match type inline — on auto campaigns
`auto keyword | Keyword Auto Match` / `auto category | Category Auto
Match`; on manual `<keyword> Keyword Exact Match`, `… Phrase Match`,
`<path> Category Match` — and truncates long keywords. Split off the
match type; for full keyword text read the editor's selected-target
list ([`references/campaign-editor.md`](references/campaign-editor.md)).

### SOI — how much of the available reach you win

`SOI` (Share of Impressions) is the fraction of available impressions
for that target your ad won. It renders as a percent, so convert first:

```
available pool ≈ views ÷ (SOI_percent / 100)
# views 400, SOI 2.0%  →  400 / 0.02 = 20,000
```

`searches/month` sizes the market; SOI says how much of it you win, net
of bid, relevance and competition. Sum views and pools across a campaign
for a capture rate, and read it next to daily-budget utilisation (spend
÷ budget × days): capture low + budget unspent → bid or relevance
problem; capture high + budget unspent → the keywords are small. To tell
bid from relevance, see
[`references/ads-tuning.md`](references/ads-tuning.md) § Head terms vs
modified terms.

## 5. Changing a bid

The bid is not editable in the row. The row's **Edit Bid** button opens:

- on a manual campaign's keyword/category row, **`BidUpdateModal`** — one
  number input whose placeholder is the current bid, and an **Update**
  button that stays disabled until the value changes;
- on an auto campaign's `auto keyword` / `auto category` row, the
  campaign's **Targeting & BIDDING** modal — the **Bid Amount** box
  (`placeholder="Enter Bid Amount"`), strategy radios, Cancel / Update.

Typing over the old value can concatenate (`1.30` → `11.3`), so clear
with the native setter, read back, set, read back, then Update and
re-read the row. The full protocol, pauses and negatives are in
[`references/applying-changes.md`](references/applying-changes.md).
There is no "apply suggested bid" shortcut; noon's suggested range is
visible in the editor and is a hint, not a target.

## 6. Customer Queries tab — use its Export

The tab renders a fixed top-15 with no paginator or load-more, so a DOM
read cannot be complete however long you scroll. Its columns are
**`Query Term | Target | (blank) | Target Bid | Revenue | ROAS | Spends
| eCPC | Orders | Views | Clicks | ATC | CTR | CVR | (blank) |
Actions`** — the `Target` column (`Auto Keyword`, `Auto Category`,
`… Phrase Keyword`) is on the page only. On two measured campaigns the
15-row tab showed 0.27 and 0.79 of the targeting spend; the Export
matched it exactly.

**Where the Export button is:** in the 2026-12-21 build the only
`Export` on the detail page is **in the Campaign Performance card's
header** (`[class*=CampaignDetailsV3_metricsHeader]` inside the metrics
panel), not inside the Customer Queries tab. It generates the whole
bulk workbook for the campaign.

1. Open the campaign (either tab is fine), locate that `Export` button.
2. List the downloads folder, then click the button (JS `.click()`).
3. Wait for `campaigns-export-<ts>-<id>.xlsx` to appear in
   `$VIBE_STORE_DOWNLOADS/`; diff the listing rather than guessing.
   The file takes 1–4 minutes; give it time before concluding anything.
   Repeated clicks may produce no file at all — then fall back to the
   15 rows and check that their clicks/spend sum to the campaign totals.
4. Rename it per campaign right away — the list-level export shares the
   filename pattern, and the next export overwrites it.
5. Read it with openpyxl. Row 1 of each data sheet is a colour banner,
   row 2 the header. It is scoped to this campaign and holds both layers:
   - `Queries` — `Campaign ID`, `Campaign Name`, `SKU`, `Query`, `Views`,
     `Clicks`, `Orders`, `ATC`, `Spends`, `Revenue`, `CTR`, `ROAS`
     (no target column — take `Target` from the page table);
   - `Targets` — Target Value, Target Type, Bid, Spends, …;
   - also `Campaigns`, `SKUs`, `Negative Keywords`, `Placement`,
     `Read me` (row 2 states the date range).

On screen the tab is scoped to the product highlighted in the Products
tab; the Export covers the campaign, and its `SKU` column lets you check
every advertised SKU is present. For Auto campaigns this is where most
actionable items live (brand negates, wrong-category waste, harvest
candidates) — give it the time you'd give a Manual campaign's Targets.

A DOM read of the tab is still fine for a quick look at the top queries.
The first read after the click may return only a header row; read again
~2 s later. The page also offers **Add To Negative Targeting** per row
(new, 2026-12-21) — that and the editor are the ways to negate.

## 7. Exports

`Export campaigns` on the list (async, 1–5 min; the button stays
`disabled` while it builds) gives per-SKU spend; the Campaign
Performance **Export** is the drill (1–4 min, may not produce a file);
**Export Data** on Products / Targets is often a silent no-op — read the
DOM after ~10 s instead. Calendar driving, workbook layout, per-SKU
spend and reconciling against the statement:
[`references/exports.md`](references/exports.md).

## 8. Creating and editing campaigns

- Create form (`/campaign/start`), keyword picker, category search,
  negatives boxes, Launch, post-launch check, and editing an existing
  campaign's keywords/negatives:
  [`references/campaign-editor.md`](references/campaign-editor.md).
- What to choose (targeting, strategy, bids, match types, TOS boost,
  budget, naming): [`references/ads-creation.md`](references/ads-creation.md).
- Building the keyword list:
  [`references/ads-keyword-research.md`](references/ads-keyword-research.md).

## 9. Vantage analytics

**URL**: `https://vantage.noon.partners/en/?project=PRJ{project_id}`

Deeper cross-campaign analytics. The landing page has its own **Select
Your Country of Operation** (options seen 2026-12-21: UAE, KSA, EGY) and
**Select Your Account** (the project id) pickers, then sections such as
Sales Performance, Sales Funnel, Product Performance, Commercial,
Customers, Partner Rank, Search (Beta), Review Sentiment, Market Basket
and Download History; the URL gains `&x-locale=en-{cc}`. Its country
picker is Vantage's own, not the sidebar store switcher.

## Reference catalog

| Reference | Load when |
|---|---|
| [`references/data-contract.md`](references/data-contract.md) | Any audit or execution: the TSVs the server reads and the store rules. |
| [`../amazon-ads/references/audit-quickref.md`](../amazon-ads/references/audit-quickref.md) | Running an audit — the shared procedure. |
| [`../amazon-ads/references/output-spec.md`](../amazon-ads/references/output-spec.md) | Writing the report, filling the TSV columns and the shared judgment rules (negatives scope, pre-harvest check, attribution lag, out-of-stock). |
| [`../amazon-ads/references/tuning-recommendation-format.md`](../amazon-ads/references/tuning-recommendation-format.md) | Deciding a row: PROTECT, bid floor and step cap, missing margin, search-term actions. |
| [`../amazon-ads/references/execution.md`](../amazon-ads/references/execution.md) | Applying approved changes — the contract. |
| [`references/ads-tuning.md`](references/ads-tuning.md) | noon-specific audit judgement: what to read, drill priority, SOI, head terms, category targets, report shape. |
| [`references/applying-changes.md`](references/applying-changes.md) | noon click paths for bid edits, pauses and negatives during execution. |
| [`references/exports.md`](references/exports.md) | Any noon export, per-SKU spend, statement reconciliation. |
| [`references/campaign-editor.md`](references/campaign-editor.md) | Create form and edit-mode mechanics. |
| [`references/ads-creation.md`](references/ads-creation.md) | Choosing settings for a new campaign. |
| [`references/ads-keyword-research.md`](references/ads-keyword-research.md) | Building and sizing a keyword list. |

## Safety rails

- **An ad change is applied only after the user approves it.** Audit
  proposals go to `CHANGES.tsv`; state-changing clicks happen in an
  `execute` phase, which only a user reply opens, for the rows the user
  picked, and the server checks every logged change against the frozen
  approval. A read-only pass through the editor ends without Save —
  Save is what changes the campaign.
- **Each country is its own baseline.** Buyers differ between
  countries; one country's figures are not a baseline for another's.
- **Per-run captures → a subfolder of the task dir (your CWD)**, never
  `knowledge/` (later tasks read it as standing knowledge). The run's
  drill tables live in the task dir; `vibe_seller_sync_ad_tables` writes
  the store's three ad tables (data contract).

## Tips

- **Thresholds** (`acos_no_lower`, bid floor, scale ROAS, cooldown,
  margin) are defaults in the data contract; `key: value` lines in
  `stores/<slug>/notes.md` override them for every run. A margin or
  goal the user states applies to this task; a notes line only when
  it is their standard for every run (data contract § Store rules).
- **Negative keyword limits**: 100 Exact + 100 Phrase per campaign — read
  the `N/100 … Selected` counter (live editor) rather than trusting a number here.
- **Top-of-search boost**: 0–900%.
- **Session timeout during long audits**: open a fresh
  `new_tab("<admanager url>")` + `wait_for_load()`; the login survives.
