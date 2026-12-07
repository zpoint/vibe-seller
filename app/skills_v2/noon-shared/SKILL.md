---
name: noon-shared
description: "Common noon Seller Center mechanics — login (OTP auto-fetch), page-structure URL map, My Catalog read access, common modals, button-click patterns, project-ID discovery. Prerequisite: every other noon-* skill (noon-listing, noon-fbn, noon-exports, noon-ads) expects this loaded for auth and shared UI patterns."
---

# Noon — Shared (login, navigation, common patterns)

This skill covers what every noon Seller Center task needs:
authentication, the page-structure URL map, My Catalog read access,
and shared UI patterns (modals, button clicks). Operation-specific
skills (`noon-listing`, `noon-fbn`, `noon-exports`, `noon-ads`)
load this first.

## 1. Login — Auto-fetch OTP When Email Is Bound

Noon uses **email OTP only** (no password). Decide first how the OTP
will be retrieved: when an email integration can fetch it, the user
doesn't need to be involved.

> **Run `scripts/bh_noon_signin.py` instead of driving the page.** Call
> it once without `OTP` (it clicks "Continue with this user" and returns
> `sent_at`), read the newest code received after `sent_at` (Case A
> below), then call it again with `OTP=<code>` -- no "Try again" in
> between. Hand-driven, this login cost 20-25 calls per run. The steps
> below are what it does, and the fallback when it reports a problem.

### Decision flow

1. Open the login page and look at the email it's about to send OTP to:
   ```bash
   browser-use <<'PY'
   new_tab("https://login.noon.partners/en/")
   wait_for_load()
   print(page_info())    # find the email on the "We've sent..." screen
                         # OR the prefilled channelIdentifier
   PY
   ```
   Ziniao often auto-fills or remembers a session. The page shows
   `Log in with OTP sent to <email>`.

2. Check whether the task prompt includes a **"## Email System"**
   section (the runner injects it when the store has connected
   email accounts). Compare the bound emails to the Noon login
   email shown on screen:
   - **Match** → fetch the OTP yourself via email MCP (Case A).
   - **No email system section**, OR **emails do not match** →
     ask the user (Case B). Mismatched emails mean a different inbox,
     so a code from the bound one would be wrong.

### Case A — Auto-fetch OTP via email MCP (preferred)

This works when the bound email address equals the Noon login
email. One round trip, no user prompt:

```python
# 1. Trigger immediate IMAP poll (don't wait 5 min for auto-sync):
vibe_seller_sync_email_now(account_email='<bound-email>')

# 2. Get the per-account DB path — COPY the exact db_path string it
#    returns rather than building the path from the account id:
vibe_seller_email_info(store_id='<store-id>')
# Returns: { accounts: [{ email, db_path, ... }] }
```

> **Copy the `db_path` string verbatim from `email_info`** rather than
> building it from the account id. `sqlite3 <bad-path>` doesn't error on
> a missing file — it creates an empty DB and returns zero rows — so a
> one-character typo looks exactly like "no OTP email arrived".

Then read the **latest** Noon OTP email — the one that arrived *after*
you clicked to send the code (noon issues a fresh code on every send /
"Try again", and older codes are already invalid). The body is HTML —
the 6-digit code sits on its own line inside a styled `<div>`. Extract
it from `body_html` (not `body_text`), newest first by `received_epoch`:

```bash
sqlite3 "<db_path-from-email_info>" "SELECT body_html FROM emails \
  WHERE sender LIKE '%verify@noon.com%' \
    AND subject='Verify your email' \
  ORDER BY received_epoch DESC LIMIT 1" \
| python3 -c "
import sys, re
html = sys.stdin.read()
# The OTP is a standalone 6-digit number inside a styled div.
# Reject repeated digits (000000, 333333 etc. — those are hex colors).
for m in re.findall(r'>\s*(\d{6})\s*<', html):
    if len(set(m)) > 1:
        print(m); break
"
```

If this prints nothing, the DB path is wrong or the sync hasn't landed
— re-run `email_info` (copy the path), re-run `sync_email_now`, and
retry. Six-digit numbers grepped out of other files or dumps are ids and
timestamps, not the OTP.

Then fill it and continue:
```bash
browser-use <<'PY'
fill_input("input[name='otp']", "<code>")   # OTP field (adjust selector to the live input)
js("document.querySelector('button[type=submit]').click()")   # Continue
wait_for_load()
print(page_info())
# dismiss passkey prompt (button has no stable id; match by text):
js("Array.from(document.querySelectorAll('button')).find(b=>/maybe later/i.test(b.textContent))?.click()")
PY
```

> **The programmatic fill works** — noon's OTP input is not anti-bot
> protected. The native `HTMLInputElement.value` setter + `input`/`change`
> events (what `fill_input` does) enable Continue and submit the form; a
> correct, fresh code logs you in.

> **`Invalid OTP` (with a `Trace ID`) means the code is wrong or stale**,
> not that the input was blocked — the server validated your submission.
> The usual causes: an empty DB from a hand-typed `db_path`, a stale code
> from an earlier send instead of the newest email, or a 6-digit number
> taken from a non-email file. Fix the retrieval and re-fill.

> **Only escalate to Case B if a verified-fresh, correct code is rejected
> repeatedly** (re-fetched from the right DB, newest email, entered
> exactly) **or** the account genuinely can't receive mail. A scheduled
> unattended run has no human to type the OTP, so a real
> can't-retrieve-the-code situation must surface as an explicit
> "noon needs re-login" escalation, not a silent partial report. Once a
> login succeeds, the Ziniao session cookie persists across later tasks.

### Case B — Ask the user (only when Case A doesn't apply)

Trigger the OTP, then ask via `AskUserQuestion` (which requires
**2+ options**, not 1 — a single-option call fails validation):

```
AskUserQuestion(questions=[{
  "question": "I've triggered the Noon OTP email to <email>. Please enter the 6-digit code in the browser, then tell me when you're ready.",
  "header": "OTP",
  "options": [
    {"label": "Entered, continue", "description": "I typed the OTP"},
    {"label": "Didn't arrive",     "description": "Resend or switch account"}
  ],
  "multiSelect": false
}])
```

If the user can't receive the OTP, stop and report it; guessing or
re-sending only invalidates more codes.

### After login — discover `{project_id}` from the URL

```bash
browser-use <<'PY'
# dismiss passkey prompt (match by text — no stable id)
js("Array.from(document.querySelectorAll('button')).find(b=>/maybe later/i.test(b.textContent))?.click()")
wait_for_load()
print(page_info())    # URL now carries ?project=PRJ{project_id}
PY
# Redirects to welcome.noon.partners/... with project=PRJ{project_id}
```

When the store profile (`stores/<slug>/STORE.md`) lacks the project id,
read it from the post-login URL rather than asking the user — the welcome / store-home page always carries
`?project=PRJ{project_id}` (e.g. `NNNNNN`). Capture it once, then
reuse for the rest of the task. A project's countries share the same
numeric project ID; only the URL country suffix (`/en-<cc>/`) differs.

Signing in does not prove the account sells on noon. If every data page
comes back empty (no transactions, Ad Manager on its onboarding page, no
FBN reports), check before calling it a failed download: the store page
(`noon-store.noon.partners`) says "You don't have any noon store on this
project" for an account with no seller store, and the Finance overview
(`finance.noon.partners/en/?project=PRJ{project_id}`) says "No Valid
Legal Entities Found" when no legal entity is registered — then the
invoice exports offer no legal entity or year to pick. Report either as
the account's state; there is nothing to download.

Optionally persist what you learned back to the store profile. Read
`stores/<slug>/metadata.json` first and keep every key it already has:
merge in `platform_countries.noon` and `noon_project_id`, then write the
whole file back (writing only the new keys would erase the rest):

```
vibe_seller_write_workspace_file(
  path="stores/<slug>/metadata.json",
  content='<the merged JSON>'
)
```

## 2. Page Structure Cheat Sheet

Most post-login URLs require `?project=PRJ{project_id}` (the login
and welcome pages are the only exceptions). `{project_id}` is the
numeric project identifier. The store identifier in path segments
like `STR{project_id}-N{CC}` reuses the same numeric value with
`STR` prefix and country suffix. Direct URL navigation works for
most pages; sidebar only for Support/Help.

> ⚠️ **Two different country mechanisms — do not assume one from the
> other.** Portals whose path carries `/en-{cc}/` (Ad Manager, FBN) are
> country-scoped **by URL**: navigate and you are in that country.
> Portals whose path is only `/en/` (**My Catalog, Imports, Exports,
> Sales, Transaction View, Vantage**) are scoped by a **sidebar store
> switcher** that persists across sessions — the URL is identical for
> every country, so a page can silently show a DIFFERENT market than the
> one you were just working in.
>
> **Read the flag before trusting any `/en/` page**, and say which
> country the data is from when you report it:
> ```bash
> browser-use <<'PY'
> print(js("""var f=document.querySelector('.ns-side-nav__store-flag');
>   return f ? getComputedStyle(f).backgroundImage : 'no switcher';"""))
> # → url("…/images/flags/<cc>.svg")
> PY
> ```
> To switch, click the `.ns-store-list__item` whose `[class*=item-flag]`
> background-image ends in the target `<cc>.svg` — the entries can share
> an identical store name across countries, so match on the flag, never
> on the label.
>
> Nothing in the URL, the page title or the project id reveals a
> mismatch — only the flag does.

| Page | URL |
|------|-----|
| Create listing | `noon-catalog.noon.partners/en/catalog/create` |
| Edit listing | `noon-catalog.noon.partners/en/catalog/{sku}/d?code={code}&offerTab=noon` |
| My Catalog | `noon-catalog.noon.partners/en/catalog` |
| Catalog Imports | `noon-catalog.noon.partners/en/imports` |
| Catalog Exports | `noon-catalog.noon.partners/en/exports` |
| FBN My ASN & Storage | `fbn-inbound.noon.partners/en-{cc}` |
| FBN Create ASN | `fbn-inbound.noon.partners/en-{cc}/asn/create` |
| FBN My Inventory | `fbn.noon.partners/en-{cc}/inventory` |
| FBN My Returns (RTV) | `fbn.noon.partners/en-{cc}/rtv/requests` |
| FBN Fees & Disputes | `fbn.noon.partners/en-{cc}/fees` |
| FBN Reports | `fbn.noon.partners/en-{cc}/fbnreports` |
| Sales | `reports.noon.partners/en/sales/` |
| Transaction View | `noon-payments.noon.partners/en/transaction-view` |
| Ad Manager | `admanager.noon.partners/en-{cc}/home?mpCode=noon` |
| Campaign Detail | `admanager.noon.partners/en-{cc}/campaign/details/{id}?mpCode=noon` |
| Create Campaign | `admanager.noon.partners/en-{cc}/campaign/start?mpCode=noon` |
| Vantage | `vantage.noon.partners/en/` |

> FBN's inbound pages (My ASN & Storage, Create ASN) live on their own host,
> `fbn-inbound.noon.partners`; the old `fbn.noon.partners/en-{cc}/asn` path
> no longer loads. The rest of FBN (inventory, returns, fees, reports) stays
> on `fbn.noon.partners`.

## 3. My Catalog (read access)

> **Find SKUs with `scripts/bh_noon_catalog.py`**: `NOON_PROJECT=PRJ…
> NOON_COUNTRY=SA QUERY=<sku-prefix>` switches the sidebar store by its
> flag, proves it, walks the catalogue pages and returns each matching
> row's `psku` / `noon_sku` / `code` / detail `url`. The search box did
> not filter at all in live runs, so the helper never uses it.

**URL**: `https://noon-catalog.noon.partners/en/catalog?project=PRJ{project_id}`

Tabs: `noon` (default), `supermall`, `global`. The list toolbar carries
**Live Status / Offer Issues / Stock** filters, **Saved Views**, a **Sort
by** control and an **Export** button — the URL params below remain the
exact, resumable way to enumerate.

Each row has:
- Product title + Brand
- PSKU (Partner SKU) + SKU (noon ID), copyable
- Price, Sale/Promo badge
- Estimated Fees (FBN + FBP separately)
- Active Net Stock (FBN + FBP, links to inventory)
- Performance (Views, Units Sold, Sales)
- Seller Status toggle
- Live Status + "View Issues" link

Click the product title anchor to open the edit page (see
`noon-listing` skill).

### `wait_for_load()` is not enough — poll until the rows render

noon's portal is a React/Next app that reaches `readyState:'interactive'`
with `document.body.innerText === ''` and paints seconds later. Right
after `wait_for_load()` you will read an **empty page**: `js(...)` returns
`''`, a row count returns `0`, and a `print()` of it makes the heredoc
emit *nothing at all* (`Bash completed with no output`). None of that
means "no results" — it means "not painted yet". Concluding `0 items`
from it is a silent wrong answer.

Always poll for a content marker before reading anything:

```bash
browser-use <<'PY'
import time
new_tab("https://noon-catalog.noon.partners/en/catalog?project=PRJ{pid}&tab=noon")
wait_for_load()
t = ""
for _ in range(15):                     # ~45 s worst case
    t = js("return document.body.innerText") or ""
    if "PSKU" in t:                     # the marker for THIS page
        break
    time.sleep(3)
else:
    raise SystemExit("catalog never rendered — do not treat as empty")
print(len(t))
PY
```

Pick the marker per page: `PSKU` on My Catalog, `Barcode` on the Offer
tab, `Total`/`items` for a count. A single fixed `time.sleep(n)` is a
guess; the marker is evidence.

### Enumerate a subset via URL params, not the search box

The list page's filters and pagination are **URL state**. Set them in
the URL and read the rows; that is exact, resumable, and avoids the
search box entirely:

```
…/en/catalog?project=PRJ{project_id}&tab=noon&live_status=false&page=1
```

| Param | Values | Notes |
|---|---|---|
| `tab` | `noon` / `supermall` / `global` | marketplace, not country |
| `live_status` | `false` / `true` | `false` = Not Live only |
| `page` | 1-based | 20 rows/page; the header reads `N items`, so pages = ⌈N/20⌉ |

Read `N items` first, then walk `page=1…⌈N/20⌉`. **Anchor `href`s carry
the `code=` param you need** for each row's detail page — collect
`(PSKU, href)` while you page rather than reconstructing URLs later.

> **One page per `browser-use` invocation.** The store wrapper kills any
> single invocation at **120 s** and counts it as a wedge strike (see
> browser-harness § "Budget every invocation"). A render poll can burn
> ~45 s on one page, so three pages in one heredoc overruns the limit and
> gets read as a broken browser. Loop pages in the **shell**, one
> invocation each, appending to a file.

> **Do not decide "Not Live" by reading a per-row badge after a search.**
> The `Search for SKU here…` box is a *substring* filter whose result set
> is easy to misread: it silently keeps the previous term when refilled
> (`fill_input` appends — clear via the ✕ first), a partial term matches
> a different family than you intended, and a row whose badge is
> off-screen reads as absent. Deciding a set is "all Live" from that view
> and skipping it produces a **silent under-fill** — the failure looks
> like success. Take the set from `live_status=false` and treat that as
> authoritative; use the search box only to jump to one known SKU.

For ad-tuning audits, this catalog read is the prerequisite step
that establishes "what the SKU actually is" before reading any
campaign — see `noon-ads/references/ads-tuning.md`.

## 4. Common Modals

### Save Changes Warning

When leaving a page with unsaved changes:
> "Do you want to save the changes you made to this page?"
> [Discard Changes] [Save Changes]

Click **Save Changes** unless you mean to revert.

### Penalty Warning (ASN)

Before reserving FBN quota — see `noon-fbn` skill. Click **Cancel**
to exit without commitment.

### Tour Modal

First-time visits show tours. Dismiss with "Skip for now".

### Hotjar Survey

NPS survey at bottom-right. Dismiss with `aria-label="Hide survey"`.

### Passkey Prompt (After Login)

Dismiss with "Maybe Later".

### Complete Your Profile (After Login)

An account missing a detail (e.g. a phone number) can land on
"Complete your profile". Skip it with **Not now**; never fill in the
user's details.

## 5. Button Clicking Patterns

### JS Click for Off-Screen Buttons

Listing wizard "Next" buttons are often outside viewport. Enumerate
the buttons first (a JS click works even off-screen — no scroll needed):
```bash
browser-use <<'PY'
# list every button with its index, label, and disabled state
print(js("""
  return Array.from(document.querySelectorAll('button')).map(
    (b,i) => i + ':' + b.textContent.trim().substring(0,30) + ':d=' + b.disabled
  ).join(' | ');
"""))
PY
# Find the right index, then click it deterministically:
browser-use <<'PY'
js("document.querySelectorAll('button')[0].click()")
PY
```

### Iframe Sidebar Clicks

Toolbar iframe is cross-origin; read the parent category button's
bounding box, then click below it at an estimated offset:
```bash
browser-use <<'PY'
# expand the category, then read its bounding box
js("document.querySelector('<category-css>').click()")
box = js("var r=document.querySelector('<category-css>').getBoundingClientRect(); return {x:r.x, y:r.y, width:r.width, height:r.height};")
print(box)
# Sub-items are ~24-30px tall below, indented ~35px from left
click_at_xy(box['x'] + 35, box['y'] + 50)   # first sub-item
PY
```

## 6. Tips (general)

- **Always use direct URLs** for known pages (faster, more reliable).
- **Login OTP — prefer email MCP over asking the user.** If the
  store has a bound email account matching the Noon login email,
  fetch the OTP yourself (Case A). Only ask when no binding applies.
- **Project ID is required** in the URL: `?project=PRJ{project_id}`.
- **Country switching varies by page** — portals whose path carries
  `/en-{cc}/` (Ad Manager, FBN) are country-scoped by URL; the `/en/`
  portals (Catalog, Sales, Transaction View, Vantage) are scoped by the
  sidebar store switcher — read the flag (§ 2).
- **Save changes before navigating** — warning modal can silently
  lose data if you click Discard.
- **`fill_input(sel, text)` vs `type_text(text)`.** `fill_input`
  targets an element by CSS selector and sets its value; `type_text`
  types into whatever is currently focused. They are not
  interchangeable — pick `fill_input` when you have a selector, and
  `type_text` (usually after a click/focus) when you don't.
- **`AskUserQuestion` needs 2+ options** — a single-option call
  fails schema validation; always give at least a confirm and a
  "didn't work" option.
- **Captures → your task directory (CWD).** Per-run live data stays in the task
  directory, never under `knowledge/`.

## See also

- `noon-listing` — create / edit SKUs (price, stock, content)
- `noon-fbn` — FBN/ASN, inventory, barcode print
- `noon-exports` — Sales report, Transaction View, Catalog Exports
- `noon-ads` — Ad Manager (campaigns, tuning, keyword research, negatives)
