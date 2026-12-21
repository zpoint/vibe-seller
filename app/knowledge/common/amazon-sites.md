# Amazon Seller Central URLs

## Seller Central Base URLs by Country

### North America

| Country | Code | Seller Central URL |
|---------|------|--------------------|
| United States | US | `https://sellercentral.amazon.com` |
| Canada | CA | `https://sellercentral.amazon.ca` |
| Mexico | MX | `https://sellercentral.amazon.com.mx` |
| Brazil | BR | `https://sellercentral.amazon.com.br` |

### Europe (Unified)

UK, DE, FR, IT, ES share a unified URL:

| Country | Code | Seller Central URL |
|---------|------|--------------------|
| United Kingdom | UK | `https://sellercentral-europe.amazon.com` |
| Germany | DE | `https://sellercentral-europe.amazon.com` |
| France | FR | `https://sellercentral-europe.amazon.com` |
| Italy | IT | `https://sellercentral-europe.amazon.com` |
| Spain | ES | `https://sellercentral-europe.amazon.com` |

### Europe (Country-specific domains)

| Country | Code | Seller Central URL |
|---------|------|--------------------|
| Netherlands | NL | `https://sellercentral.amazon.nl` |
| Belgium | BE | `https://sellercentral.amazon.com.be` |
| Sweden | SE | `https://sellercentral.amazon.se` |
| Poland | PL | `https://sellercentral.amazon.pl` |
| Ireland | IE | `https://sellercentral.amazon.ie` |
| Turkey | TR | `https://sellercentral.amazon.com.tr` |

### Middle East & Africa

| Country | Code | Seller Central URL |
|---------|------|--------------------|
| UAE | AE | `https://sellercentral.amazon.ae` |
| Saudi Arabia | SA | `https://sellercentral.amazon.sa` |
| Egypt | EG | `https://sellercentral.amazon.eg` |
| South Africa | ZA | `https://sellercentral.amazon.co.za` |

### Asia-Pacific

| Country | Code | Seller Central URL |
|---------|------|--------------------|
| India | IN | `https://sellercentral.amazon.in` |
| Japan | JP | `https://sellercentral.amazon.co.jp` |
| Australia | AU | `https://sellercentral.amazon.com.au` |
| Singapore | SG | `https://sellercentral.amazon.sg` |

## Common URL Paths

Append these to any base URL above. Two UI generations exist — New
Seller Central (**NGS**: `ngstrim-*` chrome, drawer from
`button.ngstrim-nav-menu-trigger`) and **classic**
(`navigation-hamburger-menu`). Most page bodies render under either
generation's chrome; some paths redirect on NGS (below). Read
`page_info()['url']` after `new_tab` and work on the page you actually
landed on.

| Function | Path |
|----------|------|
| Home/Dashboard | `/home` (NGS redirects to `/amazonsell/business?ref=homepage_direct_serve_ngs`) |
| Manage Products (NGS inventory) | `/amazonsell/manage-products` (classic `/myinventory/inventory` redirects here on NGS) |
| Inventory — FBA view | `/amazonsell/fba-inventory` (on NGS redirects to `/manage/fba-inventory`) |
| Manage Orders (lands on FBA or seller-fulfilled — see below) | `/orders-v3` (NGS nav links `/amazonsell/orders/all`, which redirects to `/orders-v3?page=1`) |
| Manage Orders — FBA | `/orders-v3/fba/all` |
| Manage Orders — seller-fulfilled | `/orders-v3/mfn/unshipped/easyship` |
| Order Details | `/orders-v3/order/{orderId}` |
| Pricing Dashboard | `/pricing/dashboard` (NGS nav links `/pricing/health`) |
| Add Products (search) | `/product-search` |
| Add Products via Upload | `/listing/upload` (redirects to `/product-search/bulk`) |
| Custom Analytics (sales & traffic dashboards) | `/custom-analytics` |
| Business Reports | `/business-reports` (NGS nav also links `/gp/site-metrics/report.html#/dashboard`) |
| Fulfilment / FBA reports | `/reportcentral/WelcomePage` |
| Custom (listing) reports | `/listing/reports` |
| Inventory Reports | `/inventory-reports` |
| Tax Document Library | `/tax/seller-fee-invoices` |
| Manage promotions (coupons & deals) | `/manage/promotions` |
| Account Health | `/performance/dashboard` |
| Feedback Manager | `/performance/feedback` (NGS nav: `/feedback-manager/index.html`) |
| Payments | `/payments/dashboard/index.html` |
| Payments reports | `/payments/reports-repository` (NGS Financial reports: `/manage/finance/reports`) |
| Settings | `/settings/account-info` |
| A+ Content | `/aplus-manager` |
| Brand Registry | `/brandregistry` |
| Brand Analytics | `/brand-analytics` |
| Help | `/help/hub/support` (redirects to `/help/center?redirectSource=HelpHub`; NGS nav `/help/center?ref=ngs`) |
| Support cases | `/cu/case-lobby?ref=ngs` |
| Send to Amazon (FBA inbound) | `/fba/sendtoamazon` |
| FBA shipments queue | `/fba/inbound-shipments` |

Most of these paths render under BOTH UI generations (New Seller
Central and classic) — the New Seller Central trim (`ngstrim-*` chrome)
wraps the same page bodies. Verified live 2026-10-31 on
`sellercentral.amazon.sa`; some paths redirect on the newer UI (below).
`/business-analytics` (seen in older docs) is not the current path —
use `/business-reports`. On a US account (2026-12-21) `/business-reports`
carried no retirement banner; the "Business Reports is retiring" banner
was seen on SA/AE 2026-11-18, and Custom Analytics is its replacement
either way. NGS links the payments report repository as
`/manage/finance/reports` (lands on `?view=reconcile-earnings`, a
different page); `/payments/reports-repository` still opens the
reports repository.

**Some paths redirect on the newer UI** (seen on two marketplaces,
`sellercentral.amazon.ae` and `sellercentral.amazon.com`, 2026-12-21):
`/myinventory/inventory` and its `?inventoryTab=` variants landed on
`/amazonsell/manage-products?ref=myi` (the new Manage Products page),
`/amazonsell/fba-inventory` on `/manage/fba-inventory` (title `NGSHub`),
`/listing/upload` on `/product-search/bulk`, and the nav item Manage
seller fulfilled inventory opened `/seller-fulfilled-product/analytics`,
whose product tab rendered only "Error". Query-string filter values on
those lists were not honoured: `fulfilledBy=merchant` returned an empty
list, `fulfillment=merchant` and `fulfilledBy=seller` the unfiltered
count, and a `fulfilledBy=FulfilledByMerchant` load reset to
`fulfilledBy=all`; the Fulfilled by choice lives in the page's own
control (a `kat-option`, closed until opened).

**Manage Products row controls** (seen on two marketplaces,
2026-12-21): on `/amazonsell/manage-products` a row's Actions button
(`button[aria-label="Actions dropdown"]` in an English session; the
`aria-label` is localized, e.g. "操作下拉菜单" in a Chinese one) sits at
the far right of the row and can be past the right edge of the window on
a 1920-CSS-px screen (its box ran to x≈1989). If a click there does nothing, widen the
viewport (e.g. `Emulation.setDeviceMetricsOverride`) and click again
with the tab in front. Its menu items are plain SPANs in the page DOM
(one is Edit; an FBA listing offers Switch to FBM). Open the menu, read
the item and click it with the tab in front in the same call, then
confirm the page text changed.

**Manage Products data**: the page loads its rows from
`/myinventory/gql`; each listing's `availabilities` carry
`fulfillmentChannelName` and `quantity` per channel (a merchant
`DEFAULT` entry beside `AMAZON_EU`), plus its shipping template
(`legacy-template-id` for the default one). The page's own network
response thus shows a listing's per-channel availability without API
access — capture it with CDP `Network.enable` + `drain_events()`
around the page load. The listing edit workflow opens at
`/interactive/listing/workflow/edit/offer?sku=<SKU>` and shows the
source offer (price, shipping template) and the other marketplace's
Fulfillment by Amazon card. Rows still carry `div[data-sku]`
containers under both generations, so `bh_listing_status.py` reads the
same structure after the redirect (verified 2026-12-21 on US NGS).

## NGS navigation (live 2026-12-21, sellercentral.amazon.com)

The NGS drawer anchors (plain `<a href>`; `?ref_=ngs_nav` suffix
omitted here) and their `data-testid`s:

| Drawer item | Path |
|---|---|
| My business / workspace | `/amazonsell/business`, `/amazonsell/listings` |
| Manage products / pricing | `/amazonsell/manage-products`, `/pricing/health` |
| Add products / reviews / product research | `/product-search`, `/feedback-manager/index.html`, `/new-product-guidance` |
| Business reports | `/gp/site-metrics/report.html#/dashboard` |
| Fulfilment workspace / management | `/amazonsell/inventory`, `/amazonsell/fba-inventory`, `/manage/shipments`, `/fba/sendtoamazon` |
| Seller-fulfilled inventory | `/seller-fulfilled-product/analytics` |
| Orders workspace / manage orders / returns | `/amazonsell/orders`, `/amazonsell/orders/all`, `/manage/returns/mfn` |
| Promotions / Brand Analytics / ads / Vine | `/manage/promotions`, `/brand-analytics`, `/cm?source=ngs`, `/vine` |
| Finance workspace / transactions / taxes / profit / reports | `/amazonsell/payments`, `/manage/finance/transactions`, `/managetaxes/global-transaction-reports`, `/manage/profit-analytics`, `/manage/finance/reports` |
| Account health / help / cases / sitemap | `/performance/dashboard`, `/help/center`, `/cu/case-lobby?ref=ngs`, `/sitemap` |
| Classic switch | `/home?ngs_do_not_redirect_flag=1` |

The favorites/bookmarks row uses `?ref_=ngs_bookmarks` on the same
paths. Menu items carry `data-testid="ngstrim-nav-l2-<slug>"` (e.g.
`ngstrim-nav-l2-ngs-manage-products`, `ngstrim-nav-l2-send-to-amazon`,
`ngstrim-nav-l2-inventory-report`). The exact list differs by
marketplace and user — read the anchor's href rather than expecting a
fixed menu.

## Classic navigation

The classic `navigation-hamburger-menu` web component's links live in
its shadow root (about 90 anchors: `/myinventory/inventory`,
`/seller-fulfilled-product/analytics`, `/orders-v3`, `/business-reports`,
`/custom-analytics`, `/reportcentral`, `/listing/reports`,
`/payments/reports-repository`, `/pricing/health`, `/imaging/manage`, …).
Its shadow root renders nothing while the tab is in the background or
before it is opened — bring the tab to front, open the menu, and read
the shadow root (`amazon-shared` §4d).

## How to Determine the Correct URL

Given a store with `countries: [SA]`, the seller center base URL is
`https://sellercentral.amazon.sa`. Don't guess — look the country up in
the table above.

Common mistakes:
- **WRONG**: `sellercentral.amazon.com.sa` (not a valid Amazon domain)
- **RIGHT**: `sellercentral.amazon.sa`
- **WRONG**: `sellercentral.amazon.co.uk` (old pattern)
- **RIGHT**: `sellercentral-europe.amazon.com` (unified EU account)

## UI generation: telling them apart and switching

- **NGS**: `/home` lands on `/amazonsell/business?ref=...`; the page
  has `nav.ngstrim-top-navigation` and the `button.ngstrim-nav-menu-trigger`
  drawer toggle, and the body begins with the localized drawer text.
  The drawer's classic switch is the anchor `/home?ngs_do_not_redirect_flag=1`
  (label 「传统卖家平台」 / classic).
- **Classic**: `navigation-hamburger-menu` is present, no `ngstrim-*`
  nav; the header links 「新版卖家平台」 / "New Seller Central" to
  `/amazonsell?ref=sc_trim_header&path=...`.
- **Forcing classic for a page**: append `?ngs_do_not_redirect_flag=1`
  to that page's URL (verified 2026-12-21 on `/business-reports`,
  `/custom-analytics` and `/reportcentral/WelcomePage`; the flag is
  kept in the URL). Deep pages without it render under the NGS trim.
- Verified live 2026-12-21 on a US account: `/home` defaults to NGS;
  classic via `/home?ngs_do_not_redirect_flag=1`. The same default was
  seen on SA/AE accounts the same day.

## Country Switching (In-Session)

Accounts with several linked marketplaces (e.g. SA + AE, or US + CA/MX/BR)
switch country in-session, without a new login: use the full-page switcher
`/account-switcher/default/merchantMarketplace`. The recipe and its
helper script are in the `amazon-shared` skill (marketplace switcher
section). After switching, pages load the new country's data; do not
open the other marketplace's domain and sign in again.

On the switcher page the account row and its country rows are
`button.full-page-account-switcher-account-details` (labels carry
「当前」/"current"; rows for markets not yet registered carry a
"pending registration" marker such as （待注册） and cannot be
selected — do not pick one). The confirm control is
`kat-button[data-test="confirm-selection"]` (label 「选择账户」 /
"Select account" on a zh account), clicked on the inner `<button>` in
its shadow root. `ue_mid` is the marketplace's id, not the seller's —
two stores on one site share it.

## Reading orders

- **FBA and seller-fulfilled orders are two separate lists**, and plain
  `/orders-v3` may open on either — an FBA-only store has shown
  "0 orders" there. Open the list you mean by its path and confirm it by
  each row's fulfilment channel; a day's full count is the two lists
  added up.
- **On a unified account the list is account-wide**: rows from every
  marketplace, each with its own sales-channel value (`Amazon.ae`,
  `Amazon.sa`, `Non-Amazon`). The channel filter checkboxes and a
  `channel=` URL parameter have been seen to change nothing, so count
  per marketplace from the rows.
- **For a calendar day, put the window in the URL as epoch milliseconds**
  computed in the marketplace's timezone:
  `/orders-v3/fba/all?date-range=<startMs>-<endMs>`. The "last day"
  preset is a rolling 24 hours that spans two dates, the custom-range
  widget reads typed dates in the browser's timezone (and silently
  returns nothing for a pair it can't parse), and `startDate=` /
  `endDate=` parameters are ignored. The "N orders" header counts
  whatever window is applied, so check the rows' dates.
- **To check whether one order exists, open its detail page**,
  `/orders-v3/order/{orderId}`, on that marketplace's domain. It covers
  FBA and seller-fulfilled orders alike; "we can't find this order"
  (error `MYO0002`) means the account has no such order on that
  marketplace (verified on NGS 2026-12-21). The list's search box and a
  `searchTerm=` URL parameter have both failed to search, so don't rely
  on them.
