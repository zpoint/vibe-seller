---
name: mercado-listing
description: "Mercado Libre / Mercado Livre (美客多) listings on a Global Selling account: create products in bulk with the category spreadsheet (download, photo links, fill, upload, read the error file) or one at a time in the listing form, choose countries and Full or direct-to-consumer, set net proceeds or price, edit price, stock and status in Excel, pause or reactivate, and work out why a product was rejected. Use when creating, editing, pausing, pricing or troubleshooting Mercado listings; for a local account it is background reading only."
allowed-tools: Bash(browser-use:*)
requires: [mercado-shared]
---

# Mercado Libre — Listings

Load `mercado-shared` first. It tells you which kind of account this is;
the steps here are for a **Global Selling** account.

## Choose a path

| Path | Use it for | Guide |
|---|---|---|
| **Spreadsheet** (default) | Anything more than one product, several countries, variations | [`references/bulk-spreadsheet.md`](references/bulk-spreadsheet.md) |
| **Listing form** | One product, or finding out which field a rejected product fails on | [`references/listing-form.md`](references/listing-form.md) |

To change, pause or reactivate what is already listed:
[`references/edit-listings.md`](references/edit-listings.md).

A product was rejected: [`references/rejections.md`](references/rejections.md).

## Before you start

Have these for every product; ask once for everything that is missing:

- **Barcode (GTIN: EAN, UPC…).** The spreadsheet marks it required. For a
  product that has none, common for a seller's own brand, use the listing
  form and tick "My product does not have it". Use the product's own code. Never make one up or borrow another product's:
  Mercado checks it against the brand and category.
- **Brand and model**, or `Generic` for an unbranded product. Some brands
  need proof that the seller may sell them.
- **Photos**: at least 500 px on one side (1200 × 1200 is better), white
  background, no logo, border or watermark.
- **Packed weight and size.** They set the shipping fee and are
  re-measured.
- **Countries, and Full or direct-to-consumer** for each.
- **Money**: the net amount to keep (direct-to-consumer) or the listing
  price (Full), in US dollars.

Write the title in English, up to 60 characters: product, brand, model,
main feature. It cannot be changed after the first sale. Leave out stock,
shipping and instalments.

For copy written from supplier pages or photos, read
`.claude/skills/amazon-listing/references/listing-copy.md` and keep to
this title limit.

## Show it, then publish

A publish goes live for buyers in every chosen country. Show the person
the products, countries, fulfillment type and prices, and publish after
they agree. Filling a spreadsheet or saving a draft needs no approval.

## Done when

- Each product appears on the Listings page (`/listings/list`) for each
  intended country, with the right price and status. The upload page's
  message is not enough.
- An edit has been read back from the Listings page.
- Products that were rejected are reported with the reason, never counted
  as created.
