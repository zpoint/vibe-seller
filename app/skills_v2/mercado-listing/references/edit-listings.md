# Edit, pause and reactivate listings

- [Choose a path](#choose-a-path)
- [With Excel](#with-excel)
- [One listing](#one-listing)
- [Read it back](#read-it-back)

Everything starts on the Listings page (`/listings/list`), for the
country chosen at the top.

## Choose a path

| Change | Path |
|---|---|
| Price, stock or status, one listing or many | **Excel** (default) |
| Characteristics or package size of many listings | Excel, with the datasheet option |
| Photos, title, description or warranty of one listing | Open the listing |
| Pause or reactivate one listing | The switch on its row |
| Pause, reactivate or delete several | Tick them and use the buttons above the list |

Price changes and reactivation affect what buyers see: show the person
the old and new values first. Paused listings can be edited and stay
paused.

## With Excel

1. Press "Edit on Excel", then the download card.
2. Choose what to edit: price, quantity and status, or datasheets and
   package dimensions.
3. Open the group of listings to include and tick categories or a
   status. The download button stays grey until something is ticked.
4. Wait on the page; the file takes several seconds to arrive in
   `$VIBE_STORE_DOWNLOADS/`.
5. In the `Listings` tab, products start at row 8. Change only the cells
   you need, keep every row and column in place, and save with
   `openpyxl`. Columns repeat per country and fulfillment type, so read
   the headings in rows 2 to 4 before choosing one. Selling fee and
   buyer's price recalculate by themselves.
6. Go back, press the upload card, choose the file and press the upload
   button.

Each downloaded file **can be uploaded once**. "You can only upload this
spreadsheet once" means an earlier upload was received: check the
listing before doing anything else, and download a new file for further
changes.

This file has different columns from the one that creates listings, so
`listing_bulk.py` does not apply to it.

## One listing

Click the title to open its page: title, variations and photos, price,
characteristics, shipping, description and warranty are separate
sections. The menu at the end of the row also leads to the buyer's page,
promotions, activating it in another country, listing something similar,
and the change history.

## Read it back

The Listings page lags. A new listing can be missing at first ("You
don't have any listings yet"), and a paused one can still look active.
Prices load several seconds after the rest. Reload and look again before
concluding that something failed, and never publish again because a new
listing is not visible yet.
