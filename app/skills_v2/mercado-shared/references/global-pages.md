# Global Selling account — page map

- [Header](#header)
- [Pages](#pages)
- [Mercado Pago (global)](#mercado-pago-global)
- [Help and official rules](#help-and-official-rules)

One login holds a separate selling account for each country and
fulfillment type. The interface language is English or 中文; listings are
written in English and priced in US dollars, and Mercado shows buyers the
local language and currency.

## Header

The country picker at the top right sets the country for pages that show
one country at a time. Orders and Questions have their own country filter,
with "all countries" available. Before quoting a figure, read which
country the page is showing. Metrics state their time zone on the page.

## Pages

Paths are on `https://sellers.mercadolibre.com`.

| Page | Path | What it is for |
|---|---|---|
| Summary | `/sales-summary` | Pending tasks, last 7 days' sales, reputation |
| Orders | `/orders/omni/list` | Orders by country and period |
| Listings | `/listings/list` | Search, filter, pause, reactivate, delete; edit in the bulk editor or in Excel |
| Price management | `/listings/list/pricing` | Active prices, automatic price adjustment, match net proceeds |
| Promotions | `/listings/list/promos` | Discounts and campaigns; a new seller with no reputation colour cannot offer any |
| Multi-marketplace tool | `/listings/multi-marketplace-tool` | Copy strong listings to other countries. Its automatic listing switch publishes without asking |
| Revenue calculator | `/listings/cost-calculator` | Fees and net proceeds per country for a product |
| Add one listing | `/list/omni` | See `mercado-listing` |
| Add in bulk | `/bulk-listing/hub` | See `mercado-listing` |
| Photo manager | `/photo_management` | Turns photos into links for the spreadsheet |
| Questions | `/questions` | Buyer questions; opens on the unanswered ones from the last 15 days |
| After-sales | `/post-purchase/post-sales` | Complaints and mediations, messages, refunds |
| Advertising | `/advertising/hub/accounts` | See `mercado-ads` |
| Videos | `/video/creator/listing` | Product clips; needs a reputation colour |
| My page, Broadcast channel | `/my-page/summary`, `/broadcast-channel` | Shop page and follower messages; the channel needs the page activated |
| Reputation | `/reputation` | Colour and the rates behind it |
| Account health | `/account-health` | Warnings and restrictions |
| Business metrics | `/metrics/business/overview` | Sales, visits, conversion, cancellations, returns; has a report download |
| Competition | `/metrics/competence` | Ranking, trends, opportunities in your categories |
| Support metrics | `/metrics/my-attention/summary` | What affects reputation, by cause |
| Billing | `/billing/resume` | Mercado's charges for the month |
| Taxes | `/taxes/withholdings` | Tax certificates |
| Selling preferences | `/selling-preferences` | **Countries and fulfillment types that are active**, return addresses, shipping address, size charts, collaborators |
| Profile | `/accounts/profile` | Email and company verification, security |

## Mercado Pago (global)

`https://global-selling.mercadopago.com`: `/home` (money to be
transferred), `/banking/balance`, `/activities`, `/balance/reports`. It
holds US dollars.

## Help and official rules

Help articles are at `https://global-selling.mercadolibre.com/help/<number>`
and developer documentation at
`https://global-selling.mercadolibre.com/devsite/<topic>`. Both refuse
plain web fetches, so open them in the store's browser.

| Question | Article |
|---|---|
| Fees for direct-to-consumer | `/help/31800` |
| Lowest and highest listing price per country | `/help/22799` |
| How many listings a seller may have | `/help/21423` |
| Reputation rules and thresholds | `/help/16622` |
| How package weight and size change the shipping fee | `/help/28437` |
| Listing policies | `/help/1011` |
