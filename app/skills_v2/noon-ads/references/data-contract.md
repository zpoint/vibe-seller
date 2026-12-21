# Ad data contract

The server checks an ad task from tab-separated files with fixed headers,
not from the report's prose. Write the report for the user in whatever
shape reads best; put the numbers and decisions in these files. Headers
are matched by name: a file missing a listed column is reported as
unreadable (extra columns are fine). Numbers are plain (`12.5`, not
`SAR 12.5` or `12.5%`); one currency column per row instead.

| File | Where | Written by |
|---|---|---|
| `CAMPAIGNS.tsv` | task dir | audit |
| `TARGETS.tsv` | task dir | audit |
| `SEARCH_TERMS.tsv` | task dir | audit |
| `CHANGES.tsv` | task dir | audit, change |
| `EXECUTION_LOG.tsv` | task dir | execution |
| `TARGETS.tsv` / `SEARCH_TERMS.tsv` / `CHANGE_LOG.tsv` | `store-data/<slug>/ads/` | only the server, via `vibe_seller_sync_ad_tables` |

`<platform>` is lower-case (`amazon`, `noon`), `<country>` the market
code (`SA`, `AE`). The store dir holds exactly its three tables and
nothing else: never write there yourself. The store `TARGETS.tsv`
adds `window_start window_end read_at task_id` to this run's columns;
its `SEARCH_TERMS.tsv` keeps the task columns only — that bookkeeping
is per campaign and sits on the same campaign's TARGETS rows. After
drilling, call
`vibe_seller_sync_ad_tables` — it merges this run's tables into the
store's (per campaign: the rows of the last run that synced that
campaign) and appends `EXECUTION_LOG.tsv` to the store `CHANGE_LOG.tsv`
so the cooldown sees each change at once.

For advertising, every write applied through the ads service is in the
service's change history; the store's `CHANGE_LOG.tsv` holds only the
rows earlier tasks synced.

## CAMPAIGNS.tsv — what you enumerated

```
platform country campaign_id name type state currency window_start window_end spend clicks orders sales drill_status note
```

One row per campaign in every marketplace the declaration covers — read
the whole list (scroll, page, or use the export). `drill_status` is
`drilled` (rows for it in this run's `TARGETS.tsv` / `SEARCH_TERMS.tsv`),
`inactive` (not live, not drilled) or `blocked` (live but could not be
read: say why in `note`). A marketplace with no campaigns gets one row
with an empty `campaign_id` and a `note`. Dates are `YYYY-MM-DD`;
`window_*` is the date range the figures cover.

## This run's tables — the drill

`TARGETS.tsv`, one row per keyword/target of every campaign this run
drilled (not a campaign total):

```
platform country campaign_id ad_group target match_type state bid currency clicks spend orders sales acos roas
```

`SEARCH_TERMS.tsv`, the full set for those campaigns (use the export
when the page shows only the top rows):

```
platform country campaign_id ad_group search_term source_target match_type currency clicks spend orders sales roas
```

Each file covers all drilled campaigns of this run, with the locating
columns on every row. Write rows as you finish each campaign (the
quickref's §4 rule: only what is on disk survives compaction) — and
call
`vibe_seller_sync_ad_tables` once when drilling is done, before
deciding.

The search terms' spend should add up to the targeting spend for the
same window, and `CAMPAIGNS.tsv`'s spend to the targeting total.

`ad_group` is the ad group's name as the console shows it, the same in
every file. Leave it blank when the console shows none: a blank names
the keyword while it sits in one ad group of the campaign. noon has no
ad groups — its export groups by SKU — so on a noon store `ad_group`
carries the SKU (see the `noon-ads` skill).

## CHANGES.tsv — what you propose

```
platform country campaign_id ad_group target match_type action current_bid target_bid acos roas cpc reason
```

`action` is one of `raise`, `lower`, `pause`, `negate`, `hold`.
`target_bid` is required for `raise`/`lower`. `cpc` is the row's actual
cost per click (spend / clicks). This file is the decision the user
approves; when a phase declares `execute`, the server freezes a copy, and
execution is checked against that copy.

An `investigate` task proposes nothing: no `CHANGES.tsv` rows other than
`hold`.

A `change` task (the user named the row and its value) writes this file
and nothing else — one row per change they named; the skill's kind
table owns what else that omits. Fill `platform`, `country`,
`campaign_id`, `target`, `match_type`, `action` and their
`target_bid`, and `current_bid` from the
console page you read the row on; `acos` / `roas` / `cpc` may be left
empty, because the rules below do not judge a value the user wrote. The
locating columns still have to be exact: they are how the frozen
approval finds the row that was applied.

## Store rules the server checks on CHANGES.tsv

Starting defaults, not the store's truth: a `key: value` line in
`stores/<slug>/notes.md` overrides any of them, and the user's own
standard or instruction comes before a default. A row from a `change`
declaration is that instruction, so the server applies no threshold here
to it. On the agent's own rows a breach is refused once, by name, then
delivered as a caveat; a row that follows what the user said (their
margin, "cut anything over 20% ACOS") can stay, with that instruction in
its `reason`.

A notes line changes what the server checks on this and every later
run. So what the user says for this task — a margin, a goal, a one-off
change ("lower gizmo mini to 1.00" goes in `CHANGES.tsv`) — applies to
this task's recommendations, and a line goes in notes only when the user
states it as their standard for every run. A value worked out from
another number is not such a standard: a 40% margin turned into
`acos_no_lower: 40` would change every later run's checks with no one
having chosen it. When the user states a standing standard, write it
there — append the line with `vibe_seller_append_workspace_file`, or
change an existing key's line with `vibe_seller_edit_workspace_file` —
so this and later runs use it; then re-run the summary WITHOUT
`--set`, so the threshold resolves from that notes line and the
output's provenance names it — one channel, the one the standard lives
in (`--set` would label the task's words as the source instead). The
summary prints its output and saves the same text to `SUMMARY.txt`
beside the TSVs on every run (overwriting the previous one).

| key | default | rule |
|---|---|---|
| `acos_no_lower` | 25 | no `lower` while ACOS is under this % (or ROAS above 100/this) |
| `cpc_floor_multiplier` | 1.1 | a new bid is at least `cpc` x this |
| `scale_roas` | 5 | a `hold` on a row with higher ROAS needs a `reason` |
| `change_cooldown_days` | 7 | a target changed within this window is held, with the date in `reason` — the record is the store `CHANGE_LOG.tsv` the sync writes |
| `reconcile_tolerance` | 0.15 | search-term spend may exceed targeting spend by at most this fraction; `CAMPAIGNS.tsv` spend and the targeting total may differ by this fraction (or 1.00) |
| `noon_reconcile_floor` | 0.85 | search terms covering less than this share of targeting spend are a gap (both platforms) |

Margin is a fact about the store, not a server rule: when it is unknown,
assume 25% and say so in the report.
A margin the user states applies to this task; it goes in the notes under
that key when they give it as the store's figure for every run.

## EXECUTION_LOG.tsv — what you changed

```
campaign_id ad_group target match_type action from_bid to_bid applied_at
```

One row per change actually made, after it is visible on the console,
then call `vibe_seller_sync_ad_tables` so the change log records it at
once. The server checks it against the frozen approval: a row that isn't
approved, or whose `to_bid` is more than 0.01 from the approved
`target_bid`, is flagged as a contradiction. The sync also applies the
new bid (and `paused` for a pause) to the store `TARGETS.tsv` row. A
change you could not make is left out of the log and explained in your
result.
