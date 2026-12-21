# noon Sales export — range, recovery, and the sales API

Read from `noon-exports` § 1. Observed live 2026-12-21 (SA/AE): the
date-range URL params and `export/latest` below. The dashboard endpoints
marked *recorded* come from an earlier run's notes (2026-12-11) — they
answered then; re-check the shape if one changes.

- [Set the range](#set-the-range)
- [The Export File modal](#the-export-file-modal)
- [Recover the newest export](#recover-the-newest-export)
- [The sales dashboard endpoints](#the-sales-dashboard-endpoints)

## Set the range

Put the range in the URL and read the inputs back:

```
https://reports.noon.partners/en/sales/?project=PRJ{id}&from_date=2026-11-01&to_date=2026-11-30
```

The two inputs (`input[placeholder="Start date"]` / `"End date"`) then
read `01 Nov 2026` / `30 Nov 2026`. Without params the page opens on a
rolling 30-day window. If the inputs still show the old range, reload
once with the URL params — do not keep typing into the date picker.

## The Export File modal

Click **Export** (top-right) → the modal reads **Export File**, "The
last generated export might be outdated…", the previous file name and
time, and buttons **New export** / **Cancel export**. Click **New
export**. The previous file's row disappears, and the new file's link
can take minutes to show — or not show in the modal at all (measured:
> 3 min). Re-generating the same window does not help; the file is
generated server-side.

When the link does appear, clicking it downloads into
`$VIBE_STORE_DOWNLOADS/` — the name is
`sales_export_{mm-dd-yyyy}_{hh:mm:ss}_{project}_{cc}_{seq}.csv`. Move it
into the task workspace at once; the next export for another country
gets a ` (1)` suffix.

## Recover the newest export

The page's own status call answers with the latest export (equivalent to
what the modal shows after a refresh):

```
POST https://reports.noon.partners/_vs/mp/mp-inventory-health-api-sales-dashboard/export/latest
body: {"country_code": "SA"}
→ {"id_exports": …, "status": "Success",
   "export_attachment": {"file_name": "sales_export_….csv", "url": "https://storage.googleapis.com/…"}}
```

`url` is a signed GCS link (the same one the modal links to). Open it in
the browser (`new_tab(url)`), which downloads it into
`$VIBE_STORE_DOWNLOADS/`, or download it directly. Refresh the Sales
page and open Export again to see the link in the UI. A job can also end
`Failed` in this answer — then the export did not build.

Run the call from the Sales page's own origin (the endpoint is
same-origin there) with a synchronous XHR in `js()`, or via the browser
tab.

## The sales dashboard endpoints

Base: `https://reports.noon.partners/_vs/mp/mp-inventory-health-api-sales-dashboard/`
(*recorded* 2026-12-11; verified: `/export/latest`).

| Endpoint | Method + body | Returns |
|---|---|---|
| `/sales-dashboard/list` | POST `{"country_code":"SA","page":1,"per_page":500,"filters":{},"from_date":"2026-11-01","to_date":"2026-11-30"}` | `{"hits":[{order_timestamp, gmv_lcy, offer_price, currency_code, status, partner_sku, sku, awb_nr, …}], "total":N}` |
| `/sales-dashboard/filters` | GET `?country_code=SA` | dropdown options |
| `/export/generate` | POST `{"country_code":"SA","export_config":{"from_date","to_date","search","filters":{"page","per_page","filters":{}}}}` | `"ok"`; job may end `Success` or `Failed` in `/export/latest` |
| `/export/latest` | POST `{"country_code":"SA"}` | last export + signed attachment URL |
| `/export/cancel/{id_exports}` | POST | cancels the job |

Points that cost time when missed (*recorded*):

- **The body is flat** — `{country_code, page, per_page, filters,
  from_date, to_date}`. A nested `{"config":{…}}` is ignored and the
  default 30-day window comes back.
- **`country_code` is required** (omitting it is a 400).
- `country_code` picks the site directly — no sidebar switch needed for
  a read.
- `per_page` 250–1000 is safe (1000 rows ≈ 3.5 s); beyond that, paginate
  and aggregate inside the page, reading the aggregate in short `js()`
  calls.
- The endpoint occasionally answers HTTP 500 with a traceback body —
  retry, and parse `responseText` with `JSON.parse`.
- History goes back 13+ months; `/sales-dashboard/list` returns each
  month's rows with `seen == total`.
- `/export/generate` for a `country_code` other than the page's store
  comes back `Failed` — use `/sales-dashboard/list` for another country.
