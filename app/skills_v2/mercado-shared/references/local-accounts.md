# Local account

- [Country sites](#country-sites)
- [Sign-in](#sign-in)
- [Mercado Pago pages (Brazil)](#mercado-pago-pages-brazil)
- [Reading money in Brazil](#reading-money-in-brazil)
- [Anything else](#anything-else)

One sign-in covers the marketplace and Mercado Pago. Take the country
from the store's settings or notes.

## Country sites

| Country | Marketplace | Mercado Pago | Language |
|---|---|---|---|
| Brazil | `mercadolivre.com.br` | `mercadopago.com.br` | Portuguese |
| Argentina | `mercadolibre.com.ar` | `mercadopago.com.ar` | Spanish |
| Mexico | `mercadolibre.com.mx` | `mercadopago.com.mx` | Spanish |
| Chile | `mercadolibre.cl` | `mercadopago.cl` | Spanish |
| Colombia | `mercadolibre.com.co` | `mercadopago.com.co` | Spanish |
| Uruguay | `mercadolibre.com.uy` | `mercadopago.com.uy` | Spanish |
| Peru | `mercadolibre.com.pe` | `mercadopago.com.pe` | Spanish |

## Sign-in

The order is email, phone or tax ID, then password, then sometimes a
code. An anti-detect browser may already have filled the first field
although it reads as empty in the page text, so check the field's value
before asking the person for it.

## Mercado Pago pages (Brazil)

On `https://www.mercadopago.com.br`:

| Page | Path |
|---|---|
| Home (Início) | `/home` |
| Balance and statement (Saldo e extrato) | `/banking/balance` |
| Activity (Atividade) | `/activities` |
| Reports (Relatórios) | `/balance/reports` |
| Billing (Faturamento) | `/billing/resume` |

Moving money out is the account owner's decision. When the store's saved
rules or a dedicated skill already set the recipient and amount, as in a
scheduled withdrawal, follow them. Otherwise show both and get a yes
before the last step.

## Reading money in Brazil

`R$ 30.000,00` is thirty thousand: the dot separates thousands and the
comma marks decimals. An amount can be split over several elements, so
plain text may read `R$`, `30.000`, `,`, `00` on separate lines. The
amount's `aria-label` carries it whole, for example
`30000 reais con 00 centavos`.

## Anything else

For a job this page does not cover, such as listings or ads, explore the
local site from its own menu. `mercado-listing`, `mercado-ads` and
[`global-pages.md`](global-pages.md) explain how the same features work
on a global account; use them to know what to look for, and take every
address, price, limit and option from the local pages. Save what worked
in the store's notes.
