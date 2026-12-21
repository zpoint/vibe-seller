# Filling the ad TSVs and writing the report

Shared by `amazon-ads` and `noon-ads`. The columns themselves are in
[`data-contract.md`](data-contract.md); this page covers how to fill
them so they mean the same thing every run, and what the human report
should contain. Scope comes from your declaration
(`vibe_seller_declare_ad_task`), not from this page.

- [Filling the TSVs](#filling-the-tsvs)
- [Shared judgment rules](#shared-judgment-rules)
- [The report](#the-report)
- [Report language](#report-language)

## Filling the TSVs

These files are read by the server, by the execution phase, and by next
week's audit, so the same column has to mean the same thing every time.

**General**

- Tab-separated, header line first, columns named exactly as in
  `data-contract.md`. A pipe- or comma-delimited file reads as one
  column and every figure in it is lost.
- Plain numbers (`12.5`, not `SAR 12.5`, `12.5%` or `1,234`); the
  currency goes in its own `currency` column.
- One row per item — the TSV carries the complete set, never an "other N
  terms" rollup row (they hide exactly the rows a decision might be
  about). In the human report's per-campaign drill block the
  impression-only tail (0 clicks / 0 spend / 0 orders) may be merged into
  one row; such a block must state all three counts: **N** terms
  captured, **M** listed individually, **K** merged impression-only. Every
  term with clicks or spend gets its own row and its own suggestion.
- Search-term text is what the customer typed, or an ASIN in upper case
  (`B0EXAMPLE1`) for a product-page placement. A raw DOM attribute or a
  lower-cased `b0…` string doesn't match the same term in the export.

**Targets table (`TARGETS.tsv`, task dir — every drilled campaign of this run)**

- One row per keyword, product target, or auto-target group (SP Auto: the
  four groups; noon Auto: its auto keyword / auto category groups from
  the Targets sheet). A single row restating the campaign
  total is not a drill — bids, pauses and negatives are decided per
  target. Every row carries `platform`, `country` and `campaign_id`:
  they are how the server replaces that campaign's rows in the store
  table when you call `vibe_seller_sync_ad_tables`.
- Include paused targets that spent in the window. Their spend is part of
  the campaign total; filtering to `state=enabled` makes the targeting
  layer smaller than the search terms it contains, which is impossible
  and sends you looking for a platform defect that isn't there. The rows'
  spend should add up to the campaign's spend in `CAMPAIGNS.tsv`; when it
  doesn't, a state filter is the first suspect.
- `ad_group`: Amazon's `Ad Group Name` (one campaign can have several, and
  bids and negatives are set per group). noon has no ad groups: use the
  SKU and keep it consistent. A blank resolves only while the target sits
  in one ad group of the campaign (`data-contract.md`), so fill it.
- `bid` is the target's own bid, not Amazon's suggested bid (the
  suggested range sits in a different grid cell —
  `mechanics-reading.md` §6).
- `acos` / `roas` come from `spend` and `sales`. When a row has spend and
  no sales, leave `acos` empty and write `roas` `0`: Amazon prints
  `ACOS 0.00` there, which reads as excellent but means every unit of
  spend was wasted.
**Search-terms table (`SEARCH_TERMS.tsv`, task dir — same campaigns)**

- The full set for the window, not the top rows a page shows: Amazon from
  the bulk export's `SP/SB Search Term Report` sheet or the Search Terms
  page's Export CSV; noon from the drill Export in the campaign detail's
  **Campaign Performance** card (`noon-ads` SKILL § 6).
- `source_target`: Amazon's search-term report carries `Keyword Text`
  and `Match Type` on every row, so fill it from there — except where
  the report leaves them empty: a category-targeting row's keyword text
  is empty (use the 「拓展商品投放名称」 / expanded-product-target name
  column), and an auto-target row's source is its group
  (close-match / loose-match / substitutes / complements) with an empty
  match type. noon's Queries sheet has no target column — take
  `source_target` from the console's Customer Queries table `Target`
  column when you read it, otherwise write `—` (`noon-ads` SKILL § What
  an audit produces); a guess would attribute the term to a target that
  may not have caught it.
- `ad_group`: as in the targeting file (noon: the SKU). On Amazon the SP
  campaign sheet's ad-group-name column can be incomplete; the SB
  multi-ad-group sheet carries the full name — dedupe on campaign id +
  keyword id.
- **On Amazon, our own ASIN** appearing as a search term is not a
  competitor term: propose neither harvest (into a keyword) nor negation
  for it. On noon the same holds for our own noon product code,
  including its variant-suffixed form (`noon-ads` SKILL).

**When a column didn't render.** If the clicks column came back empty or
zero while spend did not (Amazon AE's Manual targeting page does this
under load), there is no actual CPC, so there is no bid floor, and the
server refuses a `lower` without one: leave `cpc` empty and propose no
`lower` for that campaign. Raises (based on ROAS), pauses and negates
don't depend on CPC and stay valid. Say in the report which campaign
lost the column.

## Shared judgment rules

These hold on both platforms, whatever the export shape:

- **A negative applies only at the scope where it was added.** On Amazon
  a campaign-level negative covers every ad group in the campaign and an
  ad-group-level one only that group; on noon it is on the campaign. The
  same query can convert in another group — judge each group on its own
  and add the negative at the scope whose traffic it blocks.
- **Check existing negatives before harvesting.** Before proposing a
  query as a new exact keyword, compare it with the negatives already in
  the target ad group **and** at campaign level (same token set): a
  same-string exact negative at either level blocks the new keyword from
  ever serving. Don't propose the harvest while it is blocked — say
  which negative blocks it and have it removed first.
- **Attribution lags on Amazon** (about 14 days to settle on tested
  accounts; noon's is faster): orders in a recent 7-day window can come
  from clicks two or three weeks earlier, so recent orders alone are not
  proof a product is still selling now.
- **Out-of-stock ads differ by platform.** On Amazon an out-of-stock
  listing stops showing, so ads lose impressions; on noon ads can keep
  billing while out of stock. Check inventory before reading zero
  metrics as a bidding problem, and don't apply one platform's rule to
  the other.

## The report

`AD_AUDIT_<YYYY-MM-DD>.md` is for the person who will approve the
changes, reading without the console in front of them. The server
doesn't parse it, so choose the shape that reads best — but every figure
in it should come from the TSVs, so the two never disagree. Each
`ads_tsv.py summary` run prints the audit's arithmetic and saves the
same text to `SUMMARY.txt` beside the TSVs (overwriting the previous
one), so every number in the report has an artifact to answer from.

What it needs:

- **A title and the analysis window** on the first line or two.
- **Assumptions**: margin, target ACOS / ROAS, any store-notes override
  in force, and any instruction of the user's that moved a default
  ("don't cut spend"). When margin is unknown, use the default and say
  `margin assumed 25% (default) — confirm` (see
  [`tuning-recommendation-format.md`](tuning-recommendation-format.md)
  § Missing margin).
- **Per marketplace**: how many campaigns, how many live, how many
  drilled, and totals (spend, sales, orders, ROAS). Name any `blocked`
  campaign and why.
- **Per drilled campaign**: its real name and id, a targeting table with
  the decision next to each row, the search terms that matter (top
  spenders, wasters, converters), and any note on drift since the last
  run. Inactive campaigns get one line each.
- **The proposed changes**, numbered so the user can reply "1, 3, 5" or
  "all of campaign X": every non-`hold` row of `CHANGES.tsv`, with
  current → target bid and the reason. Then, separately, the proposals
  that aren't `CHANGES.tsv` rows (harvest a term as a keyword, budget,
  placement modifier, bidding strategy, pause a campaign).
- **A short summary**: the few highest-impact actions, ordered by impact,
  and what to watch over the next 7–14 days.

Do the in-scope work now rather than deferring it to "next audit" — a
report that says "to be analysed later" leaves the person with nothing
to approve. Two things that look out of reach but aren't: Brand
Analytics (Seller Central → Brands → Brand Analytics) opens without an
OTP, and cross-campaign or cross-platform comparisons for the same SKU
can be done from the TSVs already on disk.

## Report language

Write in the language of the user's request — action words, column
headers, labels, the summary. Text that belongs to the platform (UI
labels, button names, export column names) stays as the platform shows
it, in quotes. Mixing languages in one table makes it harder to scan.

| Action | 中文 | English |
|---|---|---|
| raise a bid | `提高至 <bid>` | `Raise to <bid>` |
| lower a bid | `下调至 <bid>` | `Lower to <bid>` |
| pause a target | `暂停定向词` | `Pause target` |
| hold | `维持` | `Keep` |
| negate a keyword query | `否定关键词（精准\|词组）` | `Negative keyword (exact\|phrase)` |
| harvest a query | `添加为关键词（精准\|词组，建议出价 X）` | `Add as keyword (exact\|phrase, bid X)` |
| negate a product placement | `否定投放` | `Negative target` |
