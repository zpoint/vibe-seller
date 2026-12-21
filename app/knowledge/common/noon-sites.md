# Noon Seller Center URLs & Navigation

Observed live on 2026-12-21 (SA and AE) unless a date
says otherwise. Labels and paths move; when a page differs, take the
control from the page itself.

## Portal Domains

Noon uses **separate subdomains** for each feature area, all under
`noon.partners`. Post-login portal URLs take a `project=PRJ{project_id}`
query param; a URL without it redirects to the same URL with the
session's project added.

| Feature | Domain | Notes |
|---------|--------|-------|
| Login | the `noon-shared` skill § 1 has the address | |
| Welcome / Home | `welcome.noon.partners` | Links to each store dashboard |
| Store Dashboard | `noon-store.noon.partners` | Renders late; poll for text |
| Catalog Management | `noon-catalog.noon.partners` | My Catalog, create, imports, exports |
| FBN (Fulfilled by noon) | `fbn.noon.partners` | Inventory, returns, fees, reports |
| FBN inbound (ASN) | `fbn-inbound.noon.partners` | My ASN & Storage, Create ASN |
| Sales & Reports | `reports.noon.partners` | Sales dashboard + export |
| Payments & Transactions | `noon-payments.noon.partners` | Statements, SOA, Transaction View, exports |
| Finance invoices | `finance.noon.partners` | Invoices & Credit Notes |
| Ad Manager | `admanager.noon.partners` | Overview, campaigns, settings |
| Vantage Analytics | `vantage.noon.partners` | Own country + account pickers |
| Toolbar overlay | `toolbar.noon.partners` | Cross-origin top iframe, not the sidebar |

The left sidebar (My Catalog, Imports, … on Catalog; SOA, Statements, …
on Payments; the FBN and Ad Manager menus) is rendered in the **page
DOM** (`.ns-side-nav` / product sidebars), not inside the
`toolbar.noon.partners` iframe. That iframe is a fixed top overlay every
portal embeds; on Ad Manager it can cover the viewport for the first
seconds after load (see `noon-ads` skill § 1).

## URL Patterns

### Store Dashboard

```
https://noon-store.noon.partners/en/STR{project_id}-N{CC}/home?project=PRJ{project_id}
```

The path segment `STR{project_id}-N{CC}` is the **store identifier**
(`N` + the country code: `NSA`, `NAE`, …). The `project` query param is
the **project identifier**. Observed accounts use the same numeric value
for both. The dashboard can paint slowly: the first navigation may leave
the body text empty for many seconds; reload/poll for text
("Store Dashboard") before reading it.

### Catalog

```
https://noon-catalog.noon.partners/en/{page}?project=PRJ{project_id}
```

| Page | Path |
|------|------|
| My Catalog | `/catalog` (accepts `?tab=noon`) |
| Create listing (Add Product) | `/catalog/create` |
| Product Detail (edit) | `/catalog/{noon_sku}/d?code={code}&offerTab=noon` |
| Imports | `/imports` |
| Exports | `/exports` |

### FBN

Country code is part of the path (not query). The inbound pages (My
ASN & Storage, Create ASN) live on their own host,
`fbn-inbound.noon.partners`; the old `fbn.noon.partners/en-{cc}/asn`
path redirects to the `fbn-inbound` overview. The rest of FBN stays on
`fbn.noon.partners`:

```
https://<host>/en-{cc}/{page}?project=PRJ{project_id}
```

| Page | Host | Path |
|------|------|------|
| My ASN & Storage | `fbn-inbound.noon.partners` | `/` (the `en-{cc}` root) |
| Create ASN | `fbn-inbound.noon.partners` | `/asn/create` |
| My Inventory | `fbn.noon.partners` | `/inventory` |
| My Returns (RTV) | `fbn.noon.partners` | `/rtv/requests` |
| FBN Fees & Disputes | `fbn.noon.partners` | `/fees` |
| Reports (FBN Reports) | `fbn.noon.partners` | `/fbnreports` |

### Sales & Reports

```
https://reports.noon.partners/en/sales/?project=PRJ{project_id}
```

The page opens on a rolling 30-day window. The range can be put in the
URL and is read by the date inputs (observed 2026-12-21):

```
?from_date=2026-11-01&to_date=2026-11-30&project=PRJ{project_id}
```

The export flow is in the `noon-exports` skill § 1.

### Payments & Transactions

```
https://noon-payments.noon.partners/en/{page}?project=PRJ{project_id}
```

The sidebar labels are not the paths — its anchors point at:

| Page | Path |
|------|------|
| Statements | `/statements/` |
| Statement of Account (SOA) | `/statement-of-account/` |
| Transaction View | `/transaction-view/` |
| Legacy Exports | `/exports/` |
| Invoices & Creditnotes | `https://finance.noon.partners/en/invoices-and-creditnotes?project=PRJ{project_id}` |

Transaction View accepts `fromDate=YYYY-MM-DD`, `toDate=YYYY-MM-DD` and
`country_code=<cc>` in the URL; its header country flag is
`[class*=CountrySwitcher_flagCircle] img` (`…/flags/<cc>.svg`), not the
sidebar `.ns-side-nav__store-flag`.

### Ad Manager

```
https://admanager.noon.partners/en-{cc}/{page}?mpCode=noon&project=PRJ{project_id}
```

| Page | Path |
|------|------|
| Overview / tabs | `/home` (`&tab=dashboard` / `performance` / `campaigns` / `recommendations` / `automated-rules`) |
| Campaign Detail | `/campaign/details/{campaign_id}` |
| Create Campaign | `/campaign/start` |
| Campaign editor | `/campaign/v2?…&campaignCode={id}&mode=edit` |
| Settings | `/settings` |

An `/en-{cc}/home` URL can redirect to `/home?...&advertiserCode=…`
dropping the country segment while the page's country flag keeps the
market (`[class*=CountrySwitcher_flagImage]`, src
`…/flags/<cc>-icon.svg`); the country-switch mechanics and the
tab-link forms are in the `noon-ads` skill § 1. The left nav has
Campaigns, Billing, Vantage, Access Management, Settings — no Budget
entry; `/budget` says "Budget Management Is No Longer Available"
(2026-12-21).

### Vantage Analytics

```
https://vantage.noon.partners/en/?project=PRJ{project_id}
```

The landing page has its own **Select Your Country of Operation** and
**Select Your Account** (the project id) pickers — not the sidebar
store switcher; details in `noon-ads` § 9. The URL gains
`&x-locale=en-{cc}`.

## Country Switching

The mechanism depends on the portal — the URL does not always say
which one is in force:

- **Path-scoped** (`/en-{cc}/`): FBN. Ad Manager accepts an `en-{cc}`
  segment, but a redirect may drop it; the page's country flag is then
  the only truth (`[class*=CountrySwitcher_flagImage]`, src
  `…/flags/<cc>-icon.svg`; see `noon-ads` § 1). Read it before quoting
  figures.
- **Sidebar store switcher** (`/en/` portals: My Catalog, Imports,
  Exports, Sales): the URL is identical for every country. The flag
  `.ns-side-nav__store-flag` (background-image `…/flags/<cc>.svg`) is
  the only tell. Switch by JS-clicking the `.ns-store-list__item`
  `<button>` whose `[class*=item-flag]` is the target flag (names repeat
  across countries), then poll the flag (`noon-shared` § 2 has the
  recipe).
- **Payments** (Transaction View, Statements): header country switcher
  `[class*=CountrySwitcher_flagCircle] img`; the URL param
  `country_code=<cc>` sets it. The Contracts dropdown only lists the
  current country's contracts — it is not the switcher.
- **Vantage**: its own country and account pickers (`noon-ads` § 9).
- **Store Dashboard**: country is the `-N{CC}` path suffix.

## Sign-in

Signing in (email OTP, fetched from a connected mailbox when it matches
the login email, asked of the user otherwise) is the `noon-shared`
skill § 1: load it before opening any noon page. It is the one place
the login address and steps are kept, so no task follows a stale copy.

## Session Persistence

Once logged in, the session is cookie-based across pages on
`*.noon.partners` for the duration of the browser session. A store's
session may still be signed out between tasks (one store's is reset
daily); a redirect to the login page means sign in again — the
`noon-shared` § 1 flow.

## Sidebar Navigation

The page's own sidebar is in the main document:

- Items: `.ns-side-nav__item`, label `.ns-side-nav__item-label`. Many
  carry an empty overlay anchor `.ns-side-nav__item-link` whose `href`
  is the real path — read that `href` instead of guessing a path from
  the label (payments' SOA link is `/en/statement-of-account/`, Legacy
  Exports is `/en/exports/`).
- Ad Manager's sidebar items are `SPAN`s (`ProductSidebar_*`) without
  `href`s; switch tabs by the `<a>`s in the page header
  (`/home?…&tab=campaigns`) or the direct URLs above.
- Prefer **direct URL navigation** for known pages.

## Navigation Cheat Sheet

```
noon.com Seller Center
├── Home                     noon-store.noon.partners/en/STR{project_id}-N{CC}/home?project=PRJ{project_id}
├── Catalog                  noon-catalog.noon.partners/en/
│   ├── Add Product          /catalog/create
│   ├── My Catalog           /catalog
│   ├── Product Detail       /catalog/{sku}/d?code={code}&offerTab=noon
│   ├── Imports              /imports
│   └── Exports              /exports
├── Fulfilled by noon
│   ├── My ASN & Storage     fbn-inbound.noon.partners/en-{cc}
│   ├── Create ASN           fbn-inbound.noon.partners/en-{cc}/asn/create
│   ├── My Inventory         fbn.noon.partners/en-{cc}/inventory
│   ├── My Returns (RTV)     fbn.noon.partners/en-{cc}/rtv/requests
│   ├── FBN Fees             fbn.noon.partners/en-{cc}/fees
│   └── FBN Reports          fbn.noon.partners/en-{cc}/fbnreports
├── Sales & Reports          reports.noon.partners/en/sales/  (from_date, to_date)
├── Payments & Fees          noon-payments.noon.partners/en/
│   ├── Statements           /statements/
│   ├── SOA                  /statement-of-account/
│   ├── Transaction View     /transaction-view/  (fromDate, toDate, country_code)
│   ├── Invoices & CN        finance.noon.partners/en/invoices-and-creditnotes
│   └── Legacy Exports       /exports/
├── Ads                      admanager.noon.partners/en-{cc}/
│   ├── Tabs                 /home?…&tab=dashboard|performance|campaigns|recommendations|automated-rules
│   ├── Campaign Detail      /campaign/details/{id}
│   ├── Create Campaign      /campaign/start
│   ├── Campaign editor      /campaign/v2?…&campaignCode={id}&mode=edit
│   └── Settings             /settings
└── Vantage Analytics        vantage.noon.partners/en/  (own country/account pickers)
```

Post-login URLs take `?project=PRJ{project_id}` — a URL without it is
redirected with the session's project added (2026-12-21).
