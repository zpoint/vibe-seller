---
name: mercado-shared
description: "Common Mercado Libre / Mercado Livre (美客多) seller mechanics: telling a Global Selling (cross-border) account from a local one and choosing the matching guide, where each seller page lives, sign-in, selling countries, fulfillment types (Full, direct-to-consumer, Flex, Colecta, Places), fees, reputation, and page behaviour that trips automation. Use before any browser work on a Mercado Libre or Mercado Pago store; the other mercado-* skills build on it."
---

# Mercado Libre — Shared (account type, navigation, fulfillment)

Mercado Libre (Mercado **Livre** in Brazil) has two kinds of seller
account, with different sites, money and shipping. Find out which one the
store has, then load only the guide for that kind.

## 1. Which account is this?

Open `https://sellers.mercadolibre.com/sales-summary` and look at where
it settles and what the page says:

| | Global Selling (cross-border) | Local |
|---|---|---|
| Who | A company abroad (e.g. China) selling into several countries | A seller registered in one country |
| Seller site | `sellers.mercadolibre.com` / `global-selling.mercadolibre.com` | The country's own site, e.g. `mercadolivre.com.br` |
| Money | US dollars | Local currency |
| Interface | English or 中文 | Portuguese in Brazil, Spanish elsewhere |
| Payments | `global-selling.mercadopago.com` | The country's Mercado Pago, e.g. `mercadopago.com.br` |
| Load | [`references/global-pages.md`](references/global-pages.md) | [`references/local-accounts.md`](references/local-accounts.md) |

A sign-in form says nothing about the account type: each site has its
own. Check the store's notes for the country and login, and try the other
site before concluding that the store is signed out.

**Local account, and its guide has no section for the job?** Read the
matching `global-*` page or the global steps in `mercado-listing` /
`mercado-ads` as background on how the feature works, then do the work on
the local site from what its pages show. Menus, currency, language, fees
and shipping options differ, so a global address, limit or price is not
an answer for a local store.

If a skill dedicated to the store's local account is installed (names
starting `mercadolivre-` or `mercadopago-`), use it for what it covers.

## 2. Sign-in

Run the sign-in script (`browser-harness` § Signing in) with the seller
page as `LOGIN_URL`. Mercado protects sign-in with reCAPTCHA; when it
asks for one, the person completes it in the store's browser window.

Before changing anything, confirm that the account name in the header
menu belongs to this store. A browser profile can hold another company's
session.

## 3. Countries and fulfillment

Which countries and fulfillment types a store has is on its own settings
page (global: Selling preferences). Read it there instead of assuming.
What each type means, which countries offer it, and how fees, price
limits and reputation work:
[`references/fulfillment-and-fees.md`](references/fulfillment-and-fees.md).

## 4. Working on the pages

The wording of one page can mix languages: a Spanish menu around English
content, for example. Work out a control's purpose from its place in the
flow and confirm the step by its result, such as a new card, a changed
address or a saved value.

- **A popup covers the page.** First visits open a tour or an
  announcement, and clicks land on it instead. Close it with its own X,
  then repeat the step. Look for one whenever a click does nothing.
- **Nothing happens after a click.** The site often takes 5–10 seconds.
  Wait for a change before clicking again; a second click can hit the
  next step.
- **A click misses inside a list.** The list was still scrolling. Scroll
  it into view, let it stop, then click.
- **A value is on screen but not in the page text.** Price boxes live in
  a shadow root. Read them from a screenshot and use real clicks and
  typing.
- **The call is cut off.** One `browser-use` call is stopped after about
  two minutes. Load a few pages per call and save what you have read.

## 5. Where files go

Downloads arrive in `$VIBE_STORE_DOWNLOADS/`. Files to upload go there
too. Store figures and screenshots belong in the task folder or
`store-data/<slug>/`, never in `knowledge/`.

## See also

- `mercado-listing` — create listings by spreadsheet or by hand
- `mercado-ads` — Mercado Ads: accounts, entry conditions, campaign model
