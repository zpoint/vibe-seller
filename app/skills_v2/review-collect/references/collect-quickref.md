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
  sold in that country is `expected` for `(amazon, <country>)`.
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
   Two layouts are live:

   - **Classic:** `[data-hook=rating-out-of-text]` / `#acrPopover` and
     `[data-hook=total-review-count]` / `#acrCustomerReviewText`, with
     the histogram in `#histogramTable li`.
   - **Customer-reviews portal** (seen on `.sa`, `.ae`, `.com`, `.ca`,
     `.com.mx`): none of the ids above exist. Rating and count share one
     `aria-label` ("4.2 out of 5 stars, 300 ratings", "4.5 de 5
     estrellas, 200 calificaciones"), and the product's own block is the
     one whose `data-csa-c-item-id` names the requested ASIN — a
     carousel card is `data-csa-c-owner="p13n"` with another ASIN. Each
     star's percentage is the **fill bar's inline `width:NN%`** in
     `[data-csa-c-content-id="customerReviews-histogram-<N>Star"]`; every
     star's container also prints all five percentages as text, so "the
     last `NN%` in the container" reads a neighbour's.

   ```bash
   browser-use <<'PY'
   import json
   ASIN = "<asin>"
   print(js(r"""
     var asin = %s;
     var txt = function (e) { return e ? (e.getAttribute('title') || e.textContent).trim() : null; };
     var pick = function (s) { return txt(document.querySelector(s)); };
     var pct = function (r) { var a = r.querySelector('[aria-label]'); var m = a && a.getAttribute('aria-label').match(/(\d+)\s*(%%|percent)/); return m ? Number(m[1]) : null; };
     var rows = Array.from(document.querySelectorAll('#histogramTable li'));  // 5 rows, 5-star first
     var out = {
       title:  pick('#productTitle'),
       rating: pick('[data-hook=rating-out-of-text]') || pick('#acrPopover'),               // "4.1 out of 5"
       count:  pick('[data-hook=total-review-count]') || pick('#acrCustomerReviewText'),   // "200 global ratings"
       histogram: rows.length === 5 ? {5: pct(rows[0]), 4: pct(rows[1]), 3: pct(rows[2]), 2: pct(rows[3]), 1: pct(rows[4])} : null,
     };
     if (!out.rating) {   // portal layout: only a summary inside this ASIN's own block counts
       var own = function (e) { var h = e.closest('[data-csa-c-owner]');
         return !!h && h.getAttribute('data-csa-c-owner') !== 'p13n'
           && (h.getAttribute('data-csa-c-item-id') || asin).indexOf(asin) >= 0; };
       var q = function (s) { return Array.from(document.querySelectorAll(s)); };
       var lab = q('[data-csa-c-content-id*="averageStarRating"] [aria-label]').concat(q('[aria-label]'))
         .filter(own).map(function (e) { return e.getAttribute('aria-label'); })
         .filter(function (s) { return s.indexOf('%%') < 0 && /^\s*[0-5]([.,]\d)?\D+5\D/.test(s); })[0];
       if (lab) {   // numbers in order: rating, 5, count — no wording, so singular and accented forms parse too
         var n = lab.match(/\d[\d.,]*/g);
         out.rating = n[0]; out.count = n.length > 2 ? n[2].replace(/[.,](?=\d{3}\b)/g, '') : null;
         var h = {};
         [5, 4, 3, 2, 1].forEach(function (k) {
           var c = document.querySelector('[data-csa-c-content-id="customerReviews-histogram-' + k + 'Star"]');
           var w = c ? Array.from(c.querySelectorAll('[style*="width"]')).map(function (e) {
             var m = (e.getAttribute('style') || '').match(/width:\s*(\d+(?:\.\d+)?)%%/); return m ? Number(m[1]) : null;
           }).filter(function (v) { return v !== null; }) : [];
           h[k] = w.length ? w[w.length - 1] : null;   // the fill sits inside its 100%% track
         });
         out.histogram = Object.values(h).some(function (v) { return v !== null; }) ? h : null;
       }
     }
     return out;
   """ % json.dumps(ASIN)))
   PY
   ```

   Parse the leading number of `rating` and `count`, and copy `histogram`
   exactly as `rating_histogram` (a 0% star on a small count is how a
   consumer learns a stored review was removed). The five portal values
   should sum to about 100; if they don't, the read picked the wrong
   elements.

   - Rating and count must come together; one without the other means
     the read failed — re-open and retry.
   - The portal summary renders late: poll for it for up to ~30 s and
     reload once before treating it as absent.
   - **All three absent is not yet a zero** — a half-loaded or blocked
     page reads the same (Step 3 lists what a block looks like). Open
     `https://www.amazon.<tld>/dp/<asin>` and require `#productTitle`,
     `document.querySelector('input#ASIN').value` equal to the requested
     ASIN (a dp link can land on a sibling variant), **and the dp page's
     own review section** (`#averageCustomerReviews`, `#customerReviews`
     or a `[data-csa-c-content-id*=customerReviews]` block, or text
     saying the product has no reviews yet). Only then, with still no
     rating, write `rating: 0, rating_count: 0, no_ratings: true`. A
     rate-limited session serves a stripped dp page — title and ASIN
     right, no review section at all — and reading that as a zero once
     wiped real ratings for half a catalog. Anything else (no review
     section, another ASIN, block page, sign-in, timeout) is a gap.

3. **Extract the review blocks and load the whole list.** There is no
   next-page link on either layout: `li.a-last a` is absent, and
   `pageNumber=` / `page=` or the "show more" anchor's own href re-serve
   the same first 10 rows. The list grows by 10 each time
   `a[data-hook=show-more-button]` ("Show 10 more reviews", localized)
   fires. Fire it with a synthetic click event (below; a plain JS
   `.click()` works on some markups, a coordinate click often does
   nothing), then poll the row count; a fire that adds nothing within a
   few seconds is the end of the list.

   ```bash
   browser-use <<'PY'
   import time
   cdp('Emulation.setFocusEmulationEnabled', enabled=True)   # a hidden tab never runs the lazy fetch
   cdp('Page.setWebLifecycleState', state='active')
   count = lambda: js("return document.querySelectorAll('[data-hook=review]').length")
   n, t0 = count(), time.time()
   while time.time() - t0 < 80:          # stay well inside the 120 s wrapper budget
       fired = js("""var a=document.querySelector('a[data-hook=show-more-button]');
         if(!a) return false; a.scrollIntoView({block:'center'});
         a.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window})); return true;""")
       grown = False
       for _ in range(5):
           time.sleep(1); m = count()
           if m > n: n, grown = m, True; break
       if not (fired and grown): break
   total = js("var e=document.querySelector('[data-hook=cr-filter-info-review-rating-count]'); return e ? e.textContent.trim() : null")
   print(n, total)
   PY
   ```

   Keep each `js()` short — one evaluation gets about 5 s — so the loop
   lives in Python, not in an async JS function. Then extract in chunks
   of ~25 rows per `js()`:

   ```bash
   browser-use <<'PY'
   start = 0                             # then 25, 50, … until a chunk comes back short
   rows = js("""
     return Array.from(document.querySelectorAll('[data-hook=review]')).slice(%d, %d).map(function(r){
       var q = function(s){ var e = r.querySelector(s); return e ? e.textContent.trim() : null; };
       return {id: r.id, stars: q('[data-hook=review-star-rating] .a-icon-alt') || q('[data-hook=cmps-review-star-rating] .a-icon-alt'),
               date: q('[data-hook=review-date]'), title: q('[data-hook=review-title] .cr-original-review-content') || q('[data-hook=review-title]'),
               body: q('[data-hook=review-body] .cr-original-review-content') || q('[data-hook=review-body]')};
     });
   """ % (start, start + 25))
   print(len(rows))
   PY
   ```

   Reviews written in another language carry their stars under
   `cmps-review-star-rating`. Use the review's `id` attribute, or a
   stable hash of `author|date|title` when there is none. Count each
   load of 10 into `review_pages_fetched`.

   `[data-hook=cr-filter-info-review-rating-count]` ("80 customer
   reviews") is the **written-review** total — the denominator for "did
   I get every review", and a different number from the global ratings
   count.

4. **Beyond 100 reviews, sweep by star.** The unfiltered list stops at
   100 rows. When the written-review total is above 100, open each star
   on its own:
   `/product-reviews/<asin>/?ie=UTF8&reviewerType=all_reviews&filterByStar=one_star`
   (then `two_star` … `five_star`), each loaded to its end the same way.
   A combined value such as `one_star,two_star` is silently ignored and
   returns the unfiltered list. The five star lists are disjoint, each
   has its own 100 cap, and their sizes sum to the written-review total —
   that sum is the completeness check. At 100 or fewer the newest-first
   list already holds everything; skip the sweep, since every extra page
   spends the rate limit.

5. Non-English storefronts (Arabic, Spanish, …) have the same structure;
   extract by element (star aria values, dated review nodes), not by
   English labels.

### noon (`product_id` = noon product id)

1. Open the product page and read the overall rating and rating count
   from its header — this page, this run. A page that rendered with no
   rating is `rating: 0, rating_count: 0, no_ratings: true`, as on
   Amazon.
2. Scroll to the reviews section, switch the sort to newest/by date
   (find the control on the live page; it moves between redesigns), and
   page or scroll through every review. `rating_count` is "N Ratings";
   the `reviews` array holds the "M reviews" with text. If M > 0 and you
   extracted none, the review cards are there — read them by structure
   (Arabic included) and retry.
3. Write the file with that variant's `seller_sku` from Step 1. Load the
   `noon-shared` skill if the page structure is unfamiliar.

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
- an empty body;
- a short "click the button below to continue shopping" interstitial
  (`form[action*="validateCaptcha"]`; the text is localized, so detect
  the form, not the words);
- a dp page that renders the title but no review section.

None of these is a product with no reviews (that page renders normally
and says so). Before calling a fake 404 the limit, open the ASIN's
`/dp/` page: if dp 404s too, the ASIN is simply not on that storefront —
leave it out of `expected` and say so; if dp renders it, it is the
limit. Then stop the whole sweep, not just the product: send **no**
review-page requests for about an hour — each "is it back yet?" probe
restarts the clock, so stop the workers instead of leaving them polling —
and resume from the files on disk. Clearing cookies or signing in again
does not help. Don't fill the gap from `/dp/` meanwhile: it shows the
rating and a handful of reviews, not the history.

### Waiting on the run

However the sweep is driven — your own `browser-use` calls, a collector
script, or the workers above — the run takes minutes to an hour, and
every model turn spent watching it re-reads your whole context. One run
gets exactly **one** wait; spend no turns on it while it is in flight.

- **A leg that fits in ten minutes** (a handful of products): run it in
  the foreground with Bash `timeout: 600000` — 600000 ms is the Bash
  tool's maximum timeout, which is exactly why anything longer goes to
  the background instead — and let the script print its own summary:
  one call, one turn.
- **Anything longer**: launch the collector in the background (it must
  outlive the Bash timeout), then spend exactly one call on the wait:
  a single foreground `until` loop that blocks until the terminal line
  or the collector's death, with `timeout: 600000` and a short sleep
  inside the loop. If it times out with the run still going, re-arm it
  once — each re-arm is one turn per ten minutes of waiting, which is
  the budget. The collector's contract is a log it writes itself,
  ending in a terminal line (`finished: …`), plus its pid. An example
  of that contract (adapt the names to your own script — don't copy
  these filenames):

  ```bash
  # example: your script writes progress to its log; "finished:" ends it
  nohup python3 my_collector.py > my_collector.out 2>&1 &
  echo $! > my_collector.pid
  ```

  ```bash
  # example — Bash, timeout: 600000 — the ONLY wait for this run
  until grep -q '^finished:' my_collector.log; do
    kill -0 "$(cat my_collector.pid)" 2>/dev/null || { echo "collector process died"; break; }
    sleep 30
  done
  tail -15 my_collector.log
  ```

  The `kill -0` arm matters: a collector that crashed or was stopped must
  end the wait too, or you sleep beside a dead process. Do not end your
  turn while the run is in flight — the runtime's stop gate refuses it
  (stopping would orphan the watcher and finalize the task around a
  live collector), and its "wait in short steps" advice is polling by
  another name; the blocking loop above is the sanctioned single wait.
  A `run_in_background` watcher or a `Monitor` arm costs the same one
  call and its completion notice arrives between your tool calls — arm
  one only when you have real work to fill the time, and its command
  must print nothing until the terminal line, because an event per
  product or a heartbeat every few minutes is the same mistake as
  polling, each event a full-context turn. If a 30-minute Monitor arm
  expires, re-arm it once; don't switch to polling.
- **Subagent workers** already notify you when each returns its result —
  that is the wait. Don't also watch their output files.

While a run is in flight, do not `tail` its log, count files with
`find | wc -l`, or arm a watcher per milestone ("at 20 files…", "at
30…"): a watcher per milestone is a wake-up per milestone. Progress
lives in the log and the files on disk; you read them once, when the run
is over. A rate-limit cool-down (above) is covered by the same single
wait — the collector pauses internally while its process stays alive, so
the watcher holds; only an "is it back yet?" probe of your own spends
turns.

## Step 4 — set the result and fill gaps

Write `./REVIEW_COLLECT_<date>.md` and call
`vibe_seller_set_task_result(result_file="./REVIEW_COLLECT_<date>.md")`. The server
checks the files against the manifest and, if anything is short, replies
with the under-collected combos (with missing ids) and malformed files.

- Keep the existing files and manifest; open only the products listed,
  write them, add them to `collected`, and set the result again.
- Don't rebuild the dataset from memory — the files on disk are the
  record.
- The gap is almost always quantity (`collected < expected`), which only
  collecting more products closes; editing the cover doesn't.

When done, write today's ISO date to `last_review_collect_date` with
`vibe_seller_set_schedule_state`. It is for cross-run reporting only and
skips nothing next run.
