# Create listings with the spreadsheet

- [Steps](#steps)
- [1. Download the spreadsheet](#1-download-the-spreadsheet)
- [2. Turn photos into links](#2-turn-photos-into-links)
- [3. Fill it](#3-fill-it)
- [4. Upload](#4-upload)
- [5. Read the result](#5-read-the-result)
- [How the sheet is laid out](#how-the-sheet-is-laid-out)

## Steps

```
- [ ] Download a spreadsheet for the categories
- [ ] Create a photo group per product and copy its links
- [ ] inspect, write the spec, fill
- [ ] Show the person the rows; get a yes
- [ ] Upload the same day
- [ ] Read the result; fix the returned file; upload that one
- [ ] Check the Listings page
```

The hub is `/bulk-listing/hub`. It accepts up to 10,000 new listings a
day. Besides categories, it can start a spreadsheet from product IDs,
from product files of Shopee and other marketplaces, or from product
links.

## 1. Download the spreadsheet

Open `/bulk-listing/categories`. Search for the product in the categories
tab, open the result and read the full category path of each option, since
several can share a name. Add the right ones, then download. Each category
becomes one tab of the file, which lands in `$VIBE_STORE_DOWNLOADS/`.

The product ID tab finds products already in Mercado's catalog. Those
rows take their details from the catalog. Use it only for exactly the
same product.

A spreadsheet is valid for about a month and **can be uploaded once**.

## 2. Turn photos into links

The Photos column takes links, not files. On `/photo_management`, create
one group per product, named like the product, upload its photos with the
white-background one first, and copy the group's links. Several links go
in one cell, separated by commas. The links must be used **within two
days**, so prepare photos just before filling.

## 3. Fill it

```bash
S=.claude/skills/mercado-listing/scripts/listing_bulk.py
python3 "$S" inspect "$VIBE_STORE_DOWNLOADS/<file>.xlsx"
python3 "$S" fill "$VIBE_STORE_DOWNLOADS/<file>.xlsx" \
  --spec spec.json --out "$VIBE_STORE_DOWNLOADS/<name>.xlsx"
```

The script needs `openpyxl` (`requirements.txt`). A spec fills one tab;
for several categories, run `fill` once per tab, each time on the file
the last run saved.

`inspect` prints every column with its name, whether it is required (`*`)
and its allowed values. Columns differ by category. Name columns in the
spec exactly as printed:

```json
{
  "sheet": "<tab name>",
  "rows": [
    {
      "Title": "Acme Widget 006 Silicone Kitchen Spatula Black",
      "SKU": "WIDGET-006",
      "Photos": "https://…jpg,https://…jpg",
      "Universal product code": "<the product's own barcode>",
      "Stock": 20,
      "Mexico / Net proceeds in US$": 12.5,
      "Brand": "Acme",
      "Model": "006"
    }
  ]
}
```

`fill` checks the rows first and saves nothing if it finds a problem:
missing required fields, a title over 60 characters, a value outside the
list, a barcode with a wrong check digit, or both kinds of price in one
row. Fix what it names. Mercado's own message often does not say which
field is wrong, so this is the cheapest place to catch a mistake. A row that passes can
still be refused by Mercado, so only the Listings page proves it was
listed.

- **Prices.** "All countries" net proceeds lists the product in every
  country. To choose countries, leave it empty and fill only those
  countries' columns; an empty one is not listed there.
- **Full and direct-to-consumer** cannot share a row. Write one row each.
- **Stock** is the seller's own stock, never units stored in Full.
- **Variations** are consecutive rows with the same title, each with its
  own colour or size, photos, SKU and stock. Their price is the same.

## 4. Upload

On `/bulk-listing/upload`, choose the file and then press the upload
button; choosing alone sends nothing. A window with a progress bar means
it is being processed. Wait for the page to move to the result, usually
within a minute.

## 5. Read the result

The result page counts what was listed and what was not. For refused rows
it offers a spreadsheet with an **Errors** column added in front.
Download it and run:

```bash
S=.claude/skills/mercado-listing/scripts/listing_bulk.py
python3 "$S" errors "$VIBE_STORE_DOWNLOADS/<returned file>.xlsx"
```

Put only the products that still need listing in the spec, corrected,
`fill` the **returned** file with it, and upload that file. `fill`
empties the rows left from the last upload first, and handles the extra
column. In a file with several tabs, give a tab that needs no retry
`"rows": []`, or its old rows are uploaded again. When the message only
says to check the required fields, see [`rejections.md`](rejections.md).

## How the sheet is laid out

Rows 1–7 hold headings and help and must stay. Products start at row 8.
Grey cells and the last two columns are filled by the sheet itself.
