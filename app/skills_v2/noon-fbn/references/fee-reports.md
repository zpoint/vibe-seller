# Noon FBN — per-SKU fee reports (storage, RTV removal)

Read from `noon-fbn` § 8 when a task needs **per-SKU** FBN charges —
monthly storage, long-term storage, non-saleable ageing storage, RTV
removal — rather than the single lumped settlement line the Transaction
View gives you.

## Contents

1. Page + report catalogue
2. Generating a missing report
3. Downloading — naming, checking, empty files
4. Reconciliation
5. Column shapes + join keys

The Transaction View export (see `noon-exports` § 2) reports the whole
month's FBN storage settlement as **one `balance_transfer` row** with an
opaque `Others including VAT` amount and **no SKU attribution**. The FBN
Reports page is where the per-SKU decomposition lives.

## 1. Page + report catalogue

**URL**: `https://fbn.noon.partners/en-{cc}/fbnreports?project=PRJ{project_id}`

`Generate Report` (top-right) opens **Generate New Report** — a
two-level picker, **Reports Name** (category) → report — then the
report's own parameters. Live categories and reports (2026-12-21):

| Category | Reports |
|---|---|
| **Finance** | Estimated Monthly Storage Fees Report, **Monthly Storage Charge Report**, **Long Term Storage Charge Report**, **Non Saleable Storage Charge Report**, **RTV Removal Charge Report**, Estimated Saleable Long Term Storage Fees Report, Estimated Non-Saleable Long Term Storage Fees Report |
| Inbound | FBN Received Report, Scheduled Delivery Accuracy, Inbound Performance Score |
| Inventory | FBN Inventory Detail Report, FBN Inventory Ledger Report - Summary View, FBN Inventory Ledger Report - Detailed View |
| Returns | Saleable Recommended RTV Report, Non-saleable Recommended RTV Report, RTV Report - Requests, RTV Report - Shipments |

Report labels end in `Report` (`Monthly Storage Charge Report`); the
dropdown's option text is the exact match. The **four bolded Finance
reports are the complete decomposition** of the storage settlement (see
§ 4). The others are not needed for fee work.

### Facts that shape the flow

1. **There is no country field in the modal.** The report's country comes
   from the **`en-{cc}` segment of the page URL**. To generate an AE
   report, be on `…/en-ae/fbnreports…`. Generating from
   `en-sa` silently produces an `sa` report.
2. **The report LIST is project-wide** — an `en-sa` page lists both `sa`
   and `ae` rows (and an `en-ae` page lists the same list). So you only
   need to switch URL to *generate*, never to *download*.
3. **`Service Month` is a month picker**, not a date range. Future
   months are greyed out. Read the field back as `YYYY-MM` before
   submitting rather than assuming the click landed.
4. **The modal opens late and its layout moves** as fields render, so
   locate each control by its placeholder/text (`Select a category` /
   `Select a report` / `Select month`) at click time. A stale or
   not-yet-open modal is the usual cause of a "category not found"
   failure.
5. **Status is `Pending → Complete`.** Small reports finish in well
   under a minute; a data-heavy Monthly Storage report can take a few.
   `Nr. of Rows` shows a number for a populated report and `...` for an
   empty one. `...` is not an error, but don't assert on it either —
   download the file and classify it (§ 3).

## 2. Generating a missing report

Reports are not generated automatically for every month and country — a
country can simply be missing one (e.g. Monthly / LTS / Non-Saleable
present but no RTV Removal). Compare against the settlement (§ 4) as a
magnitude check: a report-sized miss suggests a missing report; a
few-percent residual is expected.

Locate every control by its text or placeholder and read its rect at
click time: the modal renders asynchronously and its layout shifts as
fields appear, so fixed coordinates break. Build JS string literals with
`json.dumps(value)` — a `js()` string is Python and JavaScript at once,
and hand-nested quotes produce a `SyntaxError` that points at the wrong
language.

Three rules the snippets below encode (each cost a wasted round,
2026-12-20):

- **Compute the rect in the same JS scope as the lookup, and return data
  only — never a DOM element.** `js()` evaluates with `returnByValue`;
  an element resolved in one JS call and handed to another comes back
  `undefined`, so the helper printed `NOT FOUND` for a control that was
  on screen. Write `var el=<lookup>;` and measure `el` in the same
  function.
- **Two buttons read `Generate Report`.** The page's top-right one
  **opens** the dialog and can drop the first click, and the dialog
  renders seconds later: poll for `.ant-modal-content` with width > 0,
  re-clicking the page button (checking the modal first) for about 15 s,
  and stop if it never appears — submitting blind makes a row with no
  service month. The **dialog's own** `Generate Report` is the submit:
  click it once (browser-harness Core workflow: a submit counts as done
  the moment you click it) and read the result from the page.
- **An antd select opens on a trusted click** (`click_at_xy` on its
  box; a JS `.click()` on the select did not open it, 2026-12-21). Once
  open, click the option by its exact text **from JS** — the option list
  is a virtual list drawn off-viewport (`-9999, -9999`), so a coordinate
  click can never hit an option. Look through every open popup, not the
  first one, because older closed listboxes stay in the DOM.

```bash
browser-use <<'PY'
import time, json

def centre(lookup):
    """{x, y, onscreen} of `var el=<lookup>` or None. The lookup is a JS
    expression resolved in this same function scope; a zero-size match
    (the month picker's input) is measured on its first ancestor with a
    box."""
    r = js("(function(){var el=%s;"
           "while(el && el.nodeType===1){var b=el.getBoundingClientRect();"
           "  if(b.width && b.height) break; el=el.parentElement;}"
           "if(!el || el.nodeType!==1 || !b) return null;"
           "var x=Math.round(b.x+b.width/2), y=Math.round(b.y+b.height/2);"
           "return {x:x, y:y, onscreen: x>0 && y>0 && x<innerWidth && y<innerHeight};})()" % lookup)
    return r if isinstance(r, dict) else None

def click(lookup, what, tries=3):
    """Trusted-click the located control: scroll it into view when drawn
    off-screen, re-measure, then click_at_xy (antd selects and pickers
    need a trusted click, so there is no JS fallback here)."""
    for _ in range(tries):
        c = centre(lookup)
        if c and not c['onscreen']:
            js("(function(){var el=%s; if(el) el.scrollIntoView({block:'center'});})()" % lookup)
            time.sleep(0.5)
            c = centre(lookup)
        if c and c['onscreen']:
            click_at_xy(c['x'], c['y']); time.sleep(2); return True
        time.sleep(1)
    print(f'NOT FOUND: {what} — {page_info()}')
    return False

def by_placeholder(placeholder):
    """The input, or a leaf label, whose placeholder/text is placeholder."""
    return """([...document.querySelectorAll('input')].find(x=>x.placeholder===%s)
      || [...document.querySelectorAll('div,span')].find(
           x=>x.children.length===0 && (x.textContent||'').trim()===%s))""" % (
        json.dumps(placeholder), json.dumps(placeholder))

def select_by_text(placeholder):
    """The antd select (.ant-select) whose placeholder reads placeholder."""
    return "(%s || {closest:()=>null}).closest('.ant-select')" % by_placeholder(placeholder)

def option(text):
    """An option in ANY open dropdown or month picker, by exact text.
    Older, closed listboxes stay in the DOM, so taking the first popup
    misses. Click it from JS: virtual-list options sit off-viewport."""
    return """(()=>{var want=%s;
      var pops=[...document.querySelectorAll('.ant-select-dropdown:not(.ant-select-dropdown-hidden),'
        + '.ant-picker-dropdown:not(.ant-picker-dropdown-hidden)')];
      for(const p of pops){
        const hit=[...p.querySelectorAll('.ant-select-item-option-content,div,li,span,td')].find(e=>
          e.children.length===0 && (e.textContent||'').trim()===want);
        if(hit) return hit;
      }
      return null;})()""" % json.dumps(text)

def js_click_option(text, what):
    r = js("(function(){var el=%s; if(!el) return 'nf'; el.click(); return 'ok';})()" % option(text))
    if r != 'ok':
        raise SystemExit(f'option not found: {what} — stop')
    time.sleep(2)

def generate_button(in_modal):
    """The page's own Generate Report button (dialog opener), or the
    dialog's own Generate Report (submit)."""
    return """[...document.querySelectorAll('button')].filter(
        x=>/generate report/i.test(x.textContent)).find(x=>
        %s(document.querySelector('.ant-modal-content')?.contains(x)))""" % (
        '' if in_modal else '!')

def modal_open():
    return js("var m=document.querySelector('.ant-modal-content');"
              "return !!(m && m.getBoundingClientRect().width>0)")

# Reload first — a stale modal is the usual cause of "category not found".
goto_url("https://fbn.noon.partners/en-{cc}/fbnreports?project=PRJ{project_id}")
wait_for_load(); time.sleep(5)
activate_tab(current_tab())   # a background tab drops clicks and never opens a dropdown

# Open the dialog with the page button (JS .click()); check the modal
# first, then poll ~3x1 s after each try before clicking the page button
# again.
for _ in range(6):
    if modal_open():
        break
    js("(function(){var el=%s; if(el) el.click();})()" % generate_button(False))
    for _ in range(3):
        time.sleep(1)
        if modal_open():
            break
else:
    raise SystemExit('Generate Report modal never opened — stop')
time.sleep(2)   # let the dialog finish its open animation

click(select_by_text('Select a category'), 'category select')   # .ant-select
js_click_option('Finance', 'Finance')
click(select_by_text('Select a report'), 'report select')       # .ant-select
js_click_option('<Report Name> Report', 'report')   # labels end in "Report": 'Monthly Storage Charge Report'
click(by_placeholder('Select month'), 'month picker')           # .ant-picker, not a select
# The picker opens on the current year. For a month in an earlier year,
# click the picker header's previous-year arrow (« ,
# .ant-picker-header-super-prev-btn) first, then the month cell.
js_click_option('<Mon>', 'month cell')        # 3-letter month, e.g. 'Jun'

val = js("var i=document.querySelector('input[placeholder=\"Select month\"]'); return i ? i.value : '?'")
assert val == "<YYYY-MM>", f"service month did not take: {val}"

# The dialog's own Generate Report is the submit — click ONCE when you
# mean to generate (this script stops at the read-back; add the one
# click(generate_button(True), ...) only in a run meant to generate).
PY
```

If the dialog's submit is not found, locate the button whose text is
`Generate Report` inside `.ant-modal-content` (the dialog content
element the poll above waits for) and click it once; if the dialog never
opened, do not submit.

## 3. Downloading — naming, checking, empty files

`Download` in the Actions column is a real `<button>` that writes the CSV
straight to `$VIBE_STORE_DOWNLOADS/`. No modal, no signed URL.

**The filename carries only the report type** (e.g.
`fbn_finance_monthlystoragechargereport.csv`) — no country, no service
month. Downloading `sa` then `ae` of the same report produces ` (1)`
suffixes and you lose track of which is which, so move and rename each
file before clicking the next Download.

Names to use (lowercase country code; these four stems are what
`scripts/check_fee_rows.py` and the server's monthly-report check
recognise):

```
monthly_storage_<cc>_<YYYY-MM>.csv
longterm_storage_<cc>_<YYYY-MM>.csv
nonsaleable_storage_<cc>_<YYYY-MM>.csv
rtv_removal_<cc>_<YYYY-MM>.csv
```

For a monthly report-download run, declare it first with
`vibe_seller_declare_report_run` (the month it covers, `YYYY-MM`) and put
them in the task workspace under `reports_noon_<MM>_<slug>/`, `<MM>` being
the service month — that is the layout checked at `set_task_result`, for a
declared run and for no other. A run that only wants this month's fee
numbers ad hoc changes nothing about the layout; it just isn't declared.
Copies kept for later analysis go under `store-data/<slug>/fbn/<YYYY-MM>/`.

Two mechanical gotchas:

- **Scroll the row into view first.** `click_at_xy` on a row below the
  viewport silently does nothing. `row.scrollIntoView({block:'center'})`,
  wait, then re-read the button's rect — the coordinates change.
- Match the row by its **Report Code** (`EXP…`), not by report name —
  names repeat across countries and months.

```bash
browser-use <<'PY'
import time
CODE = "EXP..."          # the row's Report Code
r = js("""
var rows=document.querySelectorAll('table tr');
for(var i=0;i<rows.length;i++){
  if(/%s/.test(rows[i].textContent||'')){ rows[i].scrollIntoView({block:'center'}); return 'ok'; }
}
return 'rownf';
""" % CODE)
time.sleep(1.5)
r = js("""
var rows=document.querySelectorAll('table tr');
for(var i=0;i<rows.length;i++){
  if(/%s/.test(rows[i].textContent||'')){
    var b=rows[i].querySelector('button'); var q=b.getBoundingClientRect();
    return {x:Math.round(q.x+q.width/2), y:Math.round(q.y+q.height/2)};
  }
}
return 'rownf';
""" % CODE)
if isinstance(r, dict):
    click_at_xy(r['x'], r['y'])
else:
    print(f'row {CODE} not on screen: {r}')
PY
# then, in the shell, rename the newest file before the next download:
#   mv $VIBE_STORE_DOWNLOADS/fbn_finance_monthlystoragechargereport.csv \
#      reports_noon_06_<slug>/monthly_storage_sa_2026-06.csv
```

### Check each file against its name

The name is your claim, not the file's: click one row too far and a
perfectly named file holds another country's or month's money, which
surfaces only much later as a reconciliation that misses by a few
percent. Every storage report carries its own `country_code` and
`service_month`, so check the file against its name before the next
download (pass the path, the lowercase country and the month):

```bash
# needs pandas — use the project venv's python if bare python3 lacks it
python3 - reports_noon_06_<slug>/monthly_storage_sa_2026-06.csv sa 2026-06 <<'PY'
import pandas as pd, sys
path, want_cc, want_sm = sys.argv[1], sys.argv[2], sys.argv[3]
df = pd.read_csv(path)
if len(df) == 0:
    print(f'{path}: header only — see "An empty file is two different facts"')
else:
    cc = set(df['country_code'].astype(str).str.lower())
    sm = set(df['service_month'].astype(str))
    assert cc == {want_cc}, f'{path}: holds {cc}, expected {want_cc}'
    assert sm == {want_sm}, f'{path}: holds {sm}, expected {want_sm}'
    print(f'{path}: OK {cc} {sm} {len(df)} rows')
PY
```

### An empty file is two different facts — resolve which

A header-only download is not self-explanatory. Run the checker rather
than judging by eye:

```bash
python3 .claude/skills/noon-fbn/scripts/check_fee_rows.py <out-dir> --service-month 2026-07
# exit 1 ⇒ something is unposted or undecidable
```

It splits the two cases by what the report measures:

| Report | Zero rows means |
|---|---|
| `monthly_storage` | **Not published yet.** It bills all held stock, so any inventory produces rows; it is the publication witness for its country and month. Treat as pending. |
| `longterm_storage`, `nonsaleable_storage` | Genuinely zero **if** that country's monthly storage has rows (a small, fast-turning store often has no aged or damaged stock); not published if monthly storage is empty too. |
| `rtv_removal` | **Genuinely zero** — removals are discrete events and a month can have none. Keep the file; it is proof the question was asked. |

Why this is easy to miss:

- The service month is selectable in the picker and the report still
  reaches `Complete` for a month with no data. Selectable ≠ published.
- Retrying does not help: a second generation of an unpublished month
  returns a byte-identical empty file. Report it as pending. Measured
  publication rhythm: on 2026-11-03 the 2026-09 tables existed and
  2026-10 did not; on 2026-12-03 2026-10 existed and 2026-11 did not
  yet; on 2026-12-21 the 2026-11 reports were `Complete`. So a month's
  tables can land after the 3rd of the following month; daily close runs
  in the first days of a month can find last month's service month empty
  and the one before it published. Emptiness is about the service month,
  not the generator — judge by the generated table's rows.

RTV Removal has neither column — bucket it by `currency_code` instead.
The Ad Manager xlsx has no country column at all, so for those the only
check is that SA's and AE's `Spends` totals **differ**; if they match,
the second download overwrote the first.

## 4. Reconciliation — a magnitude check, not an identity

```
Transaction View  balance_transfer."Others including VAT"  for month M
  ~=  SUM(charged_amount) over the four Finance reports
        WHERE service_month = M - 1
      x (1 + VAT)
```

- **VAT**: SA 15%, AE 5%. `charged_amount` in every FBN report is
  **ex-VAT**; the Transaction View column is **VAT-inclusive**. Never
  compare them raw.
- **The one-month offset is real.** The settlement that appears in month
  M's transaction export is service month **M − 1**'s storage. So
  per-SKU storage for analysis month M must be read from the **service
  month M** reports — never from month M's `balance_transfer`.
- **The two sides are not an exact identity** (measured on real
  country-months): they can differ, and per-row rounding does not explain
  it; RTV Removal may not be in the settlement row at all. Do not treat
  "four-table total = settlement row" as an acceptance criterion or
  regenerate reports because it misses by a few percent. What it does
  catch: a report-sized miss means a report for that country/month was
  never generated (§ 2), or the comparison used ex-VAT against incl-VAT,
  or the wrong service month. Report the sum, the settlement line and
  the residual as a magnitude check.

Illustrative shape (round numbers, not live figures):

```
service month M-1, country SA        ex-VAT
  monthly storage                   5,300.00
  long term storage                     0.00
  non-saleable ageing storage         180.00
  RTV removal                         100.00
                                    --------
                                    5,580.00  x 1.15 = 6,417.00
month M Transaction View balance_transfer     = 6,417.00   ✓
```

## 5. Column shapes + join keys

All three **storage** reports share a spine:
`soa_reference_nr, description_en, id_partner, service_month, sku,
pbarcode, year_month, country_code, cost_per_cubic_feet, charged_amount`
plus per-type quantity columns (`average_stock_on_hand` /
`qty_aged_6m` / `qty_aged_0_to_1m` …). `description_en` is the
human-readable fee name — use it as the fee-type label.

**RTV Removal is the odd one out**: it has **no `sku` and no
`country_code`** column. It carries `barcode`, `return_request_nr`,
`shipment_nr`, `return_type` (`saleable` / non-saleable),
`shipped_qty`, `currency_code`, `charged_amount`.

> To attribute RTV removal per SKU, join `rtv.barcode` →
> `storage.pbarcode` → `storage.sku`. The storage reports for the same
> month are the barcode→SKU dictionary; in practice this joins every row.
> Use `currency_code` (not `country_code`) to bucket RTV by country.

### The SKU keyspace trap

Three different keys are in play, and they don't match each other:

| Source | SKU column | Form |
|---|---|---|
| FBN fee reports | `sku` | noon internal, `Z<20 hex>Z-<n>` |
| Ad Manager export | `Sku` | noon internal, parent `Z…Z` **or** variant `Z…Z-<n>` |
| Transaction View | `Partner SKUs` | **the seller's own code**, e.g. `WIDGET-006` |

The Transaction View is the bridge: its **`SKUs`** column is the noon
internal key and **`Partner SKUs`** the seller code, on the same row.
Build the map from the same month's transaction export:

```python
bridge = (txn[['SKUs', 'Partner SKUs']].dropna()
              .astype(str).apply(lambda s: s.str.strip())
              .drop_duplicates())
noon_to_partner = dict(zip(bridge['SKUs'], bridge['Partner SKUs']))
```

Coverage is high but **not** total — a SKU can hold stock (and accrue
storage) while making no sales that month, so it has no transaction row
and no bridge entry. Carry those through as unmapped rather than
dropping them, or the per-SKU total stops matching § 4.

## See also

- `noon-exports` § 2 — the Transaction View export that provides both
  the settlement line to reconcile against and the SKU bridge
- `noon-ads` — per-SKU **ad spend** export, same keyspace trap, same
  rename-on-arrival rule
