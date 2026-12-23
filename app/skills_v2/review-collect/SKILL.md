---
name: review-collect
description: "Collects product ratings and full customer-review history from Amazon and noon for every product in a store's catalog, and writes them as versioned JSON (reviews/v1: one file per product plus a _MANIFEST.json index) under the task-local reviews/ dir. Read-only: it never posts, replies to, edits or deletes anything. Use for tasks that collect, gather or refresh product reviews or ratings, build a review dataset, or audit customer ratings across a store. Collects full history every run (dedup by review id) for the (platform, country) combos in the store's metadata.json."
allowed-tools: Bash(browser-use:*)
requires: [amazon-shared]
gates: [review_completeness_review, review_output_gate]
---

# Review Collect

This skill **collects**; it does not analyse or recommend. The output is
a machine-readable dataset that a downstream sync reads and upserts into
a production database, so the job is to make it complete and correct for
every product the store sells.

Load the `amazon-shared` skill (Skill tool) for Amazon marketplaces,
sign-in and navigation, and `noon-shared` for noon.

## What you produce

All paths are relative to the task CWD (`reviews/` is task-local run
output, not shared workspace data):

- `reviews/<platform>/<country>/<product_id>.json` — one per product: the
  current rating read off the page this run plus the full review history.
- `reviews/_MANIFEST.json` — per `(platform, country)`, the enumerated
  `expected` product set and the `collected` set with files written.
- `./REVIEW_COLLECT_<YYYY-MM-DD>.md` — a short cover (per-combo totals and
  progress). Pass its path as `result_file` to `vibe_seller_set_task_result`.

Write all of these with the built-in **Write** tool. `reviews/` is inside
your CWD, not behind the `stores/` symlink, so
`vibe_seller_write_workspace_file` is the wrong tool here.

The exact shapes are in [`references/output-spec.md`](references/output-spec.md);
the procedure, selectors and parallelism are in
[`references/collect-quickref.md`](references/collect-quickref.md). Read
both before starting.

## Read-only

You open and read review pages. You never post, reply to, vote on or
report a review, edit a listing, or change anything on Amazon or noon. If
the task asks you to respond to reviews, say that is out of scope.

## Scope

Collect every `(platform, country)` listed in
`stores/<slug>/metadata.json` → `platforms.{amazon,noon}` unless the task
narrows it. That file, not the DB `countries` column, is current.

## Enumerate first, then collect

| Platform | product universe (`expected`) | reviews (newest first) |
|---|---|---|
| **amazon** | All Listings Report per country (load the `amazon-reports` skill) → every ASIN (alias ASINs excluded per site with reason recorded) | `https://www.amazon.<tld>/product-reviews/<asin>/?sortBy=recent` — the `arp` layout (`article.arp-review`, load more `button[data-testid="arp-load-more-reviews"]`; the old `[data-hook=review]` selectors read 0 rows), above 100 reviews one sweep per star. `product_id` = ASIN. |
| **noon** | Seller Center catalog per country (load the `noon-listing` skill), every page → product ids, and each product's `seller_sku` in the same pass | the product page's reviews section, sorted by date. `product_id` = noon product id. |

Some marketplaces render in Arabic or Spanish; extract by structure
(stars, dates, counts), not by English labels, and normalize review
dates to ISO `YYYY-MM-DD` (the `arp` date cell is a localized sentence).

## Ratings are read, never inferred

- Each file's `rating` and `rating_count` come from that product's own
  rating widget on the page you opened this run — on Amazon, not from a
  sibling variant, another country, a previous run, or a file found
  elsewhere on disk. **On noon they are global per product id**: the
  same product shows the same rating, rating count and review bodies on
  `uae-en`, `egypt-en` and `saudi-en` (live-checked 2026-12-21; a
  variant id has no pool of its own — read the parent). One noon read
  of a product can therefore fill every country's file for that id
  (each file keeps its own country's `seller_sku` from that country's
  catalogue), which halves the request count under noon's egress rate
  limit. On amazon.ae / .sa / MX the classic rating hooks
  are gone — read the product's own AUI block (or `/dp/` where the
  reviews page carries no summary); a page-wide aria-label scan reads a
  recommendation card.
- **A page you couldn't read is a gap, not a zero.** Write no file for it
  and leave it out of `collected` — a blank `rating: 0` file looks
  exactly like a genuine zero and overwrites a real rating downstream
  (the genuine-zero shape is `output-spec.md` § `rating`). `no_ratings:
  true` is destructive (it deletes stored reviews downstream): assert it
  only after the identity check and a second read.
- **An alias ASIN is excluded from `expected`**, not written as a zero or
  the target's rating — check `/dp/<asin>` `input#ASIN` first
  (`collect-quickref.md` § Step 2).
- **noon's identity is noon's own:** `product_id` is the noon product id
  and every noon file carries that variant's `seller_sku`
  (`output-spec.md` § File layout).
- **A noon zero needs three proofs** (the read's canonical is this id,
  the ratings API's `count: 0` for the parent sku, and the product's own
  slug-built `customer-reviews/<slug>/<ZID>/` route answering 200 with 0
  cards or 404) — see `references/collect-quickref.md` § noon. If the
  page's canonical points at another id, the product is
  `no_public_page`: no file, out of `expected`.
- noon's header shows "N Ratings" and "M reviews": `rating_count` = N;
  the `reviews` array holds the M written reviews.

## Finishing

Write each product's file and update the manifest before moving on —
the files on disk, not your memory, are the record. When you set the
result, the server checks `reviews/` against the manifest and replies
with anything short; keep the files you have, collect just the gaps,
and set the result again — the loop is
[`collect-quickref.md`](references/collect-quickref.md) § Step 4.

Afterwards, in a scheduled run, write today's ISO date to
`last_review_collect_date` with `vibe_seller_set_schedule_state`. It is for
cross-run reporting only and never skips a product — every run collects
full history.
