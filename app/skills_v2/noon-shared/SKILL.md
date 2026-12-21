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

Pages and DOM below were observed live on 2026-12-21 (SA and AE). When
a page differs, take the controls from the page you are on (see the
`browser-harness` skill's Core workflow) and use the platform's own
official help rather than guessing.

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

1. Open the login page and look at the account it offers:
   ```bash
   browser-use <<'PY'
   new_tab("https://login.noon.partners/en/")
   wait_for_load()
   print(page_info())
   ```
   With a remembered session the page reads **"You're already logged
   in. Continue with this user"** beside the email. After Continue
   (or when no user is remembered) noon moves to the OTP step. The
   login address lives only in this section; other skills and the
   knowledge files point here.

2. Check whether the task prompt includes a **"## Email System"**
   section (the runner injects it when the store has connected
   email accounts). Compare the bound emails to the Noon login
   email shown on screen:
   - **Match** → fetch the OTP yourself via email MCP (Case A).
   - **No email system section**, OR **emails do not match** →
     ask the user (Case B). Mismatched emails mean a different inbox,
     so a code from the bound one would be wrong.

> **The login screen proves nothing about whether the store has a noon
> account.** The "We've sent you an email / Log in with OTP sent to
> <email>" screen appears for any address entered (seen 2026-12-14).
> Before hunting for an OTP, triage in this order (seen 2026-11-03..
> 2026-12-18): the store list's `platforms` → `platforms.noon` in
> `stores/<slug>/metadata.json` → the Ziniao session (welcome landing on
> login = no session) → the bound mailbox (a live noon account gets mail
> from noon). If all four say no noon, report the skip and create no
> empty month folders; do not loop on the mailbox.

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

Pass `?project=PRJ{project_id}` on every portal URL. A link without it
redirects to the same URL with the session's project added, so an
omitted param is not an error; still write it explicitly. The welcome
page's own links may omit it too. `{project_id}` is the numeric project
identifier; the store identifier in a path segment like
`STR{project_id}-N{CC}` reuses the same number with `STR` and the
country suffix.

> ⚠️ **Country is set by more than one mechanism — do not assume one from
> the other.**
>
> - **Path-scoped** (`/en-{cc}/`): FBN. Ad Manager also takes an
>   `en-{cc}` segment, but an `/en-{cc}/home` URL can redirect to
>   `/home?...` with the segment dropped while the page's country flag
>   stays on the market (in the account seen 2026-12-21 one
>   `advertiserCode` covered SA and AE — do not assume it is shared
>   across accounts). **Read the flag before quoting any figure:**
>   `[class*=CountrySwitcher_flagImage]` → `…/flags/<cc>-icon.svg`; the
>   tab links and redirect behaviour are in `noon-ads` § 1.
> - **Sidebar store switcher** (`/en/` portals: My Catalog, Imports,
>   Exports, Sales): the URL is identical for every country, so a page
>   can silently show another market. Read the flag before trusting
>   any data:
>   ```bash
>   browser-use <<'PY'
>   print(js("""var f=document.querySelector('.ns-side-nav__store-flag');
>     return f ? getComputedStyle(f).backgroundImage : 'no switcher';"""))
>   # → url("…/images/flags/<cc>.svg")
>   PY
>   ```
>   To switch, **JS-click** the `.ns-store-list__item` (it is a
>   `<button>`) whose `[class*=item-flag]` background-image ends in the
>   target `<cc>.svg` — entries share store names across countries, so
>   match on the flag, never on the label — then **poll the flag** (the
>   SPA redraws within a few seconds). A coordinate click on the list
>   item can miss (observed 2026-12-14).
> - **Payments (Transaction View / Statements):** the header country
>   switcher is `[class*=CountrySwitcher_flagCircle] img` (src
>   `…/flags/<cc>.svg`), not `.ns-side-nav__store-flag`. The URL param
>   `country_code=<cc>` sets it (observed 2026-12-21).
> - **Vantage:** its own country and account pickers on the landing page,
>   not the sidebar switcher — see `noon-ads` § 9.
> - **Store Dashboard:** the country is the `-N{CC}` path suffix.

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
| Transaction View | `noon-payments.noon.partners/en/transaction-view/` |
| Statements | `noon-payments.noon.partners/en/statements/` |
| Statement of Account | `noon-payments.noon.partners/en/statement-of-account/` |
| Invoices & Credit Notes | `finance.noon.partners/en/invoices-and-creditnotes` |
| Legacy Exports | `noon-payments.noon.partners/en/exports/` |
| Ad Manager | `admanager.noon.partners/en-{cc}/home?mpCode=noon` |
| Campaign Detail | `admanager.noon.partners/en-{cc}/campaign/details/{id}?mpCode=noon` |
| Create Campaign | `admanager.noon.partners/en-{cc}/campaign/start?mpCode=noon` |
| Vantage | `vantage.noon.partners/en/` |

> FBN's inbound pages (My ASN & Storage, Create ASN) live on their own
> host, `fbn-inbound.noon.partners`; the old `fbn.noon.partners/en-{cc}/asn`
> path now redirects to the `fbn-inbound` overview (observed 2026-12-21).
> The rest of FBN (inventory, returns, fees, reports) stays on
> `fbn.noon.partners`.

## 3. My Catalog (read access)

> **Find SKUs with `scripts/bh_noon_catalog.py`**: `NOON_PROJECT=PRJ…
> NOON_COUNTRY=SA QUERY=<sku-prefix>` switches the sidebar store by its
> flag, proves it, walks the catalogue pages and returns each matching
> row's `psku` / `noon_sku` / `code` / detail `url`. The search box does
> not filter, so the helper never uses it.

**URL**: `https://noon-catalog.noon.partners/en/catalog?project=PRJ{project_id}`

The URL accepts `tab=noon`; a noon/supermall/global sub-tab row was not
present on the live page (2026-12-21). The list toolbar carries **Live
Status / Offer Issues / Stock** filters, **All Filters**, **Saved
Views**, **Sort by** and an **Export** button — the URL params below
remain the exact, resumable way to enumerate.

Each row has:
- Product title + Brand
- PSKU (Partner SKU) + SKU (noon ID), copyable
- Price, Sale/Promo badge
- Estimated Fees (FBN + FBP separately)
- Active Net Stock (FBN + FBP, links to inventory)
- Performance (Views, Units Sold, Sales GMV) — a **rolling 7-day**
  window (observed 2026-12-14)
- Seller Status toggle; Live Status — `Live`, `Buy Box Won`, or `View
  Issues` (not live; open the offer page for the cause, commonly no
  stock + an empty final price)

Click the product title anchor to open the edit page (see
`noon-listing` skill).

> **A `-` in a Price / Stock / Performance cell is "not rendered", not
> "no price / no stock"** (observed 2026-12-14 and 2026-12-21: a Live,
> Buy-Box-Won row can show `-`, and the Offer tab's **Final Price** reads
> `- | Error` / "Something went wrong! Retry" with no price inputs on the
> same row — sometimes the inputs (`new_price`, `new_sale_price`) do
> render with values). Never conclude a price or stock of zero from a
> `-` on either page; retry/reload, and otherwise take the value from a
> row or Offer tab that did render — or say it could not be read.
>
> **Dedupe a catalogue read by each row's `SKU:` (`<product-id>-<n>`),
> not by the URL or the path product id**: a family's variants share the
> path product id (`/catalog/{product-id}/…`) but each variant has its
> own `code=` (verified 2026-12-21).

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
tab, `Showing` or a count for a listing. A single fixed
`time.sleep(n)` is a guess; the marker is evidence.

### Enumerate a subset via URL params, not the search box

The list page's filters and pagination are **URL state**. Set them in
the URL and read the rows; that is exact, resumable, and avoids the
search box entirely:

```
…/en/catalog?project=PRJ{project_id}&tab=noon&live_status=false&page=1
```

| Param | Values | Notes |
|---|---|---|
| `tab` | `noon` (others were not offered on the live page) | marketplace, not country |
| `live_status` | `false` / `true` | `false` = Not Live only |
| `page` | 1-based | 20 rows/page |

The footer reads **`Showing 1 to 20 of N entries`**, so pages =
⌈N/20⌉; read N there. **Anchor `href`s carry the `code=` param you
need** for each row's detail page — collect `(PSKU, href)` while you
page rather than reconstructing URLs later.

> **One page per `browser-use` invocation.** The store wrapper kills any
> single invocation at **120 s** and counts it as a wedge strike (see
> browser-harness § "Budget each invocation"). A render poll can burn
> ~45 s on one page, so three pages in one heredoc overruns the limit and
> gets read as a broken browser. Loop pages in the **shell**, one
> invocation each, appending to a file.

> **The `Search for SKU here...` box did not filter** (typed a PSKU
> prefix + Enter; the list still showed the full catalogue, first page
> unchanged — observed 2026-12-21). Do not use it to decide a SKU is
> listed or not; enumerate
> by URL (`live_status=false` + `page=N`) or use `bh_noon_catalog.py`.
> A row's badge can also sit off-screen; take the set from the URL
> state, not from what one screen shows.

For ad-tuning audits, this catalog read is the prerequisite step
that establishes "what the SKU actually is" before reading any
campaign — see `noon-ads/references/ads-tuning.md`.

## 4. Common Modals

### Save Changes Warning

When leaving a page with unsaved changes:
> "Do you want to save the changes you made to this page?"
> [Discard Changes] [Save Changes]

Click **Save Changes** unless you mean to revert.

### Tour Modal

First-time visits and `Start Tour` buttons (payments pages) can open a
guided tour. Dismiss it ("Skip", close).

### Passkey Prompt (After Login)

Dismiss with "Maybe Later".

### Complete Your Profile (After Login)

An account missing a detail (e.g. a phone number) can land on
"Complete your profile". Skip it with **Not now**; never fill in the
user's details.

## 5. Button Clicking Patterns

### JS Click for Off-Screen Buttons

Listing wizard "Next"/"Create" buttons are often outside viewport.
Enumerate the buttons first (a JS click works even off-screen — no
scroll needed):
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

### Ant-Design selects and the left sidebar

- An antd select opens on a **trusted click** (`click_at_xy` on its box);
  a JS `.click()` on the select did not open it (observed 2026-12-21).
  Once open, pick an option by its exact text and JS-click it (options
  render as a virtual list, sometimes off-viewport).
- The left navigation (`.ns-side-nav`) is part of the page DOM, not the
  cross-origin `toolbar.noon.partners` iframe. Items are
  `.ns-side-nav__item` with a `.ns-side-nav__item-label`; many carry an
  anchor `.ns-side-nav__item-link` whose `href` is the real path (the
  payments sidebar's empty anchors are why `/soa` etc. 404 — read the
  `href`, or use the table in § 2). Prefer a direct URL; the
  `toolbar.noon.partners` iframe is a top overlay (on Ad Manager see
  `noon-ads` § 1).

## 6. Tips (general)

- **Always use direct URLs** for known pages (faster, more reliable).
- **Login OTP — prefer email MCP over asking the user.** If the
  store has a bound email account matching the Noon login email,
  fetch the OTP yourself (Case A). Only ask when no binding applies.
- **Project ID**: write `?project=PRJ{project_id}`; a missing one is
  filled in by redirect.
- **Country switching varies by page** — § 2's callout lists the
  mechanism and what to read on each.
- **Save changes before navigating** — § 4's warning-modal rule.
- **`fill_input(sel, text)` vs `type_text(text)`.** `fill_input`
  targets an element by CSS selector and sets its value; `type_text`
  types into whatever is currently focused. They are not
  interchangeable — pick `fill_input` when you have a selector, and
  `type_text` (usually after a click/focus) when you don't — except
  non-Latin text (Arabic), where `fill_input`'s per-character key
  events cannot map the glyphs and `type_text` is the working call
  (see `noon-listing` click-wizard § 3).
- **`AskUserQuestion` needs 2+ options** — § 1's handoff shows the
  shape.
- **Captures → your task directory (CWD).** Per-run live data stays in the task
  directory, never under `knowledge/`.

## See also

- `noon-listing` — create / edit SKUs (price, stock, content)
- `noon-fbn` — FBN/ASN, inventory, barcode print
- `noon-exports` — Sales report, Transaction View, Catalog Exports
- `noon-ads` — Ad Manager (campaigns, tuning, keyword research, negatives)
