# How Mercado Ads campaigns work

From Mercado's Global Selling documentation (`/devsite/new-product-ads`
and `/devsite/display-gs`).

| Type | What it does |
|---|---|
| **Product Ads** | Promotes listings in search results and on product pages; paid per click |
| **Brand Ads** | Promotes a brand above the results |
| **Display** | Banner space on Mercado Libre and Mercado Pago |

## Campaign settings

- **Target ROAS**, from 1 to 35: sales wanted per unit spent. A higher
  target shows ads less and earns more per sale; a lower one reaches more
  buyers. Older reports use ACOS: `ACOS = 100 / ROAS` percent, so ROAS 5
  is ACOS 20%.
- **Strategy**: *profitability* for products that already sell well,
  *increase* for a balance, *visibility* for new listings.
- **Daily budget** is an average. A day can spend up to twice the amount
  by using what earlier days left over.

The levers are which products are in the campaign, the target ROAS, the
strategy and the budget.

## Products in a campaign

All variations of a product run together in one campaign, and pausing or
moving one applies to all of them.

## Choosing a target

Start from the margin left after selling fee, shipping and product cost:
break-even ROAS is `price / margin per unit`. A target below it loses
money on each advertised sale.

## Reading results

Metrics cover up to the last 90 days and refresh once a day, at 10:00
Brasília time. They include clicks, cost, sales, ACOS, ROAS and the
products' organic sales. Compare the same window across accounts.
