# Business Reports, Tax Document Library, listing reports

## Contents

- [Business Reports (retiring)](#business-reports-retiring)
- [Tax Document Library](#tax-document-library)
- [Listing reports (Custom Reports)](#listing-reports-custom-reports)
- [Seller Central homepage sales card](#seller-central-homepage-sales-card)
- [Manage Orders (`/orders-v3`)](#manage-orders-orders-v3)

## Business Reports (retiring)

**Retiring at the end of 2026.** A "Business Reports is retiring by the
end of the year. Move to Custom Analytics now" / 「业务报告将于年底停用。
立即迁移到定制分析」 banner was seen on SA/AE accounts (2026-11-18). Use
[Custom Analytics](custom-analytics.md) for new work; this page is kept
for the window in which both exist, because its CSV still carries ASINs
(the Custom Analytics export leaves them empty).

**URL:** `https://sellercentral.amazon.{tld}/business-reports` (lands on
`#/dashboard`, the Sales Dashboard). The NGS drawer and favorites row
link the older `/gp/site-metrics/report.html#/dashboard`, which opens the
same page. Append `?ngs_do_not_redirect_flag=1` to render it in classic
chrome if the NGS trim gets in the way; it loads under both.

The left sidebar groups **Dashboards** (Sales Dashboard), **By Date** and
**By ASIN**. Report rows are anchors whose `#/report?id=…` hrefs are
language-stable — match by href, not the localized label:

| Report | href fragment |
|---|---|
| Sales and Traffic | `#/report?id=102:SalesTrafficTimeSeries` |
| Detail Page Sales and Traffic (by date) | `#/report?id=102:DetailSalesTrafficByTime` |
| Seller Performance | `#/report?id=102:SellerPerformanceForMerchants` |
| Detail Page Sales and Traffic (by ASIN) | `#/report?id=102:DetailSalesTrafficBySKU` |
| Detail Page Sales and Traffic By Parent Item | `#/report?id=102:DetailSalesTrafficByParentItem` |
| Detail Page Sales and Traffic By Child Item | `#/report?id=102:DetailSalesTrafficByChildItem` |
| Sales and orders by month (seen on US only) | `#/report?id=SalesOrderByMonth` |

**In the session seen (US, 2026-12-21) the two `kat-date-picker`s did
not open** — `kat-calendar` stayed `display:none` (clicking the icon,
the inner input or focusing it all failed), and `startDate` / `endDate`
in the URL hash were ignored; the page served only its default recent
window of settled days. Check the live picker before relying on it, and
for a custom monthly series use **Custom Analytics**
(`br-sales-traffic-seller-performance-template`, per-day `Ordered
revenue` = `TOTAL_ORDERED_PROD_SALES_AMT`).

Data is pre-loaded. The **Download (.csv)** / 「下载 (.csv)」 button is
`kat-button[data-testid=BR_TABLE_BAR_DOWNLOAD_BUTTON]` in the bar above
the table; click the `<button>` inside its shadow root. It often renders
below the fold, where a coordinate click at its first-read box does
nothing: `scrollIntoView({block:'center'})`, re-read the box, then click.
It exports the current view instantly as `BusinessReport-MM-DD-YY.csv`,
named by the download date, not by the report's range. Values are display
strings: `"1,234"`, `12.34%`, `"SAR 1,234.56"`.

**The CSV's window ends at yesterday and its last row can be an
unsettled partial day.** Check the last row's date/flag before summing,
and check whether the table's 总计 row includes it. A day missing from
the table may simply not be settled yet, not a zero-sales day. The Sales
Dashboard (`#/dashboard`) carries the unsettled today/yesterday snapshot
(销售快照: orders, units, revenue, timestamp).

## Tax Document Library

**URL:** `https://sellercentral.amazon.{tld}/tax/seller-fee-invoices`

- The list renders the whole history at once — **no Load More button and
  no filter control** were present on the MENA stores recorded in
  knowledge (lists of hundreds of rows); a US account with no
  seller-fee invoices showed the empty 「无可用发票」 state
  (2026-12-21). To fetch a period, filter the DOM client-side on the
  Start Date / End Date + Marketplace columns.
- The header row lists 11 columns, but every `<tr>` carries **17 `<td>`**
  in the rows seen (the first three empty): Invoice Type = `td[3]`,
  File Type = `td[4]`, Invoice Number = `td[5]`, Marketplace = `td[10]`,
  Start = `td[11]`, End = `td[12]`.
- Every row's Invoice File Type was PDF on the tested accounts (no CSV
  rows, though the page-top CSV explainer banner is still present).
- The Action column's View control is
  `button#view_invoice_button-announce` with `value="urn:alx:ver:{UUID}"`;
  clicking it form-POSTs and downloads the PDF. It occasionally opens in
  a new tab instead of downloading.

Columns:

```
Invoice Type | Invoice File Type | Invoice Number | Payer Name | Payer Registration |
Supplier Name | Supplier Registration | Marketplace | Start Date | End Date | Action
```

| Invoice Type |
|-------------|
| Fulfillment by Amazon Tax Invoice |
| Merchant VAT Credit Note |
| Merchant VAT Invoice |
| Product Ads VAT Invoice |
| Product Ads VAT Credit Note (SA; number has no `INV-`/`CN-` segment) |

- **The invoice-number prefix does not identify the marketplace** on a
  unified account — an `AE-…` number can carry `Marketplace = Amazon.sa`.
  Filter on the `Marketplace` column.
- **The number's `INV-`/`CN-` segment does not reliably identify the
  document type** either (a `-CN-` numbered FBA note can read
  `Fulfillment by Amazon Tax Invoice`); the face's heading is
  authoritative.
- On a MENA account (knowledge recorded Dec 2026), Product Ads VAT
  Invoices had stopped being issued in 2025 (the last AE one covered
  2024-12; a banner points to the advertising console) — a newer month
  without one is not necessarily missing.

```bash
browser-use <<'PY'
new_tab("https://sellercentral.amazon.{tld}/tax/seller-fee-invoices")
wait_for_load()
print(page_info())   # View buttons: id=view_invoice_button-announce
# Each View button has value=urn:alx:ver:{UUID}; clicking it form-POSTs to
# /tax/seller-fee-invoices and downloads the PDF. Match the row by its
# Start/End Date text before clicking its View button.
js("document.querySelector('#view_invoice_button-announce').click()")   # first row
PY
```

The PDF is a formal tax invoice (number, dates, seller/supplier VAT
details, line items, VAT, totals). On some accounts every row is PDF;
older notes about CSV breakdowns and a Load More list no longer match
the live page.

## Listing reports (Custom Reports)

**URL:** `https://sellercentral.amazon.{tld}/listing/reports`

Report types: **Active Listings Report**, **All Listings Report**. The
table is already 「所有商品报告 / All Listings Report」 by default; it
lists past batches with Report Status and a **下载 / Download**
`kat-button` per row.

1. **A unified account seen in Dec 2026 listed a nightly per-site
   report** — check for a recent row first and download the newest one
   per site instead of requesting (read `ue_mid` and the header's
   store/country label per domain before trusting the row list; request
   only when no row covers your window — see below). The row shows the
   *generation* time; the downloaded file's name carries the *data*
   date.
2. The **download control is a `kat-button`**, not an `<a>` — it does
   not appear in a `querySelectorAll('a,button')` sweep. Click the
   inner `<button>` in its shadowRoot (`k.shadowRoot.querySelector('button').click()`,
   after `scrollIntoView`).
3. On the tested account the download filename was localized and the
   same for every site (`所有商品报告_MM-DD-YYYY.txt` in a Chinese
   session) — rename it per country before the next download, or the
   next site overwrites it.
4. The ASIN column is `asin1` — on rows whose `product-id-type` is `3`,
   `product-id` holds a 12-digit internal catalogue id, not the ASIN. The
   same ASIN can appear on two rows under different seller SKUs (e.g. an
   Active listing and an inactive system listing) — dedupe on `asin1`.
5. Statuses are `Active` / `Inactive` / `Incomplete` — all three are
   listings the store sells and belong in the product universe.

**Requesting a new report.** The report-type `kat-dropdown` lays out no
options in a background tab (every `kat-option` rect is 0×0) —
`cdp('Page.bringToFront')` after `new_tab()`, then open it with
`click_at_xy`, read the `kat-option` boxes from the dropdown's
`shadowRoot`, and `click_at_xy` the one you want. The **Request Report**
`kat-button` only appears after an option is selected (All Listings =
value `47700`). A requested row can become downloadable before its
content is ready — it may serve a header-only file; check the row count
and re-download the same row later rather than concluding the catalog
is empty.

On a unified account the All Listings TSV follows the marketplace the
domain is pinned to (`amazon-shared` § 4a-bis): files from two
subdomains have been seen to share most rows yet each hold ASINs the
other lacks, with `open-date` in each marketplace's own timezone. The
file has no marketplace column, so read `ue_mid` on the domain before
you download, and keep each country's file apart.

## Seller Central homepage sales card

`sellercentral.amazon.<tld>/amazonsell/business` →
`[data-testid="global-sales-widget-body-container"]` is the **live**
"today / ordered product sales" (已订购商品销售额) figure. Reported daily
data reaches only **yesterday**, so this card is the only source for
today's live figure.

- The card remembers its marketplace selection but still reads the
  **whole account** until you click apply (the button turns into reset).
  The selection panel opens only by clicking the **caret** — not the
  token text and not a JS `.click()`. The panel closes itself between
  browser-use calls: reopen it each step and read the caret's coordinates
  fresh in the same call (the caret is the `span[class*=awsui_arrow]`
  inside `[data-testid="global-sales-widget-marketplace-selector"]
  button`; coordinate-click it). Country rows are `[role=option]` whose
  text starts with the country name; region group rows also carry
  `aria-selected="false"`, so match by the row's full text. Finish with
  `[data-testid="global-sales-widget-marketplace-selector-apply-button"]`;
  its sibling `…-clear-button` is reset.
- The date picker defaults to the last 7 days; switch it to **Today**
  (当天) to read today (options: Today / last 7 days / last 30 days /
  last 3 months / last 6 months / last year / custom).
- **The card's currency is the current Seller Central domain's**, not the
  row's site (on tested accounts `.sa` shows SAR, `.ae` AED, `.com.au`
  AUD). Read a site's own currency on that site's domain.
- **Today starts at the site's local midnight**, but the hour axis is
  drawn in the browser's timezone, so the same site reads differently on
  different domains (e.g. local 00:00 appears as 05:00 on a UTC+8
  browser for `.sa`, 04:00 for `.ae`, the previous day 21:00 for
  `.com.au`). The same site can differ by an order between domains;
  cross-check with a second domain.
- **A multi-day KPI behaves like a daily average, not the sum of those
  days.** Take the daily figures and sum them yourself.
- On a tested domain the Manage Orders page could be empty for every
  preset range while the card showed sales: never read that orders
  page's zero as "no orders".
- The card's timestamp follows the **browser timezone**, not site local
  time.
- **It is not interchangeable with Business Reports' ordered-product-
  sales figure**: the card's marketplace selector is a multi-country
  list, so card figures and Business Reports figures are different
  calibers even for the same site.

## Manage Orders (`/orders-v3`)

How the two order lists split, the account-wide rows, the date-range URL
window (including why the custom range is unreliable), the order-detail
page and the list paths are in
`knowledge/project/common/amazon-sites.md` (§ Reading orders); follow
that section as the single source for the rules. The page itself adds:

- **On the tested accounts `/orders-v3` opened on the FBA list**;
  seller-fulfilled is a separate view
  (`/orders-v3/mfn/unshipped/easyship`,
  `/orders-v3/mfn/unshipped/selfship`; FBA `/orders-v3/fba/all`). Check
  which list loaded (it can differ by store), and use the on-page
  view-switch links: they are plain `<a>` — read the href and
  `new_tab()` it; a coordinate click does nothing.
- **The date control is `#myo-table-date-range`**, a `<select>`
  (`last-1 | last-3 | last-7 | … | custom`), set with the native value
  setter plus a `change` event. `startDate=` / `endDate=` in the URL are
  ignored (the server falls back to its default, last 3 days).
- **Avoid the custom date range** (`custom`): on the tested pages it
  opened a JS calendar with no form, inputs with no id/name and no apply
  button, and submitting it empty returned a fake "no orders found"
  (details: `amazon-sites.md` § Reading orders).
- The list is live: between two reads a pending-payment-verification
  order can disappear (cancelled/refunded), so a re-read minutes later
  gives a smaller count.
- **Count by parsing the page text, not `tbody tr`**: the order id
  appears twice (order number + seller order number); dedupe on
  `\d{3}-\d{7}-\d{7}`. The sales-channel marker sits within ~300
  characters after the id, the date/time within ~300 characters before
  it.
- **The table is progressively rendered**: right after `wait_for_load()`
  it holds only ~15 rows and fills to 100 later. Set results per page
  (`#myo-table-results-per-page`) to 100 and sort by order date
  descending, then check the row count against the footer; the table
  header's "N orders" cannot be used directly.
- Cell layout (on the tested pages): `td[1]` relative time + order date,
  `td[2]` order id + delivery channel + sales channel + seller order id,
  `td[4]` item name / ASIN / SKU / quantity / line subtotal, `td[7]`
  order status; one order can span several rows.
- Row dates change format (`2026/11/11` vs `2026-11-11`) — normalise with
  `(\d{4})\D(\d{1,2})\D(\d{1,2})` before comparing.
- **Filters are remembered server-side** across reloads (date range and
  rows per page) — set them explicitly every run.
- For a per-day count, set the rows-per-page select to 100 (same
  dispatch) and count rows by the order's own date in the site's local
  time (AE = GST, UTC+4; SA = AST, UTC+3; AU = AEDT, UTC+11 in summer;
  rendered `YYYY-MM-DD`).
