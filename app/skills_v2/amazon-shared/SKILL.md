---
name: amazon-shared
description: "Common Amazon Seller Central / advertising-console mechanics — marketplace domains and account switching; version-aware navigation (New Seller Central 'NGS' vs classic, navigate by direct URL); sign-in with what the store's browser already provides (existing session, autofill, or a drawn OTP/passkey panel), else the user completes the step in the store's browser window — with a Ziniao worked example; ad-console vs seller-central account caveat; capture rule; Seller Central support cases (Case Lobby) and Account Health / regulatory compliance page mechanics. Prerequisite: every other amazon-* skill (amazon-ads, amazon-reports, amazon-invoice, amazon-listing, …) expects this loaded for cross-cutting auth and navigation."
---

# Amazon — Shared (auth, navigation, common patterns)

What every Seller Central or advertising-console task needs: where each
marketplace lives, how to sign in, how to move between marketplaces, how
to navigate on both UI generations, and where captured data goes.
Operation-specific skills (`amazon-ads`, `amazon-reports`,
`amazon-invoice`, `amazon-listing`, …) load this first.

All browser work goes through the store's `browser-use` wrapper, in the
main session. The wrapper is the only entry point that talks to the
store's own browser; a bare binary would attach to the user's local
Chrome, which must never be touched.

## 1. Marketplaces and accounts

Seller Central is per-country; page paths are usually identical across
countries. The per-country base URLs and the common path table live in
`knowledge/project/common/amazon-sites.md` — look the country up there
rather than guessing a domain (`sellercentral.amazon.com.sa` does not
exist). The advertising console follows `advertising.amazon.<tld>`.

**Unified multi-marketplace accounts** hold several marketplaces under
one seller id. Their inventories differ (often 10–20% of ASINs are listed
on one marketplace only), and so do some listing-status enums — read the
live dropdown rather than assuming. Custom Reports' All-Listings TSV
follows the marketplace the domain is pinned to (§4a-bis), so keep each
country's file apart; Stranded Inventory is a single pool. When you
talk about a listing, name its marketplace; "inventory for store X" is
ambiguous.

**To reach another marketplace, switch the account — do not open that
marketplace's domain and sign in.** Opening
`sellercentral.amazon.<other-tld>` directly lands on a fresh `/ap/signin`
pre-filled with the *current* marketplace's email. It looks like a
separate account you lack credentials for, and signing in there would
authenticate the wrong account. Use the account switcher (§4a-bis)
instead, then confirm the switch changed the data, not just the chrome:
report pages cache aggressively, so compare something content-bearing
(the newest report row's date, a row count) before trusting a second
export. A store's notes may map one email per platform and so imply
separate accounts where one unified account holds several — check the
switcher before concluding a marketplace is unreachable.

This rule is about Seller Central. On the advertising console each
marketplace is its own ad account, and opening
`advertising.amazon.<other-tld>` and signing in there (§2) lands on that
country's ads account — no Seller Central switch needed. Confirm the
country on the console's own `Sponsored ads, <Country>` chip
(`amazon-ads` `mechanics.md` § 3).

## 2. Sign-in

The first page load in a session usually redirects through `/ap/signin`
even when a previous session is still good. The flow is multi-step
(email → Continue → password → optional challenges). **Use whatever the
store's browser already provides**: an existing session, browser
autofill, or a panel the browser draws for OTP / passkey. After each
submit, re-read the page (`location.href`). **If a step needs something
the browser doesn't hold, or a click or submit doesn't advance the page
twice, stop retrying and ask the user** (with `AskUserQuestion`) **to
complete that step in the store's browser window**, then continue. Never
type, read out, or look elsewhere for a credential yourself (see the
browser-failure rules).

**On Amazon's sign-in / OTP submit (`/ap/signin` and `/ap/mfa`), a click
can silently no-op** (seen 2026-12-14): the page stays put, the filled
field still holds its value, and nothing says the click failed. When a
submit does not move the page, do what a human's Enter key does — press
Enter inside the password field, and inside the OTP field — or submit
the form (`form.requestSubmit()`). Re-read `location.href` after each
step rather than trusting the click. (On the 2026-12-21 run below a JS
click on `#signInSubmit` did advance; Enter in the OTP field advanced
too.) This exception is for Amazon's sign-in form only; elsewhere a
submit counts as done on the first click (browser-harness § Core
workflow).

`page_info()` does not show auto-filled values, so fields look empty even
when filled. Check with
`js("return document.querySelector('#ap_password')?.value ? 'filled':'empty'")`
(the `?.` keeps it safe on steps where the field is absent).

**The challenge loop.** Amazon's risk control decides which challenges
appear — password, OTP, passkey, or a combination — and it varies run to
run (a passkey can be followed by OTP; a trusted session skips both). So
don't hard-code an order: after each submit, re-read the page and
resolve whatever is shown, until the URL reaches `/home` or
`/amazonsell/business`. Use what the browser provides; when it provides
nothing for a required step, or a click/submit doesn't advance the page
twice, ask the user to complete that step in the store's browser window
(above).

### How this looks on Ziniao (worked example)

On a Ziniao (紫鸟) store the browser auto-fills the password, serves the
OTP through its `紫鸟验证码服务` panel and hosts the passkey behind its
`已托管账号Passkey` overlay (Ziniao panels, §2a). On another anti-detect
browser a similar panel may appear; Chrome may autofill a saved
password; if nothing does, ask the user.

Observed live 2026-12-21 on a Ziniao store (password + authenticator-app
2FA; session re-challenged from a sensitive settings page):

- `/ap/signin` opened directly at the password step with the account
  preset (`切换账户` offered, no email step); `navigator.webdriver` was
  `false` and `#ap_password` was already auto-filled.
- A JS click on `#signInSubmit` advanced to `/ap/mfa`.
- On `/ap/mfa` the Ziniao `紫鸟验证码服务` native panel appeared over the
  page (green check, code retrieved) and the OTP field was already
  filled; pressing Enter in the OTP field advanced.
- A sensitive target then showed Amazon's login-and-security checkup
  page (`/ap/cnep`, 「登录与安全 安全检查」) — its `完成` / Done link goes
  to `/home`; it is not a setting to change.
- No passkey link or `已托管账号Passkey` overlay appeared on this run
  (that account has no passkey registered).

Run the helper first — one call walks the DOM part of the loop:

```bash
SC_HOST=sellercentral.amazon.<tld> browser-use < .claude/skills/amazon-shared/scripts/bh_signin.py
```

It presses Continue, submits the password Ziniao filled, waits for
Ziniao's OTP on `/ap/mfa` and submits it, and returns `ok: true` once the
page leaves `/ap/`. When it returns `needs`, continue from the matching
section: `passkey` → §2c, `broken_env` → `navigator.webdriver` is `true`
(below), `stuck` / `human` → read its screenshot and resolve the
challenge shown, asking the user to complete it in the store's browser
window if nothing fills it. Bulk pages (upload, upload status) want a
sign-in from the last few minutes, so a session can lapse while you wait
for a batch; when a listing helper reports `signed_out`, run this and
then re-run that helper.

The manual steps, for what the helper hands back:

```bash
browser-use <<'PY'
new_tab("https://sellercentral.amazon.<tld>/home")
wait_for_load()
# Email step: pre-filled by browser autofill. Continue is not always
# #continue — if a JS click does nothing, coordinate-click it.
js("var c=document.querySelector('#continue,input#continue'); if(c) c.click();")
wait_for_load()
# Password step: if #ap_password is filled, submit with Enter in the
# field / the form's requestSubmit(); a click can silently no-op.
js("var f=document.querySelector('#ap_password')?.form; if(f) f.requestSubmit();")
wait_for_load()
print(page_info())
PY
```

If a field is empty, ask the user to complete that step in the store's
browser window instead of typing.

**The broken-environment check** is `js("return navigator.webdriver")`:
an anti-detect browser (Ziniao and the like) reports `false`. If it
returns `true` — `bh_signin.py`'s `broken_env` — the browser itself is
broken: say so and stop; asking for a password or hand-typing your way
in would not help there. **A missing Ziniao panel is not, by itself, a
broken environment**: when nothing auto-fills and `navigator.webdriver`
is not `true`, ask the user to complete the step.

### 2a. Ziniao panels are not in the page's reachable DOM

The OTP service (`紫鸟验证码服务`) and the hosted-passkey picker
(`已托管账号Passkey`) are drawn by Ziniao, not by Amazon's page, so
`querySelector` cannot find them and a JS `.click()` on page elements
does nothing to them. The passkey picker is a **closed** shadow root on
a `<div>` under `<body>`: invisible to `querySelector` and to walks over
open `shadowRoot`s, but present in
`cdp("DOM.getDocument", depth=-1, pierce=True)`, which also gives the
button's exact box (§2c). A panel you cannot find that way, drive by
sight: `capture_screenshot(path)` → read the button's position →
`click_at_xy(x, y)`.

### 2b. OTP / 2FA

On `/ap/mfa` Ziniao fetches and fills the code (its panel shows
`验证码获取成功`). Submit by pressing Enter inside the OTP field or with
the enclosing form's `requestSubmit()`; `#auth-signin-button` (not the
password page's `#signInSubmit`) is the fallback — coordinate-click it
if a JS click does not move the page, then re-read `location.href`.

### 2c. Passkey

On accounts where Amazon offers or forces a passkey, the passkey is
hosted by Ziniao, not by the OS, so there is no Touch ID / Windows Hello
dialog and login stays automatable. Observed live 2026-12-23 on a
Brand Registry sign-in (`brandregistry.amazon.<tld>/ap/signin`, the same
`/ap/` flow): the password field stayed empty and Ziniao's
`已托管账号Passkey` picker was already showing.

Do all of it in **one** heredoc, right after the link click — that is
how it signed in; split across calls it did not:

1. Start Amazon's passkey request: JS-click **"Sign in with a passkey"**
   (`#auth-signin-via-passkey-btn` on that page — a `<span>`, not a
   link).
2. Find `使用该Passkey登录` in Ziniao's closed shadow root with
   `DOM.getDocument(pierce=True)` and take its centre from
   `DOM.getBoxModel` — no reading coordinates off a screenshot.
3. Click it with a full mouse sequence: move, press, release.
   `click_at_xy()` (press + release only) left the page on `/ap/signin`;
   move → press → release signed in. `mousePressed` can outlast the 5 s
   IPC default, so pass `_response_timeout=30`.

```python
js("var e=document.querySelector('#auth-signin-via-passkey-btn,a[href*=passkey]'); if(e) e.click();")
wait(2)


def _passkey_button(n):
    if n.get("nodeType") == 3 and "使用该Passkey登录" in (n.get("nodeValue") or ""):
        return n["parentId"]
    for k in (n.get("children") or []) + (n.get("shadowRoots") or []):
        hit = _passkey_button(k)
        if hit:
            return hit


btn = _passkey_button(cdp("DOM.getDocument", depth=-1, pierce=True)["root"])
q = cdp("DOM.getBoxModel", nodeId=btn)["model"]["content"]
x, y = (q[0] + q[2]) / 2, (q[1] + q[5]) / 2
for kind, kw in (("mouseMoved", {"button": "none"}),
                 ("mousePressed", {"button": "left", "buttons": 1, "clickCount": 1}),
                 ("mouseReleased", {"button": "left", "buttons": 0, "clickCount": 1})):
    cdp("Input.dispatchMouseEvent", _response_timeout=30, type=kind, x=x, y=y, **kw)
wait_for_load()
print(js("location.href"))
```

4. Continue the challenge loop — this often routes on to OTP (§2b).
   Right after the click the page is mid-navigation and `page_info()`
   can raise (`document.documentElement` is null); wait for the load,
   then read `location.href`.

If `btn` is `None` after "Sign in with a passkey", the passkey isn't
provisioned in Ziniao for this store; ask the user.

A successful passkey navigation sometimes drops the browser-use session
(the next call fails with a socket `FileNotFoundError`). That is not a
login failure: the next call through the store wrapper re-derives the
session, so re-open the home URL and confirm you are signed in.

## 3. Ad console vs Seller Central — possibly different accounts

For some merchants the advertising console runs on a different Amazon
account from Seller Central (different email, different `entityId`),
with SSO usually bridging them. When a page "shows the wrong account",
check the email in Ziniao's password fill and the `entityId` in the
ad-console URL (`?entityId=ENTITY…`) — that is the account actually
active.

## 4. Navigation — two UI generations

Amazon is rolling out **New Seller Central** ("NGS"). Its chrome differs
from classic; most page paths are shared, but some NGS paths redirect or
open a different page (`amazon-sites.md` § Common URL Paths and its
redirect notes). Read `page_info()['url']` after `new_tab` and work on
the page you landed on.

### 4a. Navigate by direct URL first

`/reportcentral/...`, `/payments/reports-repository`, `/orders-v3`,
`/business-reports`, `/custom-analytics` and most other paths load
directly on both UIs. For a known destination just `new_tab(<url>)` with
the path from `amazon-sites.md`; for a path NGS redirects (inventory,
upload, help…), follow the redirect and read the URL you land on. Use
the menus (§4c/§4d) only to discover a page whose URL you don't have.

When the path is not in `amazon-sites.md`, or a URL 404s or redirects
somewhere unexpected, take the control from the page that links it
instead of guessing URL shapes (browser-harness § Core workflow).
Seller Central's own widgets are custom elements (`kat-*`, `awsui_*`),
many inside a shadow root a shallow `querySelectorAll('a,button')` sweep
misses: walk open shadow roots when enumerating controls, and click
`kat-*` controls at coordinates read from `getBoundingClientRect` (a JS
`.click()` on the host may do nothing).

### 4a-bis. Marketplace context and the account switcher

The marketplace context is **per domain**: each
`sellercentral.amazon.<tld>` renders the marketplace last selected on
IT, and the domains of one account are pinned independently — observed
live, `.sa` served AE while `.ae` served SA on the same session. What
a page shows follows the header switcher label (store name + country),
not the URL subdomain you typed. Read the label (or better
`js("return ue_mid")`) on every page you act on. Store display names
can differ per marketplace on one account, so reconcile by catalog
contents, not by name.

The per-domain pins **converge asynchronously**: a switch settles on
the domain you ran it on immediately (the confirm redirects to the
target's own domain, so the helper's verification right after it is
reliable), but sibling domains update with a lag of tens of seconds —
and a late propagation once transiently reverted a domain I had just
verified back (observed 2026-11-11). Never treat a cross-domain pin
read minutes after a switch as settled; re-read the domain you are
about to work on.

To switch, run the helper — it selects the row, confirms, and reads
the marketplace back **on the target marketplace's own domain**:

```bash
SC_MARKETPLACE=<CC> SC_HOST=sellercentral.amazon.<tld> browser-use < .claude/skills/amazon-shared/scripts/bh_switch_marketplace.py
```

(`SC_HOST` may also be a full origin, `http://127.0.0.1:PORT` — used
verbatim; that is how the integration tests drive it.)

It matches the target row by the country's name in the session's own
language (`Intl.DisplayNames`), presses the confirm button, and returns
`ok: true` only once `ue_mid` on the target domain's `/home` is the
target. It refuses a row whose label carries a non-"current" marker
((pending registration) in any language) — selecting one would START a
registration. The RESULT names the click methods that worked
(`row_method`, `confirm_method`); on failure it says what it tried and
leaves a screenshot.

**Which click method works is per account.** Live 2026-11-11, four
stores: rows tick with a JS `.click()` on the
`button.full-page-account-switcher-account-details` itself and the
confirm fires only from a JS click on the **shadow-root inner
`<button>`** of `kat-button[data-test=confirm-selection]` — a
coordinate click on either did nothing there. Older field notes record
accounts where only real coordinate clicks count. Never assume a
method: click, then VERIFY the observable state (the row gains class
`full-page-account-switcher-account-selected`; the page leaves the
switcher), and fall back to the other method when it did not change.

If the helper fails, the manual route is the full-page switcher. Drive
it by structure, not by label strings — its language follows the
session and its rows are whatever this account holds. (The header
dropdown's rows ignore JS clicks and render off-viewport; the classic
header chip's "Switch Accounts" entry leads to the same page.)

1. `new_tab('https://sellercentral.amazon.<tld>/account-switcher/default/merchantMarketplace')`
   (the old `/gp/account/switcher` path 404s).
2. Rows are `button.full-page-account-switcher-account-details`; the
   active row's label has `data-test="current-account"`. The country
   rows load asynchronously under the account row (a spinner is
   visible) — wait for the row count to settle, don't sleep. If the
   target row is missing, click the account row to expand its list.
   Rows carrying a non-"current" marker (e.g. `(pending
   registration)`) start a registration when picked — the helper
   refuses them; do not pick one yourself.
3. Click the row naming your target country (its localized full name) —
   JS click first, verify the `-selected` class, fall back to a
   coordinate click as above.
4. The confirm button, `kat-button[data-test=confirm-selection]`
   ("Select account" / 「选择账户」), sits below the rows. It is a custom
   element — a search over `button` / `a` will not find it; its real
   button is in its shadow root. The session redirects to the target
   marketplace's own domain (sometimes via a `mons_sel_mkid=`
   parameter); confirm with `ue_mid` on a fresh `/home` of the TARGET
   domain before trusting later pages.
   Checked live 2026-12-21 on a US-anchored unified account: the page
   lists the account row plus its current live marketplaces (`… (当前)`)
   and pending-registration rows (`…（待注册）`); the button carried
   `data-test="confirm-selection"` and a localized label (「选择账户」 on
   a zh account). Don't pick a pending row — it would start that
   market's registration.
5. If the page or a step is genuinely absent, open the target subdomain
   in a fresh tab and re-read the label; if that fails too, ask the user
   with what you observed. The aux browser has no seller login, so all
   Seller Central work stays in the main session.

### 4b. Detecting the UI generation

Load `/home` and see where you land (Amazon renames this chrome often —
re-check on a stale session). Verified 2026-11-18 on four MENA stores
and again 2026-12-21 on a US store:

- **NGS** — redirects to `/amazonsell/business?ref=homepage_direct_serve_ngs`;
  the title is the localized product name ("Seller Central" /
  「卖家平台」). Tells: `nav.ngstrim-top-navigation` and the drawer toggle
  `button.ngstrim-nav-menu-trigger` (its `aria-label` is localized,
  "Menu" / 「菜单」); the body begins with the drawer text. The drawer's
  classic switch is an anchor to `/home?ngs_do_not_redirect_flag=1`
  (「传统卖家平台」 / classic).
- **Classic** — `/home?ngs_do_not_redirect_flag=1` still loads it (title
  "Amazon" / 「亚马逊」): the `navigation-hamburger-menu` web component,
  no `ngstrim-*` nav, and a "New Seller Central" link
  (`a[href^="/amazonsell"]`, href `/amazonsell?ref=sc_trim_header&path=%2Fhome`,
  「新版卖家平台」). Its banner says the option to keep classic as the
  default is going away.

Key on the URL and on `button.ngstrim-nav-menu-trigger` vs
`navigation-hamburger-menu`. `#sc-navbar-container` and `casino-*`
components appear on **both**, so they are not a signal.

**Switching.** On a page served under the NGS trim, append
`?ngs_do_not_redirect_flag=1` to its URL to render it in classic chrome
— verified 2026-12-21 on `/business-reports`, `/custom-analytics` and
`/reportcentral/WelcomePage` (the flag stays in the URL). On a path NGS
redirects, the flag is dropped and you land on the NGS page (e.g.
`/myinventory/inventory` still lands on Manage Products) — reach the
classic page from the classic home/hamburger instead. Going back to NGS
is the classic header's 「新版卖家平台」 link (`/amazonsell?...`). When a
page misbehaves under NGS, try the classic flag first on a
non-redirecting page.

### 4c. NGS chrome (discovery)

- **All reports** — the home page's top-right **All reports** /
  「所有报告」 button opens a menu of every report page as plain anchors
  (Custom analytics, Business reports, inventory, order, returns,
  payments, tax…). It is the quickest way to find a report URL.
- **Favorites row** (`nav#ngstrim-bookmarks`): plain
  `navigation-favorites-button` anchors (Manage products, Ads console,
  Business reports, Fulfillment, …) carrying `?ref_=ngs_bookmarks`. The
  row is per user — one store had no Business reports entry — so treat
  it as a shortcut, not a map.
- **Drawer** (`button.ngstrim-nav-menu-trigger` → `div#ngstrim-nav-menu`):
  sections My business / Products / Inventory / Orders / Marketing /
  Finance / Account health / Programs and apps, each with a "Workspace"
  link and plain-anchor items (`?ref_=ngs_nav`). Its items carry
  `data-testid="ngstrim-nav-l2-<name>"` (stable across UI languages).
  Read the anchor's href from the page rather than expecting a fixed
  list — it varies by marketplace and user (representative paths are in
  `amazon-sites.md` § Navigation discovery).
- On NGS, the home dashboard and Manage Products are NGS pages; other
  bodies render under the trim (see `amazon-sites.md` for the paths
  that redirect).

### 4d. Classic chrome — the hamburger's shadow root

The menu is the `navigation-hamburger-menu` web component; its sections
(报告 / Reports among them) and their links are inside its shadow root,
so `document.querySelectorAll` finds none of them. It renders nothing
while the tab is in the background, and its links appear a moment after
it opens. The closed shadow root holds a `[role=button]` toggle inside
the component; a JS `.click()` on it opens the menu. A coordinate click
at its corner can hit a tour popover instead and do nothing — bring the
tab to front, try the JS click, and verify links appeared before
falling back to `click_at_xy`. Open it and read the hrefs from the
shadow root:

```bash
browser-use <<'PY'
import time
new_tab("https://sellercentral.amazon.<tld>/home?ngs_do_not_redirect_flag=1")
wait_for_load()
cdp('Page.bringToFront')   # a background tab never renders the menu
MENU = "document.querySelector('navigation-hamburger-menu').shadowRoot"
for _ in range(15):
    if js(f"return !!{MENU}.querySelector('[role=button]')"):
        break
    time.sleep(1)
js(f"{MENU}.querySelector('[role=button]').click()")
time.sleep(3)              # the links render a moment after it opens
print(js(f"""
return [...{MENU}.querySelectorAll('a')]
  .map(a => a.getAttribute('href'))
  .filter(h => h && /report|analytics/.test(h));
"""))
PY
```

Then `new_tab()` the href you need (e.g. `/custom-analytics?ref_=…`,
`/business-reports/ref=…`, `/listing/reports/ref=…`,
`/reportcentral/ref=…`). Without a usable href,
`capture_screenshot()` + `click_at_xy(x, y)`.

### 4e. Store type — per-country vs aggregated

Independently of the UI generation, a store is either an **older
per-country** account (marketplaces walled off) or a **newer aggregated**
one. The same page renders differently on each, so check before trusting
any per-country assumption.

- **Ads console** (the clearest signal) — the top-right account chip:
  - per-country store: `Sponsored ads, <Country>`, a switcher between
    separate per-country ad accounts. The campaign list and every export
    cover only the selected country.
  - aggregated store: `Sponsored ads, multiple countries/regions`
    (localized, e.g. 搜索广告，多个国家/地区). The campaign list has a
    Country/Region column spanning every marketplace, one export covers
    all of them, and Campaign Builder's country dropdown chooses each new
    campaign's country.
- **Seller Central** — the switcher and inventory pages look the same on
  both; what differs is scope. On a per-country store a marketplace's
  data appears only after switching; on an aggregated one a page can
  carry cross-marketplace state.
- `ue_mid` tells you the current marketplace, never the store type, and
  the subdomain tells you less (a `.sa` URL can serve `ue_mid=AE`). The
  ads chip and a Country column are the reliable tells.

So for a task naming a country: on a per-country store, switch (ads) or
verify `ue_mid` (Seller Central) before reading anything; on an
aggregated store, filter to the requested country (Country column /
Campaign Builder dropdown) rather than assuming the view is scoped.

## 5. Where captured data goes

Per-run live data — campaign captures, search-term exports, screenshots,
spend snapshots — goes to your task directory (CWD) (or the run-data paths an
operation skill names). Files you upload come from the store's downloads
folder. Keep private business data out of `knowledge/`:
that tree holds reusable platform facts and is synced into other agents'
context.

## 6. Load order

Before any `browser-use` call against Amazon:

1. the `browser-harness` skill (heredoc helpers + wrapper rules);
2. this skill;
3. the operation skill (`amazon-ads`, `amazon-reports`, …) and the
   references the task needs.

The wrapper starts the browser on the first `new_tab(...)`; open the URL,
`wait_for_load()`, then read state with `print(page_info())`. A tab
opened by `new_tab()` starts in the background
(`document.visibilityState === 'hidden'`); pages that render on
visibility — the classic hamburger menu, Custom Analytics tiles — stay
empty until `cdp('Page.bringToFront')`. Read page
data from the DOM; screenshots are for locating native overlays and
buttons, not for reading figures.

## See also

- `references/case-lobby-and-compliance.md` — load when the task is about Seller Central support cases (Case Lobby, reply via Email) or Account Health / regulatory compliance page mechanics
- `amazon-ads` — Sponsored Products / Brands / Display + Coupons
- `amazon-reports` — Business / Fulfillment / Tax / Payments / Advertising reports
- `amazon-invoice` — tax-invoice PDFs from order data
