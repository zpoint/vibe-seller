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

Append these to any base URL above:

| Function | Path |
|----------|------|
| Home/Dashboard | `/home` |
| Manage Orders (lands on FBA or seller-fulfilled — see below) | `/orders-v3` |
| Manage Orders — FBA | `/orders-v3/fba/all` |
| Manage Orders — seller-fulfilled | `/orders-v3/mfn/unshipped/easyship` |
| Order Details | `/orders-v3/order/{orderId}` |
| Inventory (Manage All Inventory) | `/myinventory/inventory` (on the newer UI may redirect to `/amazonsell/manage-products` — see below) |
| Inventory — FBA view | `/amazonsell/fba-inventory` |
| Pricing Dashboard | `/pricing/dashboard` |
| Custom Analytics (sales & traffic dashboards) | `/custom-analytics` |
| Business Reports (retiring end of 2026) | `/business-reports` |
| Fulfilment / FBA reports | `/reportcentral/WelcomePage` |
| Custom (listing) reports | `/listing/reports` |
| Tax Document Library | `/tax/seller-fee-invoices` |
| Manage promotions (coupons & deals) | `/manage/promotions` |
| Account Health | `/performance/dashboard` |
| Feedback Manager | `/performance/feedback` |
| Payments | `/payments/dashboard/index.html` |
| Payments reports | `/payments/reports-repository` |
| Settings | `/settings/account-info` |
| A+ Content | `/aplus-manager` |
| Brand Registry | `/brandregistry` |
| Help/Case Log | `/help/hub/support` |
| Send to Amazon (FBA inbound) | `/fba/sendtoamazon` |
| FBA shipments queue | `/fba/inbound-shipments` |

Most of these paths render under BOTH UI generations (New Seller
Central and classic) — the New Seller Central trim (`ngstrim-*` chrome)
wraps the same page bodies. Verified live 2026-10-31 on
`sellercentral.amazon.sa`; some paths redirect on the newer UI (below).
`/business-analytics` (seen in older docs) is not the current path —
use `/business-reports`. Business Reports itself carries Amazon's
"retiring by the end of the year" banner (seen 2026-11-18); its
replacement is `/custom-analytics`. On a US account the menu links the
payments report repository as `/manage/finance/reports`;
`/payments/reports-repository` still opens it there too.

**Some paths redirect on the newer UI** (seen on one marketplace,
`sellercentral.amazon.ae`, 2026-12-21): `/myinventory/inventory` and
its `?inventoryTab=` variants landed on
`/amazonsell/manage-products?ref=myi` (the new Manage Products page),
`/amazonsell/fba-inventory` on `/manage/fba-inventory`, and the nav
item Manage seller fulfilled inventory opened
`/seller-fulfilled-product/analytics`, whose product tab rendered only
"Error". Read `page_info()['url']` after `new_tab` and work on the page
you actually landed on. Query-string filter values on those lists were
not honoured: `fulfilledBy=merchant` returned an empty list,
`fulfillment=merchant` and `fulfilledBy=seller` the unfiltered count,
and a `fulfilledBy=FulfilledByMerchant` load reset to `fulfilledBy=all`;
the Fulfilled by choice lives in the page's own control (a `kat-option`,
closed until opened).

**Manage Products row controls** (seen on one marketplace, 2026-12-21):
on `/amazonsell/manage-products` a row's `Fix` button and a
`button[aria-label="Actions dropdown"]` sit at the far right. On a
1920-px-wide window the Actions button was past the right edge
(x≈1972) and a click there did nothing; after widening the page
viewport (`Emulation.setDeviceMetricsOverride` to 2400×1300) the
button sat at x≈2000 and clicking it opened the Actions menu. The menu
is a list of plain SPAN items in the page DOM: Edit, Edit images, Copy,
Add condition, Switch to FBM, Send inventory, Create removal, Create
MCF order, Print labels, Close, Delete, Detach from family, Create ad,
Edit shipping (an FBA listing offers Switch to FBM). A click on the
Edit item's rectangle in the next browser call — one that did not
bring the tab to the front again — changed nothing: no navigation, no
new tab, the page text unchanged. Open the menu, read the item and
click it with the tab in front in the same call, then confirm the text
changed.

**What the Manage Products page loads** (seen on one marketplace,
2026-12-21): its rows come from the page's own `/myinventory/gql`
response. Each listing carries `availabilities` — one entry per
fulfillment channel with `fulfillmentChannelName` and `quantity` (e.g.
a merchant `DEFAULT` entry beside `AMAZON_EU`), plus its shipping
template (`legacy-template-id` for the default one) — so the
page's own network response shows a listing's per-channel availability
without any API access. Capture it with CDP `Network.enable` +
`drain_events()` around the page load. `searchTerm=` narrows it to the
rows shown; a `FULFILLMENT` filter value that is not the page's own
returns the unfiltered count. The listing edit workflow opens at
`/interactive/listing/workflow/edit/offer?sku=<SKU>` and shows the
source offer (price, shipping template) and the other marketplace's
Fulfillment by Amazon card; clicking the source offer's `kat-button`
Edit did not open its fields in the tested session.

## How to Determine the Correct URL

Given a store with `countries: [SA]`, the seller center base URL is
`https://sellercentral.amazon.sa`. Don't guess — look the country up in
the table above.

Common mistakes:
- **WRONG**: `sellercentral.amazon.com.sa` (not a valid Amazon domain)
- **RIGHT**: `sellercentral.amazon.sa`
- **WRONG**: `sellercentral.amazon.co.uk` (old pattern)
- **RIGHT**: `sellercentral-europe.amazon.com` (unified EU account)

## Country Switching (In-Session)

Accounts with several linked marketplaces (e.g. SA + AE) switch country
in-session, without a new login: use the full-page switcher
`/account-switcher/default/merchantMarketplace`. The recipe and its
helper script are in the `amazon-shared` skill (marketplace switcher
section). After switching, pages load the new country's data; do not
open the other marketplace's domain and sign in again.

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
  marketplace. The list's search box and a `searchTerm=` URL parameter
  have both failed to search, so don't rely on them.
