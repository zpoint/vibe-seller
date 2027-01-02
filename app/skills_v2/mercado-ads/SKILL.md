---
name: mercado-ads
description: "Mercado Ads (Product Ads, Brand Ads, Display) for Mercado Libre / Mercado Livre (美客多) on a Global Selling account: the advertiser account for each country and fulfillment type, what a seller needs before ads open, how campaigns, target ROAS, strategy, budget and metrics work. Use when asked to check whether a Mercado store can advertise, find its ad accounts, or explain or plan its campaigns; for a local account it is background reading only."
allowed-tools: Bash(browser-use:*)
requires: [mercado-shared]
---

# Mercado Ads

Load `mercado-shared` first. It tells you which kind of account this is;
addresses here are for a **Global Selling** account.

## Find the right ad account

Open `https://sellers.mercadolibre.com/advertising/hub/accounts`. It lists
one advertiser per country and fulfillment type, with investment, clicks
and income. The end of the name shows which is which: the country, then
`R` for direct-to-consumer or `F` for Full (`MXR` and `MXF` are Mexico's
two). Budgets and results are separate, so name the account with every
figure you report.

Open the advertiser from this list rather than from the country picker.

## Can this store advertise yet?

Opening an advertiser that has never advertised shows an introduction
with a start button instead of campaigns. With no active listing, Mercado
stops there and asks for one first. With an active listing, the start
button opens a first campaign with a daily budget already filled in; the
"Activate campaign" button on that page starts spending. Ads
learn about a reactivated listing with a delay, so the request for an
active listing can still appear for a while after the Listings page
reports success. Its published conditions are:

- a reputation of yellow or better
- at least 15 days on Mercado Libre
- at least one sale for a company, ten for an individual
- no overdue invoices

Reaching the first-campaign page does not prove these are met.

Read each one from the Listings, Reputation, Orders and Billing pages and
tell the person what is missing. Leave the start button alone for this:
it begins activation, and the pages already give the answer.

## How campaigns work

[`references/campaign-model.md`](references/campaign-model.md) covers ad
types, target ROAS, strategies, budget and metrics. Read it before
explaining results or planning a campaign.

## Spending is the person's decision

Starting ads, creating or reactivating a campaign, and raising a budget
all spend money. Show the account, products, daily budget and target ROAS,
and act after the person agrees. Then read the campaign back from its
page to confirm what was saved.

## Done when

- Every figure or change names its advertiser: country and fulfillment
  type.
- For "can it advertise?", each condition is reported with the store's
  current value, and what is missing is stated.
- A campaign that was created or changed has been read back from its page.
