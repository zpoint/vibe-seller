# Fulfillment (FBA) reports

## Contents

- [Report Central](#report-central)
- [Monthly Storage Fees: publication latency](#monthly-storage-fees-publication-latency)
- [FBA Customer Returns: exact dates](#fba-customer-returns-exact-dates)
- [The calendar walk (three shadow roots)](#the-calendar-walk-three-shadow-roots)
- [FBA removal / disposal orders](#fba-removal--disposal-orders)

## Report Central

**URL:** `https://sellercentral.amazon.{tld}/reportcentral/WelcomePage`
(Return Reports and most inventory reports live here too.)

Left-sidebar report links carry `id=report-nav-link-url`:

| Category | Reports |
|----------|---------|
| Inventory | Inventory ledger report, Stranded Inventory, Reserved Inventory, Amazon Fulfilled Inventory, Manage FBA Inventory |
| Shipping | Inbound Performance, Outlet Deals |
| Orders | Amazon Fulfilled Shipments, Amazon Fulfilled Shipments – Tax Invoicing, All Orders |
| Fees | Fee Preview, Monthly Storage Fees, Aged Inventory Surcharge report |
| Returns | Reimbursements, FBA customer returns, Replacements, Removal Order Detail, Removal Shipment Detail |
| Other | EPR Category Reports |

Each report page has a **Download** tab with a history table: Report Type |
Date Range Covered | Date Requested | File Format | Report Status. Reuse a
row that already covers the requested range (the skill's
"Reuse before you request").

Flow:

```bash
browser-use <<'PY'
new_tab("https://sellercentral.amazon.{tld}/reportcentral/WelcomePage")
wait_for_load()
print(page_info())   # sidebar links carry id=report-nav-link-url
PY
```

Then: open the report from the sidebar, set the date range (see the
date-range section of SKILL.md), click **Request Report** (a `kat-button`:
use the host → inner-button walk from SKILL.md), poll until the new row is
ready (typically 1-5 min), and download it with the download snippet,
matching the row by its date-range substring. Confirm the new row's **Date
Range Covered** is what you asked for before downloading.

## Monthly Storage Fees: publication latency

Storage fees for month M are not published early in M+1. Requests made in
roughly the first two weeks of M+1 return `No Data Available` (the request
itself is accepted); the same range requested from about day 15 of M+1
returns a Download within ~30 s. Older months (M-2, M-3) request fine at
any time. Repeat requests do not make Amazon publish sooner.

The page header's "Report data 24 hours old" is about freshness of
already-published values, not about when a month appears.

When Storage Fees for the previous month comes back empty:

1. Don't keep retrying in the same task.
2. Produce every other expected file (transaction CSV, FBA customer
   returns, the ads report) — those publish on a different cadence.
3. Report it as pending in the task result. A later run picks it up as a
   backfill.

You don't have to classify this yourself: the server derives the expected
file set from the store's capabilities and the calendar, and records a
not-yet-published fee report as *pending* rather than as a failure. Just
report honestly what you got, and don't call `vibe_seller_set_task_error`
for it.

**A header-only file is not a delivered file.** An unpublished monthly fee
report downloads as a valid CSV with a header and zero data rows — a few
hundred bytes. Count rows before claiming a file.

## FBA Customer Returns: exact dates

**URL:** `https://sellercentral.amazon.{tld}/reportcentral/CUSTOMER_RETURNS/1`

The date control is a **preset dropdown** (initial title
`last day (yesterday)`; options last 1/3/7/14/30/90/180 days) plus an
**`Exact dates`** option (`kat-option value=-1`) at the bottom. Presets are
anchored to today, so "last 30 days" is not a calendar month (on June 3 it
covers May 4 → June 3). For a calendar month, use `Exact dates`.

- Pick `Exact dates` first: the `.csv` request control only appears once an
  exact range is chosen (with a preset, only a TSV button shows). This
  control is Report Central's preset dropdown (`.select-header`): **open
  it with a JS `.click()` on `.select-header`** (a coordinate click often
  only focuses it), then choose the option by **dispatching `mousedown` /
  `mouseup` / `click`** on the `kat-option` (a coordinate click or plain
  `.click()` closes the list with the value unchanged). Re-read both the
  dropdown's `value` and `.selection-text` afterwards — the first read
  can still show the old label.
- Set start and end with the calendar walk below. Programmatic value-sets
  on `kat-date-*` widgets (attributes, `startValue`/`endValue`, the inner
  `<input>.value` with events, CDP `Input.insertText`) all update the
  visible field but the report still generates for today — the submit
  reads an internal model that only real clicks update. When the calendar
  cells render at zero width, fall back to the inner input two shadow
  roots down (`kat-date-picker.start → shadowRoot → kat-input →
  shadowRoot → input`), send **real** key events (Ctrl+A, type
  `YYYY/MM/DD`, Enter), and verify the `kat-date-picker`'s `value`
  **attribute**.
- Request the `.csv` (a `kat-button`), then confirm the new history row's
  date range is your month, not today, before downloading. A row whose
  status reads "No data available" (无可用数据) has no download button —
  that is the answer (no returns in the range), not a missed control.
  Don't retry it or widen the range to hunt for the file.

**UTC edge rows are normal.** The filter is marketplace-local but the CSV's
`return-date` column is UTC, so a row dated the previous month's last day
at ~21:00–23:59 UTC belongs to the requested month. Keep it.

**On a unified SA/AE account seen in Dec 2026 the FBA Customer Returns
report was account-level**: the same window's file downloaded
identically from every domain of the account (same report id, same md5),
and the CSV had **no marketplace/country column** — split it per site by
`fulfillment-center-id` instead (that account's mapping was `AUH1` = AE,
`JED4`/`RUH8` = SA; the mapping is account-specific — check the CSV's
own columns and the account's FC codes before splitting, and don't
assume the report lacks a marketplace column on another account). One
file can fill two markets' monthly `return.csv`.

The download lands as a numeric report id (e.g. `50000000001.csv`) in the
store downloads dir; rename it to `return.csv` for a monthly report run.

**Monthly Storage Fees (`STORAGE_FEE_CHARGES`)**: in the session seen
its control was a month + year `kat-dropdown` rather than exact dates
(month values are 0-indexed — `0` = January; read the option labels
instead of assuming the range). When the month dropdown overflows the
viewport, widen the viewport with `Emulation.setDeviceMetricsOverride`
(taller than the dropdown) or JS-click the option.

## The calendar walk (three shadow roots)

The calendar cells are three shadow roots down:
`kat-date-range-picker` → `.shadowRoot` → `kat-date-picker.start` (or
`.end`) → `.shadowRoot` → `kat-calendar` → `.shadowRoot`. A
`querySelector` from `document`, or a click aimed by eye, finds nothing and
fails silently — the field keeps today's date and you get a one-day report.

Both pickers' popovers render at the same screen position, so re-read
coordinates after every click rather than reusing them. A future month's
day cells are disabled; clicks on them no-op.

```bash
browser-use <<'PY'
def cal(which):                     # which: 'start' or 'end'
    """(header, day-cells) for one picker, through all three roots."""
    return js("""
      var rp  = document.querySelector('kat-date-range-picker');
      var dp  = rp.shadowRoot.querySelector('kat-date-picker.%s');
      var sr  = dp.shadowRoot;
      var cal = sr.querySelector('kat-calendar');
      var root = cal && (cal.shadowRoot || cal);
      if (!root) return null;
      var hdr = root.querySelector('[class*=header],[class*=title]');
      var cells = [].slice.call(root.querySelectorAll('td,[role=gridcell]'))
        .map(function(e){ var r = e.getBoundingClientRect();
          return {t:(e.innerText||'').trim(),
                  x:Math.round(r.x+r.width/2),
                  y:Math.round(r.y+r.height/2)}; })
        .filter(function(e){ return e.t && e.x > 0; });
      return {hdr: hdr ? hdr.innerText.trim() : '', cells: cells};
    """ % which)

def icon(which):                    # the calendar icon that OPENS it
    return js("""
      var rp = document.querySelector('kat-date-range-picker');
      var dp = rp.shadowRoot.querySelector('kat-date-picker.%s');
      var ic = dp.shadowRoot.querySelector('kat-icon[name=calendar-alt]');
      var r  = ic.getBoundingClientRect();
      return {x:Math.round(r.x+r.width/2), y:Math.round(r.y+r.height/2)};
    """ % which)

def prev(which):                    # the "previous month" chevron
    return js("""
      var rp = document.querySelector('kat-date-range-picker');
      var c  = rp.shadowRoot.querySelector('kat-date-picker.%s')
                 .shadowRoot.querySelector('kat-calendar');
      var root = c.shadowRoot || c;
      var ch = root.querySelector('kat-icon[name=chevron-left]');
      var r  = ch.getBoundingClientRect();
      return {x:Math.round(r.x+r.width/2), y:Math.round(r.y+r.height/2)};
    """ % which)

def pick(which, target_hdr, day):
    """Open *which*, page back to target_hdr, click *day*."""
    import time
    p = icon(which); click_at_xy(p['x'], p['y']); time.sleep(2)
    for _ in range(18):                        # bounded
        c = cal(which)
        if c and c['hdr'] == target_hdr:
            break
        p = prev(which); click_at_xy(p['x'], p['y']); time.sleep(1.5)
    else:
        raise RuntimeError('never reached ' + target_hdr)
    hit = [e for e in cal(which)['cells'] if e['t'] == str(day)]
    if not hit:
        raise RuntimeError('no cell %s in %s' % (day, target_hdr))
    click_at_xy(hit[0]['x'], hit[0]['y']); time.sleep(1.5)

def committed():
    return js("""
      var rp = document.querySelector('kat-date-range-picker');
      return {s: rp.shadowRoot.querySelector('kat-date-picker.start')
                    .getAttribute('value'),
              e: rp.shadowRoot.querySelector('kat-date-picker.end')
                    .getAttribute('value')};
    """)

pick('start', 'July 2026', 1)
pick('end',   'July 2026', 31)
print(committed())   # both dates should be set; if not, a click missed
PY
```

Check `committed()` before requesting: a missed click is otherwise
invisible, and the resulting one-day report looks like a normal file. If
paging back many months risks the wrapper's 120 s limit, split `pick('start')`
and `pick('end')` into separate invocations.

## FBA removal / disposal orders

- **Open the create page directly**:
  `sellercentral.amazon.<tld>/recoveryui/removal-order/create`. It is
  the classic form page (not NGS-trimmed) and needs no prior inventory
  selection — add items with its own search box. The inventory page's
  bulk route (group actions → create removal order) is unreliable: its
  menu item lives in a `kat-dropdown-button` shadow root (`button.option`)
  where only `click_at_xy` lands, JS and synthetic clicks do nothing,
  and a near-miss closes the menu.
- **The removal-method radio must be clicked on the `input` itself.**
  The shadow root's `.kat-radiobutton-icon` sits over the input;
  clicking the icon or the label does not select (the shadow
  `<label for>` does not associate with the light-DOM input). Only the
  pixels where `elementFromPoint` returns the input set `checked=true`.
- **Quantity**: the sellable-quantity field is a `kat-input[type=number]`
  whose real input is in its shadow root — click the box and type, then
  dispatch `input` / `change` / `blur` on that input, or the footer
  total (sellable quantity: N) never refreshes. The unsellable-quantity
  field shows `N/A` (disabled) when the SKU has no unsellable stock. The
  quantity column is the sellable quantity, capped at that SKU's
  sellable count.
- **Add a product**: type the SKU in the search box → click the
  magnifier → the result's "add to list". Searching an exact SKU can
  return several same-family ASINs, so claim the result by its
  **FNSKU** (the card prints ASIN + FNSKU, no SKU) — never by title.
  The added row shows the real SKU and total units.
- **Submit in two steps**: review → a confirm dialog lists removal order
  id / SKU count / sellable quantity / unsellable quantity / removal
  method → click the dialog's own confirm (the word appears several
  times on the page — pick the dialog's by rect).
- **The disposal fee is not shown before submitting**; only the
  processing window (10–14 business days; longer in peak season was
  seen) appears. The per-unit fee shows up later in the billing /
  removal report.
- **Check submitted orders** at `/reportcentral/REMOVAL_ORDER_DETAIL/0`
  (also Report Central → Removal Order Detail). The page's table is
  often entirely empty because it defaults to `days=1`; read the
  same-origin XHR instead: `GET /reportcentral/api/v1/getOnlineReportRecords?type=RemovalOrderDetail&size=50&offset=0&days=30&sDate=&eDate=&sDateOff=0&eDateOff=0&cols=removal_order_id&cols=creation_date&cols=order_status&cols=request_qty&cols=completed_qty&cols=cancelled_qty&cols=in_process_qty&cols=order_type&cols=order_source`
  returns `columnData` rows: order id / creation time / status /
  requested / completed / cancelled / in progress / order type (e.g.
  `DESTROY`) / source (e.g. `SELLER_CENTRAL`). Raise `days` (30/90) for
  history; repeated requests get 429. A pending order's order-id column
  is often empty on the page — the number is only shown in the
  confirmation dialog; seller-pickup orders appear within minutes.
- **Ageing bands**: read `/inventoryplanning/manageinventoryhealth` —
  each row renders bands `0-60 / 61-90 / 91-180 / 181-330 / 331-365 /
  365+`. The bands sum to the SKU's on-hand total (a few units more than
  the available count). To dispose only the 365+ band, put that band's
  count in the quantity field. A pending removal order's stock
  disappears from the bands immediately (it moves to reserved /
  processing at the fulfillment center), so the same units are not
  disposed twice.
- **Long-term storage starts at 181 days on MX** (on the tested
  account): the estimated-long-term-storage-fee column counts the
  181-day-and-older units and the 331–365 band is charged too —
  clearing only the 365+ band does not remove the ageing fee there.
- The inventory page caches hard: available / reserved numbers do not
  move right after submission, so they are not evidence nothing
  happened.
