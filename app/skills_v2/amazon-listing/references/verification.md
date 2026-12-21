# Verifying a listing: which marketplace, and is it live

Contents:
- Prove which marketplace the page shows
- Trust inventory, not the feed count
- The Manage Inventory page
- "Missing information / ASIN -" is usually not a failure
- "N/A" on Check Upload Status, and slow queues
- Reporting an image-deferred family
- Copy-only partial updates
- Suppression and compliance codes
- Image Manager (`/imaging/manage`)
- "Currently unavailable" while the backend is Active and stocked

## Prove which marketplace the page shows

A seller-central page renders the marketplace the **session** is on,
whatever the URL subdomain says: a `.ae` inventory URL renders SA's
inventory when the header switcher is still on SA. So "the `.ae` page
shows the family" is not evidence that AE has it.

Read the id, not a label: `js("return ue_mid")` returns the live
marketplace id (the full table is `scripts/marketplace_ids.py`), and it is
identical in every console language. Read it on every verification read
and quote it in the result. A family reported live on the wrong
storefront is worse than an unverified one, because nobody goes back to
check it. If it differs from the target, switch marketplace (the
`amazon-shared` skill) and reload before trusting anything on the page.

`bh_listing_status.py` and `bh_upload_flatfile.py` do this check for you
and refuse when `ue_mid` is not the marketplace you named.

A batch-status row is not proof either: on a unified account the batch id
is account-level and shows on every sibling marketplace's status page.

## Trust inventory, not the feed count

The report's "records processed / 0 errors" means the feed was accepted,
not that a live listing exists. A record with errors can still create an
incomplete stub; a clean feed can leave a suppressed listing. Confirm on
Manage Inventory with `bh_listing_status.py`: it returns each SKU's ASIN
off the page's own `div[data-sku]` rows, proves the marketplace by
`ue_mid`, and names the SKUs that are not there. Check that every SKU has
the ASIN you meant and, for a family, that the parent row (the one with
`offer_cell: false`) carries the family's parent ASIN. Then confirm price
and stock in that marketplace's Pricing view — the feed's "N/N successful"
reflects neither.

`skucentral?mSku=` is an unreliable surface: in some sessions it renders
an empty body. If you open it, first confirm it rendered (a `SKU:` header
line in the body text); an empty body is that page failing, not a missing
SKU.

## The Manage Inventory page

- URL `/myinventory/inventory`; header "Manage All Inventory". On the
  newer (NGS) UI it redirects to `/amazonsell/manage-products` (title
  「管理商品」 / Manage Products — seen 2026-12-21 on `sellercentral.amazon.com`
  and `.ae`), where rows still carry `div[data-sku]` containers.
  `bh_listing_status.py` follows the redirect and reads those rows
  (verified 2026-12-21 on a US NGS session). How to tell the generations
  apart and switch: `amazon-shared` §4b.
- Classic **Manage All Inventory** (when the classic page is actually
  reached): tabs All listings / Complete drafts / Activate listings /
  Enhance listings / Review listing changes; quick filters plus Listing
  status / Fulfilled by dropdowns and "All filters"; top-right **Add a
  variation** and **Add a product**. Row actions sit in a per-row kebab
  outside the `div[data-sku]` element.
- NGS **Manage Products** (`/amazonsell/manage-products`): the row's
  Actions button sits at the far right and can be past the right edge of
  the window; its `aria-label` is localized ("Actions dropdown" /
  「操作下拉菜单」). Widen the viewport and click with the tab in front;
  menu items are plain SPANs (Edit, Switch to FBM for an FBA listing) —
  read the item, click it in the same call, then confirm the page text
  changed. On `sellercentral.amazon.ae` (2026-12-21) `fulfilledBy=`
  query filters were not honoured; the Fulfilled by choice is the page's
  own control (`kat-option`, closed until opened).
- Expanding "Variations (N)" opens a "Related to N variations" panel; child
  rows carry an inline price input, "View reference prices", and a
  `+N marketplace` chip on multi-marketplace listings.
- Row kebab/Actions menus are unreliable to drive (hit-testing and
  off-screen coordinates); use the flat-file helpers and
  `bh_listing_status.py` instead of the menu.

## "Missing information / ASIN -" is usually not a failure

Two benign causes, and re-uploading fixes neither:

1. **ASINs mint asynchronously.** A just-submitted family can show
   `ASIN -` or a "Complete drafts → Submitted: Provide missing
   information" entry for 10–30 minutes. Re-check later; the parent flips
   to `Variations (N)` with real child ASINs on its own. Re-uploading only
   spawns duplicate batches.
2. **Only the main image is missing.** Images are not uploaded from here,
   so a no-image product parks in "provide missing information" for the
   image alone. That is an accepted done state once Manage Inventory shows
   the variation relationship, real child ASINs and correct title / price
   / bullets. Treat it as unfinished only if the processing report names a
   non-image error.

## "N/A" on Check Upload Status, and slow queues

After a submit, the batch's "SKUs successful" column stays `N/A` for
minutes (CREATE/DELETE feeds can sit there a long time), and the widget's
shadow-root text may read "File not uploaded" on a submit that went
through. Once you have a `reference_id`, Amazon accepted the file.

Latency says nothing about your file. A CREATE submitted right after
changes on the same SKUs is the slowest case; 30+ minutes at N/A is
ordinary. While a batch is pending, wait and check Manage Inventory. Don't
rewrite the spec to test a theory, and above all don't remove an ASIN pin
to "see if the pin was the problem": an unpinned create mints a new ASIN,
destroying what you were waiting to restore. If you need to know why,
wait for the processing report and read what Amazon says. Re-upload only
when the downloaded report names a real per-SKU error.

## Reporting an image-deferred family

A SUCCESS (OTHER) whose only error is the missing main image means the SKU
is created, priced and stocked but search-suppressed until the seller adds
an image. Report it as that ("N children created, linked, priced, stocked
— suppressed pending main image"), not as "live". The inventory row reads
"Search suppressed" / "No image available" and the feed reads 0/N
successful; both are expected for this state.

Any other SUCCESS (OTHER) / "Action required" error is not done, even
though the SKU appears in inventory — e.g. **100476** ("Provide an Item
Name ≤75 chars to use Item Highlights") when `title_differentiation` was
filled on a long title. Fix the field the report names (Item Highlight is
optional — clear it; the colour belongs in `color_name`) and re-upload.

## Copy-only partial updates

A partialupdate of title / bullets / description / keywords is proved by
two things together: the batch's report reads "Your changes were applied
without any errors" for every SKU (`parse-feedback`, 0 errors), and
`bh_listing_status.py` shows the new title on every SKU. Manage Inventory
shows titles only, and the per-SKU edit page has no stable URL
(`/listing/edit?asin=` is "page not found"), so the report's per-SKU
"applied" line is the evidence for the other fields. Don't go hunting for
a page that reads bullets back.

## Suppression and compliance codes

Amazon reports listing problems as **codes**; the same code means the
same thing across stores (seen on tested accounts). They appear on the
Image Manager's content-compliance tab (`/media/status`) and on Account
Health's product-policies page
(`/performance/detail/product-policies?t=regulatory-compliance`;
Account Health page mechanics are in `amazon-shared`
`references/case-lobby-and-compliance.md`).

| Code | Meaning | How to judge / fix |
|---|---|---|
| `100720` | **Attribute suppressed** — a text field does not match the site language (`Invalid language data provided for in store`) | Suppresses almost every text field (title, bullets, generic keywords, size, colour, brand, material, department, fit type, age range, model, description, care, weave, size map) — everything but images and price. Rewrite in the site language (or plain English with no localized values) and re-upload. |
| `100581` / `100560` | **Main image suppressed** | The main image breaks the image policy (e.g. a text watermark) — upload a compliant main image. |
| `18320` | **Main image missing or incorrect** — `SEARCH_SUPPRESSED`; `listing.status` lacks `DISCOVERABLE` | Usually a **resolution** problem, not a missing file: on tested accounts a long edge under 1000 px was accepted on upload and then suppressed in review. Upload at least 1000 px (1600 px square is the convention), pure white background, product only, no text or watermark. |
| `100390` (ERROR) / `100477` (WARNING) | **Missing compliance document** — points at `CATALOG_ITEM_REMOVED` | Supply the category's required document (e.g. battery / charger compliance) and re-upload; submit the document before restocking. |
| `100613` / `LISTING_SUPPRESSED` | **Amazon Haul price-cap error** | Change the price through the Haul flat-file path. It is **not** a detail-page suppression — judge suppression by whether `listing.status` carries `DISCOVERABLE`, not by a code alone. |

## Image Manager (`/imaging/manage`)

- Seller Central → Products → Manage Products → **Manage Images**; the
  same group holds `/media/upload`, `/media/assign` and `/media/status`.
  On a unified account the Image Manager lists every marketplace on one
  page (e.g. 全球 / AE / SA partitions) — no site switch is needed to see
  them. Marketplace context in Seller Central is still **per domain**
  (`amazon-shared` §4a-bis): read `ue_mid` to confirm which marketplace
  the page reflects.
- The page is partitioned by marketplace, each with MAIN, FRNT, SIDE,
  BACK and PT01–PT07 slots. **已显示 / Shown** = published on that
  marketplace's detail page; **未显示 / Not shown** = the image sits in
  the slot but is not published (suppressed or not yet reviewed); an
  empty slot = that marketplace has no image. The same image can be
  shown on one marketplace and not shown on another — that contrast
  separates an image problem from a marketplace problem.
- `/media/status` has two tabs: image upload status and **content
  compliance issues** — the latter lists "not allowed / missing image /
  main image missing or incorrect" with the issue date and SKU. The tabs
  are `span`s, so use a JS `.click()`.
- On tested accounts the "main image missing" (`18320`) issue often sits
  on a slot whose upload status says complete: the stored file is simply
  too small (e.g. a 500 px original). A suppressed main image leaves a
  grey placeholder on the detail page and pulls the product out of
  search — stocked and buyable does not mean findable. Read the
  listing's suppression state from the Image Manager's content-compliance
  tab (`/media/status`) and Account Health's product-policies page
  alongside these checks.

## "Currently unavailable" while the backend is Active and stocked

First tell **no offer** from **no buy box** (on tested accounts):

1. **Public offer-listing page** —
   `https://www.amazon.<tld>/gp/offer-listing/<ASIN>`. "No offers
   available" means the ASIN has no buyable offer on that site at all
   (your own offer is absent too); other sellers' offers mean only that
   you do not hold the buy box. No `#aod` frame / offer area rendered
   means the offers block never loaded — re-read before concluding.
2. **Manage Inventory row** — a **Featured offer** column reading `--`
   means you hold no buy box; `Available` stock does not make the
   product buyable. The row's per-channel availability and competition /
   buy-box price sit in its embedded data.
3. **Backend raw data** — `/myinventory/inventory` reads from
   `POST /myinventory/gql` (operationName `getListingsV2`, `searchTerm`
   in the body). Capture it with CDP `Network.enable` + `drain_events()`,
   take the requestId and read the row JSON back with
   `Network.getResponseBody` (offer price, status, availability,
   competition state).
4. **Amazon's emails are the root cause** — an Andon Cord notice states
   the retail offer stays suspended from the page until the issue is
   resolved; an auto-removal notice lists the no-sellable-listing reason,
   first-seen date, auto-removal date, MSKU, ASIN and quantity. They go
   to the site's own inbox. A case Amazon closes is not proof the offer
   is restored.
5. **The stranded-inventory page alone is not enough** — it lists only
   some of the causes, and no-sellable-listing stock is often absent
   from it; the email's auto-removal date is the hard deadline.
