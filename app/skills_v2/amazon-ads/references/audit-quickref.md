# Ad audit — the procedure

Shared by `amazon-ads` and `noon-ads`. File names, paths and columns
are defined once in [`data-contract.md`](data-contract.md); this page
says how to produce them. Load other references only when a step points
to them.

## Quick reference

Everything an audit owes, on one screen — the full procedure below
explains each part. All files live in the task dir (your CWD), are
tab-separated with a header line first, and carry plain numbers
(`12.5`, never `SAR 12.5`, `12.5%` or `1,234`). Columns are matched by
name; extra columns are fine, a missing one makes the file unreadable.

```
CAMPAIGNS.tsv      platform country campaign_id name type state currency window_start window_end spend clicks orders sales drill_status note
TARGETS.tsv        platform country campaign_id ad_group target match_type state bid currency clicks spend orders sales acos roas
SEARCH_TERMS.tsv   platform country campaign_id ad_group search_term source_target match_type currency clicks spend orders sales roas
CHANGES.tsv        platform country campaign_id ad_group target match_type action current_bid target_bid acos roas cpc reason
EXECUTION_LOG.tsv  campaign_id ad_group target match_type action from_bid to_bid applied_at
```

Task-dir files are written with your normal file tools (Write, Bash) —
you are the only writer there. The `vibe_seller_*_workspace_file`
tools are for `stores/` and `knowledge/` only; `store-data/<slug>/ads/`
is written by the server alone. The other tools an audit calls, in the
order it needs them:

| When | Tool |
|---|---|
| before any browser action | `vibe_seller_declare_ad_task` |
| drilling done, before deciding | `vibe_seller_sync_ad_tables` (once) |
| the user states a standing standard | `vibe_seller_append_workspace_file` / `vibe_seller_edit_workspace_file` → `stores/<slug>/notes.md` |
| report written, TSVs checked | `vibe_seller_set_task_result(result_file=...)` |

Before submitting, check every TSV you wrote in one round instead of
re-reading them by hand, and get the audit's arithmetic from the
summary rather than re-deriving it:

```bash
python3 .claude/skills/amazon-ads/scripts/ads_tsv.py validate \
  CAMPAIGNS.tsv TARGETS.tsv SEARCH_TERMS.tsv CHANGES.tsv
python3 .claude/skills/amazon-ads/scripts/ads_tsv.py summary \
  [--set margin=40 --because "the user's words for this task"]
```

1. [Declare, then read the menu](#1-declare-then-read-the-menu)
2. [Pin the window](#2-pin-the-window)
3. [Enumerate every campaign → CAMPAIGNS.tsv](#3-enumerate-every-campaign--campaignstsv)
4. [Drill each live campaign → this run's TARGETS.tsv / SEARCH_TERMS.tsv](#4-drill-each-live-campaign--this-runs-targetstsv--search-termstsv)
5. [Decide → CHANGES.tsv](#5-decide--changestsv)
6. [Write the report and submit](#6-write-the-report-and-submit)
7. [PDF copy](#7-pdf-copy)

## 1. Declare, then read the menu

Call `vibe_seller_declare_ad_task` first (`amazon-ads` SKILL §0 explains
kind and scope). The server then writes `./AUDIT_TARGETS.json`:
`{"combos": [{"platform": "amazon", "country": "SA"}, …]}`, every
marketplace the store is configured for. Your declaration picks what you
owe from that menu: the combos you declared, or all of them if you
declared none. Stay inside the declaration even when the menu is longer —
auditing marketplaces the user didn't ask about is work nobody wanted. If
you think the scope is wrong, say so in the result.

An empty menu (`"combos": []`) means the store has no marketplace
configured. Audit the one marketplace the console shows (its switcher,
else its currency) under this skill's platform. Leave store settings and
`metadata.json` alone.

## 2. Pin the window

Default: last 30 days, unless the user named another (the skill's
"Pin the window" rule owns the every-page part). Write down the exact
start and end dates; they go
into `window_start` / `window_end`.

Check an export's window before trusting its metrics. Amazon's bulk file
is named `bulk-<entity>-<START>-<END>-<epoch>.xlsx`, and Campaign
Manager's date picker defaults to two days. **The export's end date is
the next day's 00:00** — a range printed `2026-11-01 – 2026-11-30`
covers Nov 1–30, not Dec 1. On a two-day window sales haven't attributed
yet, so spend with zero sales looks like ACOS 0 — that is "no data yet",
not "great". Generate a fresh export when the file doesn't span your
window; if one job sits in `Downloading`, see
[`mechanics-reading.md`](mechanics-reading.md) § 2 (queue a second
identical job and take whichever lands first).

The newest available ad data can stop about **two days back** (on
tested accounts). When the window hasn't advanced since the previous
run, say the data hasn't advanced yet — don't re-propose the same
changes.

## 3. Enumerate every campaign → CAMPAIGNS.tsv

Get the full list for each owed marketplace before drilling anything.

**The console's own ALL count settles how much there is.** An audit
owes every campaign — paused and archived ones included — so the
number to reach is the `All N` of the `Live N / All N` chip, or the
grid's `aria-rowcount` with no status filter applied; a `Live N` alone
is a filtered view that under-counts what you owe. Follow the
console's own pagination (the "Load more" link, the next page) until
the rows you have reach the ALL count, and stop there. Do not probe
for more: endpoints the console never showed you (`?page=3` past the
last page, `?status=paused`, a JSON `/api/…` variant) are not
coverage, and a page that answers 200 with an empty or repeated table
has sent audits chasing campaigns that do not exist. When your count
disagrees with the totals line, re-read the list you already have with
its filters cleared — the campaign-search box and the status filter,
exactly how in [`mechanics-reading.md`](mechanics-reading.md) §1 —
before anything else.

**Amazon.** Open Campaign Manager through the in-page menu. Clear the
campaign-search box with a real click on its ✕ and clear the status
filter (`mechanics-reading.md` §1), then note the grid's `aria-rowcount` — the
account's true total. Enumerate from the Bulk Operations export, not the
grid or its inline Export button (`mechanics-reading.md` §2). Reuse the newest
existing `bulk-*.xlsx` if its window covers yours; otherwise request a
fresh one with the search-term boxes ticked, so the same workbook carries
the `SP Search Term Report` / `SB Search Term Report` sheets you need in
step 4. Tick **both** the SP and SB search-term datasets in that one
export so targeting and search-term layers come from the same file and
window. `python3 .claude/skills/amazon-ads/scripts/ads_bulk.py scope
<export> --platform amazon --country <CC>` prints the enabled campaign
ids and their count — a quick cross-check that every live campaign has a
row. Per-country accounts need one export per country.

**noon.** The Campaigns tab is a lazy-loaded inner-scroll table. Read the
`Live N` / `All N` chip, scroll the list's own container until the
`/campaign/details/` link count stops growing and equals the chip, and
enumerate live — a leftover export under-counts. Selectors and snippet:
the `noon-ads` skill (campaign enumeration).

**Writing `CAMPAIGNS.tsv`** (task dir). One row per campaign, inactive
ones included, with the campaign's real name — the console shows one on
every row and the export carries `Campaign Name`; a reader can't act on
a bare id. `state` is the console's own state. `drill_status`:

- `drilled` — rows for it in this run's `TARGETS.tsv` /
  `SEARCH_TERMS.tsv` (step 4);
- `inactive` — not live in the window, not drilled;
- `blocked` — live but you could not read it; `note` says why.

Every live campaign ends as `drilled` or `blocked`. A paused campaign
that spent inside the window may be drilled too — its spend is part of
the period. A marketplace with no campaigns gets one row with an empty
`campaign_id` and a `note`. Write the file as you enumerate and update
`drill_status` as you go, so progress survives context compaction.

Auditing a subset on purpose (the declaration names campaigns) is fine:
list those campaigns.

## 4. Drill each live campaign → this run's TARGETS.tsv / SEARCH_TERMS.tsv

A drill is two layers on the same window: every target (keyword, product
target, auto-target group) and the full search-term set. Both files are
this run's `TARGETS.tsv` / `SEARCH_TERMS.tsv` in the TASK dir (your CWD),
one file per run covering every campaign you drilled — write them with
your normal tools. Write rows right after drilling each campaign, before
the next — a long audit gets compacted, and only what is on disk
survives. When drilling is done, before deciding, call
`vibe_seller_sync_ad_tables` once: it merges this run's tables into the
store's. The dir holds only the three server-written tables and
refuses your writes (see the top of this file).

How to fill the columns (paused targets included, `ad_group`,
`source_target`, zero-sales rows, missing clicks): [`output-spec.md`](output-spec.md)
§ Filling the TSVs. What to look at on each tab:
[`tuning-workflow.md`](tuning-workflow.md).

Sources, in order of preference:

- **Amazon:** the bulk export from step 3. Targets come from the keyword
  / product-targeting rows, search terms from the `SP/SB Search Term
  Report` sheets, both filtered by `Campaign ID` — one file for both
  layers means the windows match by construction. Fallback per campaign:
  the Search Terms page's Export CSV with the date range set first (the
  grid shows about 13 rows). Sponsored Display has no search-term
  report; write the header-only file and say so in the report.
- **noon:** the Targets tab (Manual) and the Customer Queries tab's
  Export (the on-page table shows only the top 15). Details in
  `noon-ads`.

**Check the layers add up before moving on.** Search terms are part of
the targeting spend. The server checks, on both platforms:

- search-term spend is at least `noon_reconcile_floor` (0.85) of the
  targeting total — below that is a gap;
- search-term spend is at most `1 + reconcile_tolerance` (1.15) times
  the targeting total — above that is a contradiction;
- the targeting total matches the campaign's spend in `CAMPAIGNS.tsv`
  within `reconcile_tolerance` of it (or 1.00, whichever is larger) — a
  larger difference is a contradiction.

What to do when they don't:

- Search terms short of the targeting total: the capture is incomplete or
  the windows differ — re-pin both and recapture (noon: use the Export).
- Search terms above the targeting total: impossible for one campaign.
  The usual cause is a `state=enabled` filter that dropped paused targets
  from the targeting layer; otherwise two campaigns' figures were joined
  under one id. Re-read both layers for the same `Campaign ID`.
- If it still won't reconcile, mark the campaign `blocked` with the
  numbers in `note`, and propose no bid changes for it.

**Compare with last run before deciding.** The server's tables —
`store-data/<slug>/ads/TARGETS.tsv` and `CHANGE_LOG.tsv` — are
read-only for you and can hold thousands of rows: look up only the
campaigns and targets you are deciding on (grep / awk / a few lines of
Python), never read the whole file. A bid or state that differs from
`TARGETS.tsv` with no `CHANGE_LOG.tsv` row behind it means someone
changed it outside these runs; mention it in the report. A target with
a `CHANGE_LOG.tsv` row inside `change_cooldown_days` (default 7) is
held, with the date in its `reason`.

## 5. Decide → CHANGES.tsv

**The arithmetic is the script's; the judgment and the numbers you
report are yours.** After drilling and the sync, run the summary —
it prints the window, store totals, AOV, each row's ACOS / ROAS / CPC
with its minimum bid, the reconciliation ratios, and the resolved
thresholds, so step 5 works from printed numbers instead of
re-deriving them by hand:

```bash
python3 .claude/skills/amazon-ads/scripts/ads_tsv.py summary \
  [--set margin=40 --because "the user's own words"]
```

A value the user stated **for this task** goes in with `--set`, carrying
their words — and nothing else does: when the user states it as their
standard ("from now on"), write the `key: value` line in
`stores/<slug>/notes.md` first, then re-run the summary WITHOUT
`--set`: the threshold resolves from the notes line, and the output's
provenance names it (`[notes line …]`) — the place the standard now
lives, for this run and every later one. The summary writes its output
beside the TSVs as `SUMMARY.txt` on every run (overwriting the previous
one) as well as printing it — every number in the report then
has an artifact to answer from. Every threshold and the margin in the
output carries where it came from — a default, a line in the store's
notes, or this task. A figure that rests on a default or an assumption
is said as such in the report. When the user questions a number, answer
from that provenance and offer to change it where it lives: for this
task only, or — when they state it as their standard — as a
`key: value` line in `stores/<slug>/notes.md` through the workspace
file tools ([`data-contract.md`](data-contract.md) § Store rules).

If the summary fails or its output contradicts the data, find out why
before using it: re-read the input it names, or fix the script for
this run and record what was wrong in `knowledge/skills/amazon-ads.md`
— the shipped skill tree is read-only, and that correction file is
where this install records corrections to it (the system context
names the ones that exist). Never paper over a failing script with
hand-computed numbers.

Then apply [`tuning-recommendation-format.md`](tuning-recommendation-format.md)
to every drilled row, using the store's thresholds
([`tuning-thresholds.md`](tuning-thresholds.md), overrides in
`stores/<slug>/notes.md`) and what the user said for this task (a
margin, a goal, a row to leave alone). Write one `CHANGES.tsv` row
(task dir) per proposed change, with the row's `acos`, `roas` and actual
`cpc` so the reasoning can be checked. Add a `hold` row when the hold
itself needs explaining — a high-ROAS row you are not raising, or a
target inside its cooldown — with the reason. Columns and the store
rules the server checks: [`data-contract.md`](data-contract.md).

Mapping to `action`:

| Decision | `action` | Notes |
|---|---|---|
| raise / lower a target's bid | `raise` / `lower` | `target_bid` required |
| pause a target | `pause` | |
| negate a search term or product placement | `negate` | `target` = the term or ASIN; `match_type` = `exact` / `phrase` for keyword negatives, the placement type otherwise |
| keep, with a reason worth recording | `hold` | |

Proposals that don't fit a target row — harvesting a search term as a
new keyword, a budget or placement-modifier change, a bidding-strategy
switch, pausing a whole campaign — go in the report as a separate list
for the user to approve, not in `CHANGES.tsv`.

An `investigate` task writes no `CHANGES.tsv` rows other than `hold`.

## 6. Write the report and submit

Write `AD_AUDIT_<YYYY-MM-DD>.md` in the task dir, for the person
([`output-spec.md`](output-spec.md) § The report). Check the TSVs in
one round — the quick reference's `ads_tsv.py validate` — then call
`vibe_seller_set_task_result(result_file="./AD_AUDIT_<date>.md")` — the
file, not a summary.

A standard the user states for every run ("a keyword is only protected
from bid cuts when its ACOS is under 20%") goes into
`stores/<slug>/notes.md` with `vibe_seller_append_workspace_file`, or
`vibe_seller_edit_workspace_file` when the key's line is already there
— one `key: value` line, as [`data-contract.md`](data-contract.md) §
Store rules shows (that section owns the this-task-or-standard
distinction).

The server reads the TSVs and replies with anything that doesn't hold up:
a live campaign without rows in this run's tables, layers that don't add
up, a change that breaks a store rule. Fix the data (usually by drilling or recapturing),
update the report, and submit again. Each check refuses once; gaps you
genuinely can't close are then delivered as caveats. A store-rule breach
on `CHANGES.tsv` is about money: fix the row, unless it follows the
user's own instruction (their margin, "cut anything over 20% ACOS") —
then keep it and name that instruction in its `reason`.

Your CWD is the task dir. Keep its top level to the deliverables
(report, `CAMPAIGNS.tsv`, `TARGETS.tsv`, `SEARCH_TERMS.tsv`, `CHANGES.tsv`,
PDF); put scratch scripts and captures in a subfolder of it. The store's
three tables live under `store-data/<slug>/ads/`, written only by
`vibe_seller_sync_ad_tables` ([`data-contract.md`](data-contract.md)).

## 7. PDF copy

Once the result is accepted, render a PDF for the user:

```bash
PY=python3   # the agent venv's python
S=.claude/skills/amazon-ads/scripts/md_to_pdf.py
$PY "$S" ./AD_AUDIT_<date>.md            # writes AD_AUDIT_<date>.pdf next to it
```

It renders CJK and tables through headless Chrome with a throwaway
profile (safe while the store browser is up) and fails loudly on an
empty PDF. Run it once and mention the `.pdf` path in your result; the
`.md` is the deliverable, so one render is enough — the PDF's layout
isn't worth iterating on.

**The PDF is skippable.** If `python-markdown` is missing, no Chrome
binary is found, or the render fails, skip it: say so in one line of
your result and move on — the markdown file is the deliverable the
user gets either way.
