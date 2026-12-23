# Review-collect procedure

- [Step 0 — scope](#step-0--scope)
- [Step 1 — enumerate the product universe](#step-1--enumerate-the-product-universe)
- [Step 2 — collect each product](#step-2--collect-each-product)
- [Step 3 — parallelise](#step-3--parallelise)
- [Step 4 — set the result and fill gaps](#step-4--set-the-result-and-fill-gaps)

The finished dataset's contract is [`output-spec.md`](output-spec.md).
Browser mechanics (heredoc helpers, `--worker N`) are in the
`browser-harness` skill.

## Step 0 — scope

Read `stores/<slug>/metadata.json` → `platforms.{amazon,noon}` and
collect every `(platform, country)` listed unless the task narrows it.

## Step 1 — enumerate the product universe

Get the full product set per combo before collecting any reviews, and
write it as the manifest's `expected` — completeness is measured against
it.

- **Amazon:** download the All Listings Report for each country (load
  the `amazon-reports` skill for the report and download flow). Every ASIN
  sold in that country is `expected` for `(amazon, <country>)` — dedupe
  rows by `asin1`, since the same ASIN can appear twice
  under different seller SKUs. An ASIN
  whose `/dp/<ASIN>` is an **alias** of another listing is excluded from
  `expected` with its reason recorded (see Step 2 — a missing file is
  harmless, leaving an alias in `expected` as a gap is wrong). Variation
  siblings that share one rating pool are **not** aliases — keep every
  one of them (Step 2).
- **noon:** page through the Seller Center catalog to the end (load the
  `noon-listing` skill) and take every product id. In the same pass build
  the full product id → `seller_sku` map: the partner SKU lives only in
  Seller Center — it is not on the public product page, and the page's
  LD+JSON `sku` is the noon product id, not the seller SKU. Collecting it
  now means every noon file carries it on the first submit.

Write `reviews/_MANIFEST.json` with each combo's `expected` filled and
`collected: []` (built-in Write tool; `reviews/` is task-local).

## Step 2 — collect each product

For each product in `expected`: open its reviews sorted newest-first, page
through all history, write `<product_id>.json`, then add the id to that
combo's `collected`. Write each file before moving to the next product —
after context compaction the files on disk are the only reliable record.

Every value comes from a page opened in the browser this run. Don't copy
review JSON from anywhere else on disk (`store-data/`, a backup, another
store, an old manifest), and don't stamp a fresh `collected_at` on data
you didn't read live. A product you can't read this run is a named gap
with no file.

### Amazon (`product_id` = ASIN)

1. **Open the reviews page** in the store's default (Ziniao) session,
   which is normally already signed in:

   ```bash
   browser-use <<'PY'
   new_tab("https://www.amazon.<tld>/product-reviews/<asin>/?sortBy=recent")
   wait_for_load()
   print(page_info())
   PY
   ```

   If it lands on `/ap/signin`, complete sign-in as the `amazon-shared`
   skill describes (Ziniao autofills the account; don't ask the user for
   a password), then reload. If sign-in can't be completed, record the
   ASIN as a gap and say so in the result rather than collecting from a
   degraded page.

2. **Read the rating summary from the product's own widget only.** The
   page also carries other products' star summaries (recommendation
   carousels), and a page-wide `i.a-icon-star` / `.a-icon-alt` lookup
   returns a review row's star on an unrated product (typically `5.0`).
   Two rating-summary families exist; try both, because a missing block
   is not "no rating":

   - **Own AUI block** — the product's own review block:
     `[data-csa-c-owner="CustomerReviews"][data-csa-c-item-id="amzn1.asin.<ASIN>"]`.
     - rating and count, one `aria-label` string, e.g. `"4.5 out of 5
       stars, 1,000 ratings"` / `"3.9de 5 estrellas, clasificaciones de
       200"` (it is the only summary that carries **three** numbers:
       rating, 5, count — a review row's star is just `"5.0 de 5
       estrellas"`). Parse the numbers, not the wording.
     - histogram: the block's links `[aria-label]` (e.g. `"5 stars
       represent 60% of ratings"`), else its
       `[data-csa-c-content-id="customerReviews-histogram-<N>Star"]`
       containers — read the **last** percentage in a container's text
       (on this layout it is that star's own; an older note about
       reading a neighbour's came from a different markup, dated
       observation 2026-12).
     - identity: the block's `data-csa-c-item-id` **and** the canonical
       `link[rel=canonical]` (`…/portal/customer-reviews/<ASIN>` — a
       canonical naming another ASIN means the page is about a sibling,
       discard).
   - **Classic hooks** — `[data-hook=rating-out-of-text]` / `#acrPopover`,
     `[data-hook=total-review-count]` / `#acrCustomerReviewText`,
     histogram `#histogramTable li` (percentage in each row's
     `[aria-label]`). These are absent on some storefronts/skins (seen
     on ae/sa and MX in Dec 2026 on `/product-reviews/` and `/dp/`);
     the rating then lives in the own AUI block or on the product's own
     `/dp/` page. On a classic page, require the requested ASIN to be
     the canonical when the page carries one.

   Never scan the page for any `[aria-label]` summary: recommendation
   cards are `data-csa-c-owner="p13n"` carrying **another** ASIN's score
   (a product with no rating block of its own leaves only those cards —
   reading one writes another product's 4.5★ / 1,000 onto the listing).
   Filter by owner/item-id (or by the canonical).

   ```bash
   browser-use <<'PY'
   import json
   ASIN = "<asin>"
   print(js(r"""
     var asin = %s;
     var out = {title: null, rating: null, count: null, histogram: null};
     var pick = function (s) { var e = document.querySelector(s); return e ? (e.getAttribute('title') || e.textContent || '').trim() : null; };
     out.title = pick('#productTitle');
     var canon = (document.querySelector('link[rel=canonical]') || {}).href || '';
     var canonOk = !canon || canon.indexOf(asin) >= 0;
     var own = document.querySelector(
       '[data-csa-c-owner="CustomerReviews"][data-csa-c-item-id="amzn1.asin.' + asin + '"]');
     if (own) {
       var labels = [].slice.call(own.querySelectorAll('[aria-label]'))
         .map(function (e) { return e.getAttribute('aria-label'); });
       var num = function (s) {
         var n = s.match(/\d[\d.,]*/g) || [];
         // language-neutral: rating (0-5), the 5-scale, then the count
         if (n.length < 3 || !/^[0-5]([.,]\d+)?$/.test(n[0]) || !/^5([.,]0+)?$/.test(n[1])) return null;
         return {rating: n[0], count: n[2].replace(/[.,](?=\d{3}\b)/g, '')};
       };
       for (var i = 0; i < labels.length && !out.rating; i++) {
         if (/(represent|%%)/.test(labels[i])) continue;
         var p = num(labels[i]); if (p) { out.rating = p.rating; out.count = p.count; }
       }
       var h = {};
       [5, 4, 3, 2, 1].forEach(function (k) {
         var pct = null;
         for (var j = 0; j < labels.length && pct === null; j++) {
           var mm = labels[j].match(/^\s*(\d+)\D.*?(\d+)\s*%%/);
           if (mm && Number(mm[1]) === k) pct = parseInt(mm[2], 10);
         }
         if (pct === null) {
           var c = own.querySelector('[data-csa-c-content-id="customerReviews-histogram-' + k + 'Star"]');
           var w = c ? (c.innerText.match(/(\d+)\s*%%/g) || []).map(function (x) { return parseInt(x, 10); }) : [];
           if (w.length) pct = w[w.length - 1];
         }
         if (pct !== null) h[k] = pct;
       });
       if (Object.keys(h).length) out.histogram = h;
     }
     if (!out.rating && canonOk) {   // classic hooks
       var g = function (s) { var e = document.querySelector(s); return e ? (e.getAttribute('title') || e.textContent || '').trim() : null; };
       out.rating = g('[data-hook=rating-out-of-text]') || g('#acrPopover');
       out.count = g('[data-hook=total-review-count]') || g('#acrCustomerReviewText');
       var rows = [].slice.call(document.querySelectorAll('#histogramTable li'));
       out.histogram = rows.length === 5 ? rows.map(function (r) {
         var a = r.querySelector('[aria-label]'); var m = a && a.getAttribute('aria-label').match(/(\d+)\s*(%%|percent)/);
         return m ? parseInt(m[1], 10) : null; }) : null;
     }
     out.canonical = canon;
     return out;
   """ % json.dumps(ASIN)))
   PY
   ```

   Parse the leading number of `rating` and `count` (keep the decimal
   comma: `4,3` → `4.3`), and copy `histogram` exactly as
   `rating_histogram` (a 0% star on a small count is how a consumer
   learns a stored review was removed; integers only — never map a
   `"NN%"` string with `Number()`, it becomes `NaN`). The histogram
   values should sum to about 100; if they don't, the read picked the
   wrong elements.

   - Rating and count must come together; one without the other means
     the read failed — re-open and retry.
   - The summary renders late: poll for it for up to ~30 s and reload
     once before treating it as absent.
   - **All three absent is not yet a zero.** Open
     `https://www.amazon.<tld>/dp/<asin>` and check, in this order:
     1. **Identity first**: `document.querySelector('input#ASIN').value`
        must equal the requested ASIN. A **different** `input#ASIN`
        means this is an **alias** ASIN: never write the target's rating
        onto it and never write a zero for it. Exclude the alias from
        `expected` with its reason recorded — `/dp/` `#productTitle`
        differing from the listings report's `item-name` = "not sold
        here"; a matching title = a duplicate of a live listing whose
        rating and reviews are carried by the sibling. Aliases are judged
        per site and re-judged every round.
     2. Then require the dp page's **own** review section
        (`#averageCustomerReviews`, `#customerReviews`, the own AUI block
        above, or text saying the product has no reviews yet) and still
        no rating summary. Only then write `rating: 0, rating_count: 0,
        no_ratings: true` — and only after a second read of the product's
        own page confirms it. `no_ratings: true` makes the downstream
        sync **delete** the product's stored ratings and comments; a
        zero without it only means "nothing measured". A wrongly asserted
        zero is destructive; a missing file is harmless.
     3. Anything else (no review section, another ASIN, block page,
        sign-in, timeout) is a gap. A rate-limited session serves a
        stripped dp page — title and ASIN right, no review section at
        all — and reading that as a zero once wiped real ratings for half
        a catalog. An alias's `/product-reviews/` can also answer with a
        near-empty body; that is not a storefront block. A block makes the
        portal read fail **and** the `/dp/` read fail too — a `/dp/` that
        renders (even with another ASIN's title) means the storefront is
        answering.

     **Variation siblings are not aliases.** A variation family shares one
     rating pool — the same rating, rating count and review ids — while
     each child's own `/dp/` renders itself (`input#ASIN` matches the
     request). Keep every sibling in `expected`; never drop one or write
     `no_ratings` for it, which would wipe a live ASIN's ratings
     downstream. A child's `/dp/` landing on a sibling is not "not sold
     here" unless the rendered `#productTitle` also differs from the
     listings report's `item-name`.

3. **Extract the review blocks and load the whole list.** Two list
   layouts are live, and stale selectors read **0 rows** — which looks
   like "no reviews" and silently ships an empty history. Check the row
   count after the page renders; 0 rows on a rendered page is a gap,
   never a zero.

   - **arp list** (rows `article.arp-review`, seen on US/CA/MX/BR/ae/sa in
     Dec 2026): `id="arp-review-<REVIEWID>"`,
     `data-review-id="<REVIEWID>"`; author
     `.arp-review-author .a-profile-name`; stars `.arp-stars [aria-label]`
     (or `[role=img][aria-label]`); title `.arp-review-title-content`;
     date `.arp-review-date`; verified `.arp-verified` present; body
     `.arp-review-body`. Load more:
     `button[data-testid="arp-load-more-reviews"]` — it only reacts to a
     JS `.click()` (a coordinate click does nothing) and the rows append
     after a few seconds, so a short growth check reads "no growth" and
     can stop the sweep early. There is no next-page link (`li.a-last a`
     is absent; `pageNumber=` re-serves the same page). The arp page
     carries no `input#ASIN` — only `/dp/` proves identity.
   - **classic list**: rows `[data-hook=review]`, load more
     `a[data-hook=show-more-button]` fired with a synthetic click event.

   ```bash
   browser-use <<'PY'
   import time
   cdp('Emulation.setFocusEmulationEnabled', enabled=True)   # a hidden tab never runs the lazy fetch
   cdp('Page.setWebLifecycleState', state='active')
   ROWS = 'article.arp-review, [data-hook=review]'
   count = lambda: js("return document.querySelectorAll('%s').length" % ROWS)
   FIRE = """var b=document.querySelector('button[data-testid="arp-load-more-reviews"]');
     if(b){ b.scrollIntoView({block:'center'}); b.click(); return 'arp'; }
     var a=document.querySelector('a[data-hook=show-more-button]');
     if(a){ a.scrollIntoView({block:'center'});
       a.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window})); return 'old'; }
     return null;"""
   n, t0 = count(), time.time()
   while time.time() - t0 < 80:          # stay well inside the 120 s wrapper budget
       fired = js(FIRE)
       grown = False
       for _ in range(6):                # arp rows append after ~3 s
           time.sleep(1); m = count()
           if m > n: n, grown = m, True; break
       if not (fired and grown): break
   total = js(r"""var e=document.querySelector('.arp-review-count, [data-hook=cr-filter-info-review-rating-count]');
     if(e) return e.textContent.trim();
     var t=(document.body.innerText||'').match(/(\d[\d,]*)\s+(?:matching\s+)?customer reviews/);
     return t?t[0]:null""")
   print(n, total)
   PY
   ```

   **Written-review total.** Read `.arp-review-count` first (present on
   some storefronts, e.g. MX/US in the 2026-12 sessions), else the
   classic `[data-hook=cr-filter-info-review-rating-count]`. On ae/sa the
   arp list instead prints it in a leaf span ("N customer reviews" /
   "N matching customer reviews"); when neither hook exists, take the
   leading integer of that leaf summary by structure rather than an
   English-only phrase.

   Keep each `js()` short — one evaluation gets about 5 s — so the loop
   lives in Python, not in an async JS function. Then extract in chunks
   of ~25 rows per `js()`; read each row's attributes per layout:

   ```bash
   browser-use <<'PY'
   start = 0                             # then 25, 50, … until a chunk comes back short
   rows = js("""
     return Array.from(document.querySelectorAll('article.arp-review, [data-hook=review]')).slice(%d, %d).map(function(r){
       var q = function(s){ var e = r.querySelector(s); return e ? e.textContent.trim() : null; };
       var arp = r.classList.contains('arp-review');
       if (arp) {
         var st = r.querySelector('.arp-stars [aria-label], .arp-stars [role=img][aria-label]');
         return {id: r.getAttribute('data-review-id') || r.id, stars: st ? st.getAttribute('aria-label') : null,
                 date: q('.arp-review-date'), title: q('.arp-review-title-content'), body: q('.arp-review-body'),
                 verified: !!r.querySelector('.arp-verified')};
       }
       return {id: r.id, stars: q('[data-hook=review-star-rating] .a-icon-alt') || q('[data-hook=cmps-review-star-rating] .a-icon-alt'),
               date: q('[data-hook=review-date]'), title: q('[data-hook=review-title] .cr-original-review-content') || q('[data-hook=review-title]'),
               body: q('[data-hook=review-body] .cr-original-review-content') || q('[data-hook=review-body]')};
     });
   """ % (start, start + 25))
   print(len(rows))
   PY
   ```

   **Normalize the date to ISO.** On the arp list `.arp-review-date` is
   a localized sentence (e.g. `"Comentado en México el 1 de enero de
   2026"`, `"Reviewed in the United Arab Emirates on 2 January 2026"`).
   Parse it with the storefront's own month names into `YYYY-MM-DD`
   **before** writing — the contract and the downstream sync understand
   only ISO, and a verbatim sentence writes every `review_date` as NULL.
   Use the row's review id (`data-review-id` / `arp-review-<id>`), or a
   stable hash of `author|date|title` when there is none. Count each load
   of 10 into `review_pages_fetched`. Keep the written-review total next
   to the rows you captured — it is the denominator for "did I get every
   review", and a different number from the ratings count.

4. **Beyond 100 reviews, sweep by star.** The unfiltered list caps at
   100 rows. When the written-review total is above 100, open each star
   on its own:
   `/product-reviews/<asin>/?ie=UTF8&reviewerType=all_reviews&filterByStar=one_star`
   (the arp page also renders these as links
   `/portal/customer-reviews/<ASIN>/ref=acr_dp_hist_<N>?…filterByStar=<n>_star&reviewerType=all_reviews`).
   A combined value such as `one_star,two_star` is silently ignored and
   returns the unfiltered list. The five star lists are disjoint, each
   has its own 100 cap, and their sizes sum to the written-review total.
   A bucket above 100 keeps a known tail (e.g. 250 five-star reviews → 100
   captured) — record the page's own total and the shortfall rather than
   claiming completeness. At 100 or fewer the newest-first list already
   holds everything; skip the sweep, since every extra page spends the
   rate limit.

5. Non-English storefronts (Arabic, Spanish, …) have the same structure;
   extract by element (star aria values, dated review nodes), not by
   English labels, and normalize their date words too.

### noon (`product_id` = noon product id)

Noon's storefront page behaviour, from live collections 2026-12-12..21:

1. **Identity is the canonical product id.** The product page's
   `<link rel=canonical>` carries the id. Judge in order: canonical id
   equals the requested parent id → this is the product; canonical is a
   slug only → compare the `h1` with the catalogue title (normalised); a
   different id → **`no_public_page`**: record it with that reason,
   exclude it from `expected`, and write no file (for an id with no
   public listing noon answers another product's complete 200 page).
2. **Read rating and count** from the page header — "N Ratings" and "M
   reviews" (the written ones). The rating count has two forms: the
   number (`263 ratings`, `1,479 تقييم`) and the spelled-out 1–10 after
   the word (`تقييم واحد` = 1, `تقييمين` = 2, `خمسة تقييمات` = 5, `one
   rating`) — handle both, a digits-only regex leaves the count empty.
   The histogram is two parallel lists: `[class*=_rowRating_]` (stars
   5→1) and `[class*=_rowValue_]` (percentages), paired by index.
3. **The review route is built from the product's own canonical slug:**
   `https://www.noon.com/<locale>/customer-reviews/<slug>/<ZID>/`
   (`?page=N&review_sort=time` = newest first). The PDP has **no
   `a[href*=customer-reviews]` anchor** (the entry is a button), so "no
   link" is not "no reviews" — build the URL. A bare
   `customer-reviews/<ZID>/` (no slug) answers "Something went wrong"
   for every id, and a wrong slug's 404 is identical to a review-less
   product — the route proof is only meaningful on the product's own
   slug.
4. **A zero needs three proofs.** noon's SSR renders "no ratings yet"
   when it is rate-limited. Write a zero (and `no_ratings: true`) only
   when: (1) the read's canonical is this id; (2) `POST
   /_vs/mp/mp-trust-api/product-ratings/sku/seo/get` with
   `{"sku":"<parent id>"}` returns `count: 0` (the `count` key present;
   a response **without** a `count` field means "no public page", not
   zero); (3) the product's own `customer-reviews/<slug>/<ZID>/` route
   answers 200 with 0 cards, or 404s. The API answers a sample (≤5
   reviews, no ids) for the **parent** sku only — a variant sku or PSKU
   returning `{count: 0}` means "no pool of its own", not zero. If the
   three do not agree, it is a gap: write no file and retry.
   `no_ratings: true` is the only artifact that deletes stored reviews;
   a missing file deletes nothing.
5. **Page through every review** with `review_sort=time` until the cards
   run out (read the declared total in `[class*=_reviewTopicInner_]`).
   Card `[class*=_noonReviewItem_]`; body = the `[class*=_text_]` inside
   `_reviewDesc_` (the `_measure_` block is the "More" button — taking
   the whole block appends "More" and changes the review hash); stars =
   `span[style*="--star-color:"]` with a hex colour; date
   `[class*=_ratedDate_]`. noon exposes no review id: dumps carry
   collector-made hashes, so reuse the previous round's ids by (author,
   date, body prefix) rather than changing the hash recipe.
6. **The empty shell is intermittent.** Retry another page number and
   `&review_sort=time` before calling a product empty; a `js()` timeout
   looks like the same shell — retry it. A same-origin fetch must accept
   only HTTP 200 (a 404 returns a ~380k-character generic page).
7. **Rate limits are egress-level and sudden.** ~2 products/min is fine
   at first, then the whole domain answers `ERR_HTTP2_PROTOCOL_ERROR`
   (curl 000); new tabs, worker slots and browsers fail the same way;
   it recovers after ~45–50 min of quiet. The store's aux browser may be
   a second egress. The PDP is ~600 KB and can take up to 75 s (use a
   long budget); fetch review pages 4 at a time inside the page.
8. Write the file with that variant's `seller_sku` from Step 1. Load the
   `noon-shared` skill if the page structure is unfamiliar.

**Ratings are global per product id.** The same product id answers the
same rating, rating count and review bodies on `uae-en`, `egypt-en` and
`saudi-en` (live-checked 2026-12-21 — the ratings API and the PDP agree;
a variant id has no pool of its own, read the parent). Read it once and
fill every country's file for that id (each file keeps its own country's
`seller_sku`). The SA locale can answer Access Denied in the browser from
another country's egress while the ratings API on that origin still
answers 200 with the same numbers.

## Step 3 — parallelise

To collect several products at once, run subagents that each drive the
browser with their own slot, `browser-use --worker N` (you assign the
numbers; see `browser-harness` § Parallel subagents). Give each worker a
disjoint list of products and have it write the product files itself;
you update the manifest.

Start with 2 workers and raise toward 4–6 only while it stays stable.
The platform's anti-bot limits are the real ceiling: at the first
CAPTCHA, throttle page or run of empty extracts, lower the count and add
a pause between products. If a worker's tab wedges (empty `js()` reads,
a hanging page), re-open the product with a fresh `new_tab(...)` and
retry rather than dropping it.

**Amazon's limit rarely looks like a CAPTCHA.** After a few hundred
review-page requests in a short window, the session's review pages
start answering in one of these ways while `/dp/` pages still open:

- "The Web address you've entered is not a functioning page on our
  site" — a fake 404, on every `/product-reviews/` and portal URL;
- an empty body (also what an alias's portal page can answer — check the
  `/dp/` identity first);
- a short "click the button below to continue shopping" interstitial
  (`form[action*="validateCaptcha"]`; the text is localized, so detect
  the form, not the words) — this shape also replaces `/dp/`, so a
  restored dp page is not a witness for the review endpoint;
- a dp page that renders the title but no review section.

None of these is a product with no reviews (that page renders normally
and says so). A **block** makes the portal read fail **and** the `/dp/`
read fail too; an alias fails for one ASIN while its neighbours read
fine. Before calling a fake 404 the limit, open the ASIN's `/dp/` page:
if dp 404s too, the ASIN is simply not on that storefront — leave it out
of `expected` and say so; if dp renders with the requested `input#ASIN`,
it is the limit. The limit is counted per exit IP per request (~5
req/min safe; ~48/min trips it within minutes), so Amazon storefronts
behind one egress (e.g. AE and SA) share this budget — run them
serially, and give parallel workers **one shared token bucket** with the
lock held across the wait so they do not wake together. A soft block can
be per storefront (one site keeps serving while another fake-404s); stop
the whole sweep, not just the product: send **no** review-page requests
for about 90 min — the measured cooldown is ~90 min, and each "is it
back yet?" probe restarts the clock, so stop the workers instead of
leaving them polling — and resume from the files on disk. Clearing
cookies or signing in again does not help. Don't fill the gap from
`/dp/` meanwhile: it shows the rating and a handful of reviews, not the
history — a collector that does so ships a correct rating with a
truncated history.

## Step 4 — set the result and fill gaps

Write `./REVIEW_COLLECT_<date>.md` and call
`vibe_seller_set_task_result(result_file="./REVIEW_COLLECT_<date>.md")`. The server
checks the files against the manifest and, if anything is short, replies
with the under-collected combos (with missing ids) and malformed files.

- Keep the existing files and manifest; open only the products listed,
  write them, add them to `collected`, and set the result again.
- The gap is almost always quantity (`collected < expected`), which only
  collecting more products closes; editing the cover doesn't.

When done in a scheduled run, write today's ISO date to
`last_review_collect_date` with `vibe_seller_set_schedule_state`. It is for
cross-run reporting only and skips nothing next run.
