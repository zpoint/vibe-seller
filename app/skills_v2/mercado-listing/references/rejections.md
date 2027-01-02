# Why a product was rejected

Work from the message, change what it names, and resubmit. When it names
nothing, put the same product through the listing form, which checks card
by card.

Mercado's full table of codes is at
`https://global-selling.mercadolibre.com/devsite/validations-cbt` (open it
in the store's browser). The ones a seller can act on:

| Message is about | What to do |
|---|---|
| Barcode used by another brand, category or listing (3701, 3711, 3712) | Use the product's own barcode, with the brand and category it was registered for |
| Barcode invalid or badly formed (7710, 7711) | Re-read it from the package; digits only |
| Required characteristic missing (147, 3704) | Fill it; `inspect` marks required columns |
| Not authorised for this brand (3250) | The seller has to accredit the brand with purchase invoices |
| Price too low or too high (109, 5002, 5012) | Compare with the country's price limits (`mercado-shared`) |
| Title too short or empty (3705, 3715, 5141) | Add the product's main features |
| Title and gender disagree (4210) | Make the title and the gender field match |
| Photo too small or failed (3703, 3706) | At least 500 px on one side; upload it again |
| Too many photos (201) | The limit depends on the category |
| Unit or pack mismatch (3709) | "Unit" means 1 per pack; "Pack" means more than 1 |
| Listing limit reached (5120) | Pause or delete listings in that country; the limit grows with reputation |

**"The entered value is invalid" with code 5126** names no field and is
not in Mercado's table. Changing the price, title, model or AI-filled
characteristics does not clear it.

Check the barcode first: enter the product's own code, or in the listing
form tick "My product does not have it". Confirm that the brand, photo
and package details are those of the real product. Company details shown
as "Not validated" on the profile page do not by themselves stop a
listing.

If it still fails, report the exact
message and code to the person. Repeating the same submission does not
help.
