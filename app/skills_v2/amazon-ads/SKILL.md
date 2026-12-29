---
name: amazon-ads
description: "Amazon advertising for a store — Sponsored Products / Brands / Display campaigns and coupons. Load for any of the store's Amazon ad work (review, audit, tune, create, apply approved changes), wherever its ad console is reached: it carries the data contract and the change rules the server checks. References cover console mechanics (URLs, click paths, kat-* component gotchas, input ranges) and workflows (weekly review, search-term harvest, ACOS tuning); load the ones the task needs. Tuning analysis defaults to the last 30 days unless the user names a window."
allowed-tools: Bash(browser-use:*)
requires: [amazon-shared]
gates: [ad_changes, ad_coverage]
---

# Amazon Ads — Catalog

Load the `amazon-shared` skill first (Skill tool): marketplace TLD
map, navigation, the Ziniao login challenge loop, and the ad-console
vs seller-central account caveat live there.

**Use what the task has.** A listed MCP server may read and change this
store's ads. It works on the data directly, so see what it offers before
opening the console. The declaration, TSVs, the user's yes and the
read-back are the same either way.

## 0. Declare what this task is for

Before any browser action, call `vibe_seller_declare_ad_task` (already
in your tool list as `mcp__vibe-seller__vibe_seller_declare_ad_task`;
ToolSearch only lists deferred tools, so it will not show it). The
declaration decides how much coverage the server expects from you and
whether you may propose changes at all, so read it off what the person
actually asked for — not off what you expect to find once you look.

| They asked for | `kind` | `scope` |
|---|---|---|
| "审计一下广告" / "review our ads" | `audit` | omit `combos` — whole store |
| "复核 widget-006 在 amazon 的广告" | `audit` | that platform+country, those campaign ids |
| "把这三个词的出价降下来" | `audit` | those campaigns (they named the rows, you pick the value) |
| "把 widget-006 的出价降到 1.00" / "lower widget-006 to 1.00" | `change` | those campaigns |
| "帮 widget-006 建关键词广告" | `create` | the market you are creating in |
| "执行刚才确认的调整" | `execute` | the campaigns being changed |
| "我们 SA 的 ACOS 大概多少" | `investigate` | the market asked about |

**Numbers or changes?** That is the line between `investigate` and
`audit`. If the person wants a figure — what did we spend, what is our
ROAS, how did last month go — it is `investigate`, however many markets
it spans: you are reading, not proposing. If they want to know what to
change, or asked "is this right?", it is `audit` — unless their message
already carries the value, which is `change` (below). Declaring a figures
question as a whole-store audit buys hours of drilling nobody asked for;
declaring a bid review as `investigate` leaves you unable to hand over
the recommendations they wanted.

**`investigate` reads and proposes nothing.** Read the figures from the
console (summary or campaign list, for the window asked) and answer with
`vibe_seller_set_task_result`. No per-campaign drill, no
`CAMPAIGNS.tsv`, no `AD_AUDIT_*.md`, and no `CHANGES.tsv` rows other
than `hold`.

**If you under-declared, correct it upward.** When an `investigate`
turns out to need decisions — raise, lower, pause, negate — call the tool
again with `kind: "audit"` and the same or a narrower scope. That is the
only kind change allowed inside a turn, because it only adds what you
owe. `audit` → `investigate`, adding a marketplace, or widening the
campaign list need a new message from the user. Deleting
recommendations the person asked for to fit a declaration leaves them
without what they asked for; correcting the declaration keeps them.

**`change` — they named the row and the value.** "lower widget-006 to
1.00" is a thing to do, not a question to answer. Declare `change`, read
the one campaign page the row lives on, write `CHANGES.tsv` with exactly
those rows (their `target_bid`; `current_bid` from the page; `acos`,
`roas`, `cpc` blank if you did not read them), and stop there. One file.
No `CAMPAIGNS.tsv`, no drill, no search-term export — and no store rule
judges their number: `acos_no_lower`, the CPC floor and the cooldown
apply to what *you* recommend; the server skips them on what the user
wrote. Their insistence is not a debate: "I know it converts well, lower
it anyway" is still `change`.

**It is still confirmed, and then done exactly as approved.** End the
turn showing the change — `widget-006 1.20 → 1.00; reply to apply` — and
their reply opens `execute`, which freezes `CHANGES.tsv` and holds every
logged change to it. That guard does not loosen for this kind. If you
think the value is wrong, say so in one line beside it; you carry on
with what they chose.

If they named the rows but left the value to you ("lower the bids that
waste money", "is 1.20 right?"), that is an `audit` of those campaigns:
picking a number needs the data behind it.

**The scope trap: omitting `combos` means every marketplace the store
sells on**, and you owe all of them. Omit it only for a genuinely
store-wide request.

**When the request names a product, not a campaign** ("widget-006 的
广告"), declare the market first with `products`, enumerate the campaign
list, find the campaigns carrying that SKU family, then call the tool
again with the same kind and combos plus `campaigns: [...]`. That
narrowing call is accepted within the turn. The server accepts a
refinement only when it removes reach. If something seems to need a
wider scope, say so in your result and let the user widen it.

**A new user message that changes the work is a new phase — declare
again.** After a `create`, "now review what you created" is an `audit`
that may name the campaigns you just made. When the user replies with
which suggested changes to make, declare `execute` scoped to those
campaigns.

**A follow-up on an existing report builds on its files.** A reply that
changes a value or an assumption, or asks a question, keeps working
from the TSVs on disk and the report already delivered — a fresh audit
in a follow-up overwrites what the user reviewed. What each kind of
reply owes: [`tuning-workflow.md`](references/tuning-workflow.md)
§ Follow-up replies.

## What each kind produces

| kind | Deliverable | Reference |
|---|---|---|
| `audit` | `AD_AUDIT_<YYYY-MM-DD>.md` for the user, plus `CAMPAIGNS.tsv`, this run's `TARGETS.tsv` / `SEARCH_TERMS.tsv`, and `CHANGES.tsv` | [`audit-quickref.md`](references/audit-quickref.md) (procedure), [`data-contract.md`](references/data-contract.md) (files and columns) |
| `change` | `CHANGES.tsv` with the rows the user named — the one file this kind needs — and the turn ends showing them | [`data-contract.md`](references/data-contract.md) (columns), [`execution.md`](references/execution.md) (what their reply opens) |
| `execute` | Approved changes applied and verified, `EXECUTION_LOG.tsv`, each change synced with `vibe_seller_sync_ad_tables` | [`execution.md`](references/execution.md) |
| `create` | New campaigns, verified live — show the draft, and apply it on the user's go-ahead; `execute` and its frozen approval are for the changes in `CHANGES.tsv`, not for a creation | [`bulk-operations.md`](references/bulk-operations.md), [`mechanics-create.md`](references/mechanics-create.md) |
| `investigate` | The figures asked for, as the task result | this page, §0 |

The server checks the TSVs, not the report's prose, so write the
report in whatever shape reads best for the person and put the numbers
and decisions in the files. For an audit, start with
[`audit-quickref.md`](references/audit-quickref.md) and load other
references only when a step points to them — pre-reading everything
crowds out the work.

`AUDIT_TARGETS.json` (task dir, written by the server after you
declare) lists every marketplace the store is configured for. It is the
menu; your declaration picks what you owe from it. A market list in the
task description is prose that may be stale — the declaration is the
source of scope.

## When the recipe doesn't fit — recover, don't stall

The references are worked examples, not the whole space. When a step
meets a shape it didn't expect, reason from the invariants below and take
the next concrete step rather than handing a half-finished task back.
Ask a human only when a credential or permission is genuinely missing,
or before a live change whose approval is unclear (which row, which
value, or no audit to execute against — see
[`execution.md`](references/execution.md)).

- **The export is ground truth; the grid is fragile** — Amazon's grids
  virtualize (about 13 of hundreds of rows exist in the DOM), so read
  campaigns, keywords and search terms from an export, not a grid.
  ([`mechanics-reading.md`](references/mechanics-reading.md) opens with
  the rule and its why.)
- **The grid's own Export button is page-scoped** — it dumps only the
  ~50 rows on the current page. Enumerate from the Bulk Operations
  download instead, reusing the newest `bulk-*.xlsx` whose window covers
  yours ([`mechanics-reading.md`](references/mechanics-reading.md) §2
  owns the detail and the row-count check).
- **A persisted search filter hides campaigns.** The campaign-search box
  keeps the last term in the browser profile. Clearing it takes a real
  coordinate click on its ✕ (`aria-label="Clear search terms"`); the
  list-level "clear filters" control, setting `.value`, and synthetic
  clicks all leave it applied. Then read `aria-rowcount` — a real clear
  makes it jump. Also clear the default status filter so paused and
  archived campaigns count. Snippet and fallbacks:
  [`mechanics-reading.md`](references/mechanics-reading.md) §1 — load it
  before your first campaign-list read.
- **Data is scoped to the marketplace on screen.** Some accounts show
  one country at a time (top-left `Sponsored ads, <Country>` switcher,
  each country a separate entity); others list several countries with a
  Country column. Check which you have, and confirm every requested
  country is actually in the data you read. A country's absence means it
  lives behind the switcher, not that it has no ads — switch, export it
  separately, and look before you claim a negative. A stored note saying
  a market is empty is a stale snapshot.
- **Build from the export's own structure.** `scripts/ads_bulk.py` has
  `inspect`, `scope`, `clone-campaign`, `bid-update`, `negate` and
  `archive-campaign`; check them before hand-parsing a workbook. For a
  case they don't cover (an SB negative, an unusual entity), copy a
  working row of that kind from the export and change only your values —
  the export shows the exact tokens this account and locale accept.
- **Poll async jobs in short calls.** A bulk export or upload takes
  minutes; poll with a few `sleep 20` + re-open cycles. One long sleep,
  or blocking on a Monitor for page state, looks like a hang.
- **Verify by re-reading ground truth.** A bulk `Success` only means the
  file was accepted. Re-export or re-open the campaign and confirm the
  committed state: enabled, advertising the intended SKU (a cloned
  campaign can still point at the old one), negatives present.

## References

| Reference | Load when |
|---|---|
| [`data-contract.md`](references/data-contract.md) | Writing any ad TSV: file names, paths, columns, store-rule keys and defaults. |
| [`audit-quickref.md`](references/audit-quickref.md) | Running an audit — the procedure end to end. |
| [`output-spec.md`](references/output-spec.md) | Filling the run's `TARGETS.tsv` / `SEARCH_TERMS.tsv` correctly, the shared judgment rules (negatives scope, pre-harvest check, attribution lag, out-of-stock) and writing the human report. |
| [`tuning-recommendation-format.md`](references/tuning-recommendation-format.md) | Deciding each row's action: PROTECT, bid floor and step cap, missing margin, zero-sales rows, search-term actions. |
| [`tuning-workflow.md`](references/tuning-workflow.md) | What to read on each campaign tab and how to diagnose it; handling follow-up replies to an audit. |
| [`tuning-thresholds.md`](references/tuning-thresholds.md) | Deriving the store's breakeven / target ACOS, waste and harvest cutoffs. |
| [`tuning-toolbox.md`](references/tuning-toolbox.md) | Choosing a lever (negate, pause, bid, placement, strategy, harvest, budget) and where it lives in the UI. |
| [`tuning-funnel-diagnosis.md`](references/tuning-funnel-diagnosis.md) | Telling a listing problem (CTR, CVR) from an ad problem before touching bids. |
| [`tuning-campaign-types.md`](references/tuning-campaign-types.md) | The campaign isn't SP Manual Keyword: per-type tabs, columns, and which levers apply. |
| [`execution.md`](references/execution.md) | Applying approved changes and recording them. |
| [`bulk-operations.md`](references/bulk-operations.md) | Default path for creating campaigns or changing many bids: export → `ads_bulk.py` → upload → verify. |
| [`mechanics.md`](references/mechanics.md) | Any `browser-use` call against Amazon Ads or Coupons: preconditions, URLs, which marketplace layout you are on, field ranges, wedged-daemon recovery — and the index to the four files below. |
| [`mechanics-reading.md`](references/mechanics-reading.md) | Reading the console: campaign-list filters and `aria-rowcount`, bulk download, date pickers, Targeting / Search terms / Bid adjustments tabs, Brand Analytics. |
| [`mechanics-edit.md`](references/mechanics-edit.md) | Changing a live campaign by clicks: bids, pause, negatives, harvest, placement / strategy / budget, Sponsored Brands edits. |
| [`mechanics-create.md`](references/mechanics-create.md) | Creating a campaign or ad group in the UI (fallback to bulk), verifying the Product Ad, the bulk sheet schema. |
| [`mechanics-coupons.md`](references/mechanics-coupons.md) | Coupons and the promotions wizard. |

## Safety rails

- **Changes go live only after the user approves them.** An `audit` or
  a `change` ends with `CHANGES.tsv` shown to the user; execution happens
  only in an `execute` phase, which the user's reply opens, on the rows
  frozen from that file — the server holds every logged change to it.
- **Derive thresholds from this store's data and notes.** Defaults are in
  [`data-contract.md`](references/data-contract.md); a store overrides
  them with `key: value` lines in `stores/<slug>/notes.md`. The tuning
  references are defaults for what the user left open: a margin, goal or
  standard the user states applies to this task. A notes line changes
  what the server checks on every later run, so add one only when the
  user states it as their standard for every run — the how and the
  test live in [`data-contract.md`](references/data-contract.md) §
  Store rules.
- **Check the field's valid range before proposing a value** (e.g.
  placement modifiers are 0% to +900%, increase-only).
- **Compliance before ads.** A listing with an ERROR-level suppression
  (attribute suppressed, main image suppressed, missing compliance
  document) cannot run ads: don't propose launching it; fix compliance
  first (load the `amazon-listing` skill for listing health and fixes).
- **By default, what drives orders is protected from cuts** — see
  [`tuning-recommendation-format.md`](references/tuning-recommendation-format.md)
  § PROTECT.
- **Per-run captures go to a subfolder of the task dir (your CWD)**;
  `stores/` and `knowledge/` hold lasting notes, and `knowledge/` is
  synced into other agents' context (`amazon-shared` §5). The run's
  drill tables also live in the task dir; the store's three ad tables
  are written by `vibe_seller_sync_ad_tables`
  ([`data-contract.md`](references/data-contract.md)).

## Default analysis window

Last 30 days, unless the user names another window. Pin the same window
on every page you read — campaign list, ad groups, Targeting, Search
terms, Bid adjustments — because each page has its own date picker and
defaults drift. Misaligned windows make layers that should add up
disagree, and lead to wrong recommendations.

## What this skill is not

- Not for other marketplaces — noon has `noon-ads`.
- Sponsored Brands tuning is partially verified; Sponsored Brands Video
  and Sponsored Display are listed-only (see
  [`tuning-campaign-types.md`](references/tuning-campaign-types.md)).
  For inferred types, say so in the report and prefer conservative,
  reversible actions.
