---
name: noon-fbn
description: "Noon Fulfilled-by-noon (FBN) — ASN creation flow, ASN status enum, inventory export, barcode print, and the FBN Reports page for PER-SKU storage / RTV-removal fee reports. Load when scheduling a shipment, managing FBN inventory, creating an ASN, exporting warehouse stock, or pulling per-SKU storage / return fees."
requires: [noon-shared]
---

# Noon — FBN (Fulfilled by noon)

Load the `noon-shared` skill with the Skill tool first; it covers login,
page structure and common modals.

ASN (Advance Shipping Notice) creation, inventory management, barcode
printing and per-SKU fee reports for noon's fulfilment service. Pages
below were observed live on 2026-12-21 (SA).

## Done when

- **ASN:** it has an ASN number and appears on My ASN & Storage
  (`fbn-inbound.noon.partners/en-{cc}`) with a valid status, and its
  products and quantities match the request.
- **Inventory export:** the CSV exists with rows and the warehouse/stock
  columns.
- **Per-SKU fees:** all four Finance reports (Monthly Storage, Long Term
  Storage, Non Saleable Storage, RTV Removal) exist for every requested
  country × service month, each opened and checked against its filename
  (`country_code`, `service_month`), and `scripts/check_fee_rows.py` has
  classified any empty ones. An empty monthly-storage file means the
  month is not published yet — report it as pending, not as a figure
  (§ 1's empty-file note owns the don't-regenerate part).
- **Reconciliation:** `references/fee-reports.md` § 4 is run and the
  residual reported (a magnitude check — the four reports × (1 + VAT)
  against month M's Transaction View `balance_transfer`; it is not an
  exact identity).

## 1. Overview

**URL**: `https://fbn-inbound.noon.partners/en-{cc}?project=PRJ{project_id}`

FBN's inbound pages (My ASN & Storage, Create ASN) live on their own
host, `fbn-inbound.noon.partners`; the rest of FBN (inventory,
returns, fees, reports) stays on `fbn.noon.partners` (the old
`fbn.noon.partners/en-{cc}/asn` path redirects to the inbound host).
Top section shows **Inbound performance tier** (e.g. Silver, "Based on
seller IPS", over the last 90 days), and the page carries **Print
barcodes** and **Create ASN** buttons.

## 2. Tabs on My ASN & Storage

| Tab | Purpose |
|-----|---------|
| Shipments (ASN) | List of all ASNs |
| Storage | Warehouse storage summary |
| Requests | Special requests |
| Product dimensions | SKU dimension overrides |

## 3. ASN Status Values

From the Status filter dropdown on the Shipments tab (2026-12-21):

| Status | Meaning |
|--------|---------|
| Created | ASN drafted, not submitted |
| Cancelled | ASN cancelled |
| Pending | Awaiting noon review |
| Sealed | Sealed for shipment |
| Scheduled | Delivery window booked |
| Handed over | Handed to courier/noon |
| Receiving | Being received at warehouse |
| Putaway in progress | Being stocked |
| GRN completed | Goods Receipt Note completed (fully stocked) |
| Expired | Window expired |
| Pending slot approval | Sealed with a slot request awaiting noon's approval |

A shipment is really booked only when its status is `Scheduled` **and**
it shows a date and slot — `Pending slot approval` holds a request, not
a booking.

## 4. Filters

- Status dropdown
- Shipment-type chips: `All shipments` / `Auto-generated` (2026-12-21)

The grid columns: `ASN # · FROM · TO · CREATED AT · SCHEDULED AT · GRN AT · REQUESTS · STATUS`, paginated at the bottom.

**Timestamps on the FBN pages are UTC** (`CREATED AT` in the grid, the ASN
page's `Created` / `Last updated`) while a UTC+8 machine clock is local —
anchor time comparisons on UTC (seen 2026-12-12..17).

## 5. Create ASN — Full Flow

**URL**: `https://fbn-inbound.noon.partners/en-{cc}/asn/create?project=PRJ{project_id}`

Button entry points:
- "Create ASN" link in left nav
- "Create ASN" button on My ASN & Storage
- "Add FBN Stock" button on product edit page (the `noon-listing` skill § 3.3)

A **3-step wizard** (stepper at the top):
**1 Select SKUs → 2 Review ASN Creation → 3 Seal & Schedule**.

### Step 1 — Select SKUs

The page asks **"How do you want to add SKUs?"** with two choices:

1. **Select in the UI** — Search your catalog and pick SKUs.
2. **Upload an Excel** — bulk-import many SKUs and quantities from a
   spreadsheet.

Pick one → **Continue** (`?step=skus`). With Select in the UI the SKU
list shows `IMAGE / PRODUCT NAME · QUANTITY · VOLUME · SIZE
CLASSIFICATION · STORAGE TYPE`, with `Use Excel instead`, `Selected only
(N)`, `Add dimensions`, `Back`, `Continue`.

<details>
<summary>Older wizard layout (not seen 2026-12-21)</summary>

Earlier builds started with a **Logistics Mode** step (Self Delivery vs
noon Pickup Service) and had four steps. The 2026-12-21 build has three
and no Logistics Mode step; if a page shows it, pick Self Delivery (no
pickup fee, supports all storage types) or noon Pickup Service
(door-to-door pickup, some size classes not eligible).
</details>

### Quota commitment — read before Agree

On the way to sealing, noon asks you to acknowledge a **penalty /
delivery-commitment warning** (sellers who deliver as committed are not
affected). **Agree & Proceed reserves inbound quota** against the
store's allocation, and a missed commitment can be penalised, so continue
only when the user intends to ship this shipment. To explore without
committing, **Cancel** or step back.

```bash
# exit without reserving:
browser-use <<'PY'
js("Array.from(document.querySelectorAll('button')).find(b=>/cancel/i.test(b.textContent))?.click()")
PY
# OR reserve quota & continue:
browser-use <<'PY'
js("Array.from(document.querySelectorAll('button')).find(b=>/agree.*proceed/i.test(b.textContent))?.click()")
PY
```

### Remaining Steps (after Agree)

- Shipping details (warehouse destination, carrier)
- Box & pallet details
- Appointment scheduling
- Review & submit → generates the ASN #. In the one row seen
  (2026-12-21) the id looked like `A<8 digits>PN`; copy the id from the
  page rather than building one.

After sealing, re-read the ASN's status: the seal can land a few minutes
after the click (do not cancel or re-seal on a slow read — read the
status again). A `Pending slot approval` ASN is sealed with a slot
request waiting on noon approval; only `Scheduled` with a date and slot
is a booked window.

## 6. My Inventory Export

**URL**: `https://fbn.noon.partners/en-{cc}/inventory?project=PRJ{project_id}`

Summary cards: Total Stock, Saleable Stock, Non-Saleable Stock.

Tabs: All Warehouses, Saleable, Non-Saleable. The table columns start
`Product · Dimensions · SKU · Pbarcode · Warehouse`, with an **Export**
button and a `Last Updated` stamp above.

Export button triggers direct CSV download (no modal).

```bash
browser-use <<'PY'
new_tab("https://fbn.noon.partners/en-<cc>/inventory?project=PRJ{project_id}")
wait_for_load()
print(page_info())
# Export triggers a direct CSV download (no modal) — click by text:
js("Array.from(document.querySelectorAll('button')).find(b=>/export/i.test(b.textContent))?.click()")
PY
```

Warehouse codes follow a `<CITY-ABBR><NN><OPTIONAL-SUFFIX>` shape
(e.g. a 3-letter city code like `XYZ##S`). Read the exact code from
the page; don't hardcode.

## 7. Print Barcodes

The My ASN & Storage page has a **Print barcodes** button at the top
to generate printable barcodes for FBN shipments.

## 8. FBN Reports — per-SKU storage & RTV removal fees

**URL**: `https://fbn.noon.partners/en-{cc}/fbnreports?project=PRJ{project_id}`

The Transaction View export gives the month's FBN storage as **one
lumped `balance_transfer` row with no SKU attribution**. This page is
where the per-SKU breakdown lives — four Finance reports that together
reconcile to that settlement (as a magnitude check):

| Report | Key | Gives you |
|---|---|---|
| Monthly Storage Charge | `sku` | per-SKU monthly storage fee + average stock |
| Long Term Storage Charge | `sku` | per-SKU long-term (aged 6m/12m) storage fee |
| Non Saleable Storage Charge | `sku` | per-SKU non-saleable ageing storage fee |
| RTV Removal Charge | `barcode` | per-barcode removal/return fee + `shipped_qty` |

The list columns are `Report Name · Report Code · Created by ·
Parameters · Status · Nr. of Rows · Actions`. The page's **Generate
Report** picker has four categories — **Finance**, **Inbound**,
**Inventory**, **Returns** (the report labels are in
`references/fee-reports.md` § 1) — and the list also carries other
report types beside the four Finance ones (e.g. RTV Report - Shipments
/ Requests, FBN Received Report, FBN Inventory Detail Report), each row
with its parameters (Country, service month or date window) and a
per-row **Download**.

Four things that will bite you — headlines only, the detail is the
reference's:

1. **No country field in the modal** — country comes from the `en-{cc}`
   URL segment, and the report *list* is project-wide.
2. **Downloads are named by report type only** — rename each file as it
   arrives or SA/AE overwrite each other (the naming pattern is § 1).
3. **`charged_amount` is ex-VAT and the settlement lags by one month.**
4. **RTV Removal has no `sku`** — the barcode → `pbarcode` join and the
   noon-internal SKU keyspace are § 5's first topic.

Read `references/fee-reports.md` before generating or downloading
anything here — it has the generation flow, the download/rename pattern,
the file layout a monthly report run is checked against, the
reconciliation formula and the join keys.

## Tips

- **"Agree & Proceed" on an ASN commits inbound quota** — only when the
  user intends to ship.
- **A country can be missing a fee report entirely** — run the
  reconciliation (the reference § 4) and generate what is missing rather
  than assuming rounding.

## See also

- `noon-fbn/references/fee-reports.md` — per-SKU fee reports in full
- `noon-shared` — login, page structure (prerequisite)
- `noon-listing` — Add FBN Stock from listing edit page
- `noon-exports` — Transaction View (the settlement + the SKU bridge)
- `noon-ads` — per-SKU ad spend (same keyspace trap)
