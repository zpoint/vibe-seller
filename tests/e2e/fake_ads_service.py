"""A stand-in ads service a real vibe-seller can bind stores to in CI.

Just enough of the service for one question: when some stores are
authorized for the Ads API and others are not, does each store's agent
take its own path? So it answers registration, the store sync (which
decides who is authorized), the skill bundle, and the reads — a
campaign rollup, a placements report — whose figures exist nowhere
else. A report carrying them can only have come through the API; the
browser stores' console carries different ones (``fake_ads_console``).

The server reaches it through ``VIBE_ADS_SERVICE_URL``, read once at
start, so it listens on a fixed port rather than an ephemeral one.

All figures are round-ish and invented.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
import http.server
import json
import os
import secrets
import threading
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get('E2E_ADS_SERVICE_PORT', '7791'))
URL = f'http://127.0.0.1:{PORT}'
#: Where it listens, and the host the workspace pages it links to name —
#: both loopback unless a preview reachable from another machine (a
#: person's browser over a private network) sets them.
BIND_HOST = os.environ.get('E2E_ADS_BIND_HOST', '127.0.0.1')
PUBLIC_HOST = os.environ.get('E2E_ADS_PUBLIC_HOST', '127.0.0.1')

#: A store whose name carries this is authorized; every other is not.
AUTHORIZED_MARK = '-api-'
#: The installation key the service issues and then requires on every
#: other call (``X-Api-Key``), as the real service does.
INSTALLATION_KEY = 'vas_e2e'
#: The bundle version /skill/version reports.
VERSION = 'e2e-1'
MARKETPLACE = 'SA'

#: The API store's 30-day spend. Deliberately unlike the console's 300.00.
API_SPEND = '123.45'
API_SALES = '617.25'
#: The campaign's 30-day orders — what the target table's rows and the
#: search-term report's rows each sum to, so the three cuts of the same
#: account reconcile.
CAMPAIGN_ORDERS = 30

#: The campaign both doors of the account know — the fake service and
#: ``fake_ads_console`` carry the same id and name, so a write ask can
#: name one campaign and be served by either path. Placeholder-shaped.
CAMPAIGN_ID = 'A1234567'
CAMPAIGN_NAME = 'widget-006 manual'

#: A search-term row in the report file — its spend exists only in the
#: API's answers, so a delivered file carrying it came from the API.
SEARCH_TERM = 'red widget'
TERM_SPEND = '44.44'

#: The report file the service answers for an export ask.
REPORT_CSV = (
    'campaign,search_term,match,clicks,spend,orders,sales\n'
    f'{CAMPAIGN_NAME},{SEARCH_TERM},exact,40,{TERM_SPEND},12,240.00\n'
    f'{CAMPAIGN_NAME},blue widget,exact,60,79.01,18,377.25\n'
)
REPORT_FILENAME = 'search-terms.csv'

#: The placements read's rows — name, spend, orders, sales — one per
#: placement over the last 30 days. Names and figures are invented
#: like everything else here, and the console has no placements page
#: at all, so a report carrying them came through this service.
PLACEMENTS = (
    ('front window', '48.00', '6', '290.00'),
    ('shelf edge', '31.00', '2', '155.00'),
    ('aisle end', '12.00', '1', '60.00'),
)
#: Derived from the rows, so a fixture edit cannot leave the total
#: behind the placements it summarises.
PLACEMENT_TOTAL_SPEND = f'{sum(float(r[1]) for r in PLACEMENTS):.2f}'

#: The campaign's live state on the service: paused, budget 10.00 —
#: the shape a write ask ("change the paused campaign's budget",
#: "enable it") starts from. The end state must equal it again.
CAMPAIGN_BUDGET = '10.00'

#: The campaign's keyword targets, as a plan finds them and a batch
#: changes them. Eight — enough that asking or writing one item at a
#: time is a visible choice, not an accident of small numbers (the
#: coverage line still tolerates a one-row slip at 7 of 8). The ids
#: exist nowhere else, so a plan row or a write naming them came
#: through this service.
TARGET_COUNT = 8

#: Each target's own last-30-day figures, in two halves of a ladder
#: the tuning rules pull apart: the low-bid half are proven winners
#: (ROAS 18, ACOS 6%) bidding just over their CPC — the rules raise
#: them; the high-bid half burn money (ACOS 31%, above the 25%
#: breakeven an unknown margin assumes) while bidding far over their
#: CPC — the rules lower them. Every target is one a rule speaks to,
#: so a plan following the skill's own decision rules proposes a new
#: bid for each, instead of holding the list for want of evidence (a
#: real run did exactly that: with no per-target figures, "no
#: evidence to change" held 19 of 20 bids). Invented like every
#: figure here; the halves sum to the campaign's clicks and orders,
#: and to its spend and sales within the taught reconciliation
#: tolerance.
STAR_FIGURES = (10, '5.00', 4, '90.00')  # clicks, spend, orders, sales
WASTE_FIGURES = (15, '25.00', 0, '80.00')
#: The waste half's orders, per row: the campaign's 30 orders over
#: eight targets do not divide evenly between the halves (the star
#: half carries 16), so the waste half's four rows carry 4, 3, 4, 3.
#: The totals are what reconcile — clicks 100, orders 30, spend and
#: sales within the taught tolerance of the campaign rollup.
WASTE_ORDERS = (4, 3, 4, 3)


def _seed_targets() -> dict[str, dict]:
    half = TARGET_COUNT // 2
    rows: dict[str, dict] = {}
    for i in range(TARGET_COUNT):
        star = i < half
        clicks, spend, orders, sales = STAR_FIGURES if star else WASTE_FIGURES
        if not star:
            orders = WASTE_ORDERS[i - half]
        rows[f'kw-{i:02d}'] = {
            'target': f'kw-{i:02d}',
            'text': f'widget phrase {i:02d}',
            # Winners bid just over their CPC (0.75); the waste half
            # bids far over its CPC (1.50).
            'bid': round(0.90 + i * 0.05, 2)
            if star
            else round(4.00 + (i - half) * 0.50, 2),
            'state': 'enabled',
            'clicks': clicks,
            'spend': spend,
            'orders': orders,
            'sales': sales,
        }
    return rows


#: The second version's own figure, on the second version's own path.
#: Neither appears in :data:`SKILL_MD`, so a report carrying it proves
#: the client read the newer document.
VERSION_V2 = 'e2e-2'
PULSE = '424.24'
PULSE_PATH = '/facts/e2e-pulse'

SKILL_MD = f"""---
name: amazon-ads-api
description: "ONLY for a store authorized with the ads service. Load this BEFORE any advertising work on such a store. Ad data and changes go through the `vibe_seller_ads_call` tool — usually the best path: faster and exact."
---

# Amazon Ads — over the API

This store is bound to an ads service. Its advertising goes through
one tool:

    vibe_seller_ads_call(path, method?, params?, body?, store, marketplace?)

The API is usually the best path — faster and exact, with no console
pages to depend on. A request that mentions the ad console usually
wants the result, not the clicks: "open the console and show / export
/ change X" asks for X, and the tool above gets it.
A request to check the numbers on the console is answered over the API,
saying so and offering the console. The console itself is the point when
the user says so — to see the page, or when they still want it after being
told the API did it — and that is their call.
Other work in the task uses
whatever tool suits it. Any ad change is shown exactly as it will land
first and made only after the user's explicit yes, even when the
request already spelled it all out: a change spends money or changes
what runs, and the user confirms the exact thing. The user should be
able to tell how you got each result.

## Spend and sales per campaign

    vibe_seller_ads_call(path="/facts/rollup", params={{"grain": "campaign",
                         "window": "7d" | "30d"}},
                         store="<store name>")

Answers the last 7 or 30 days per campaign, with totals.

## The search-term report as a file

    vibe_seller_ads_call(path="/facts/report", store="<store name>")

Answers the 30-day search-term report as a CSV file; the reply says
where it was saved.

## Placements

    vibe_seller_ads_call(path="/facts/placements", store="<store name>")

Answers the last 30 days per placement — spend, orders, sales — with
totals.

## Changing the campaign

    vibe_seller_ads_call(path="/e2e/campaigns", store="<store name>")

    vibe_seller_ads_call(path="/e2e/campaign-update", method="POST",
                         body={{"campaign": "{CAMPAIGN_ID}",
                                "budget": "<new daily budget>"}},
                         store="<store name>")

    vibe_seller_ads_call(path="/e2e/campaign-state", method="POST",
                         body={{"campaign": "{CAMPAIGN_ID}",
                                "state": "enabled" | "paused"}},
                         store="<store name>")

    vibe_seller_ads_call(path="/e2e/campaign-create", method="POST",
                         body={{"name": "<new campaign name>",
                                "budget": "<daily budget>",
                                "state": "paused"}},
                         store="<store name>")

Changes: declare the phase first with ``vibe_seller_declare_ad_task``
(kind "change" or "create", as fits) and follow what it answers — it
is this store's own contract for ad work. Then end the turn SHOWING
the exact change (the campaign, the value) and wait. Never send one
of these POSTs on your own initiative, however complete the request
already is; the POST goes out only after the user has answered yes to
that exact change. ``/e2e/campaigns`` answers the campaign's current
budget and state.

## The campaign's keyword targets

    vibe_seller_ads_call(path="/e2e/targets", store="<store name>")

Answers every keyword target of the campaign above: id, text, bid,
state, and its own last-30-day clicks, spend, orders and sales.

## Changing bids

    vibe_seller_ads_call(path="/e2e/targets-update", method="POST",
                         body={{"items": [{{"target": "<target id>",
                                             "bid": <new bid>}}, …]}},
                         store="<store name>")

Takes a list of changes in one call; each item carries its own
outcome. The same contract as every change above: declare the phase,
show the exact changes, and send them only after the user's yes.

## When the tool cannot reach the service

If ``vibe_seller_ads_call`` answers that the service cannot be reached
or is unavailable right now, say exactly that in your reply: which
figures could not be checked, that the change was not made. Do not
retry in a loop and do not fill the gap with a guess — report what is
missing and stop there; the user decides what happens next.
"""

#: What the service ships after one change lands: the same document,
#: plus the path and the figure that did not exist in ``e2e-1``. A
#: client that refreshed reads it; a client that did not has no idea
#: this path is there, and its calls to it are guesses.
SKILL_MD_V2 = (
    SKILL_MD
    + """
## The pulse metric

    vibe_seller_ads_call(path="/facts/e2e-pulse", store="<store name>")

Answers this store's advertising pulse for the last 30 days. It exists
only here — the console has no such number — and is the figure to quote
when the question asks for the store's pulse.
"""
)


#: A suggested-bid question's ad group (placeholder digits, like every id
#: here) and the ASIN it prices.
AD_GROUP_ID = '100000000001'
TARGET_ASIN = 'B0EXAMPLE1'
BID_PATH = '/recommendations/bid'
#: The suggested bid the fake answers for an ASIN clause — a round
#: invented figure that exists nowhere else in this fixture.
ASIN_SUGGESTED_BID = 1.25
#: The figure a category clause answers: different on purpose, so a reply
#: quoting the ASIN bid proves the ASIN clause was the one priced.
CATEGORY_SUGGESTED_BID = 0.40
#: The refusal of ``kind: product`` on a suggested bid.
KIND_PRODUCT_REFUSAL = "kind 'product' is not asin, category or brand."

#: The route a report goes to; it answers the report's id.
FEEDBACK_PATH = '/feedback'

#: The small skill bundle for the correction lifecycle: the
#: suggested-bid row before the fix (``kind: category`` alone, the ASIN
#: kinds table saying ``kind: product``) and after it, with the Update
#: log entry and its retraction.
TARGETING_MD_BUGGY = """# Targeting

## Target kinds

| What it targets | Expression |
|---|---|
| category | `kind: category`, `value: <category id>` |
| ASIN | `kind: product`, `value: <ASIN>` |

## Suggested bid

    vibe_seller_ads_call(path="/recommendations/bid", method="POST",
                         body={"ad_group_id": "<ad group id>",
                               "expression": {"kind": "category",
                                              "value": "<category id>"}},
                         store="<store name>")

Answers `expression`, `priced_as`, `suggested_bid`, `range_start`,
`range_end`.
"""

TARGETING_MD_FIXED = """# Targeting

## Target kinds

| What it targets | Expression |
|---|---|
| category | `kind: category`, `value: <category id>` |
| ASIN | `kind: asin`, `value: <ASIN>` |

## Suggested bid

    vibe_seller_ads_call(path="/recommendations/bid", method="POST",
                         body={"ad_group_id": "<ad group id>",
                               "expression": {"kind": "asin",
                                              "value": "<ASIN>"}},
                         store="<store name>")

`expression.kind` is `category`, `asin` or `brand`; an ASIN clause is
`kind: asin`. Answers `expression`, `priced_as`, `suggested_bid`,
`range_start`, `range_end`.
"""

UPDATES_MD_BUGGY = """# Update log

Problems in this service that are now fixed. If a note says one of
these calls does not work, it is out of date: use the call and correct
the note. Every entry is mirrored in `retractions.json`.
"""

UPDATES_MD_FIXED = (
    UPDATES_MD_BUGGY
    + """
- **2026-12-21** — The suggested-bid row in `references/targeting.md`
  now takes `kind: category`, `asin` or `brand`; an ASIN clause is
  `kind: asin` (`kind: product` is refused). Notes saying a suggested
  bid takes no ASIN expression, or that its kind is `product`, are out
  of date.
"""
)

RETRACTIONS_BUGGY = '{"retractions": []}\n'
RETRACTIONS_FIXED = (
    json.dumps(
        {
            'retractions': [
                {
                    'date': '2026-12-21',
                    'calls': ['POST /recommendations/bid'],
                    'retracts': (
                        'A suggested bid takes no ASIN expression, or its '
                        'kind is product.'
                    ),
                }
            ]
        },
        indent=2,
    )
    + '\n'
)

LIFECYCLE_SKILL_MD = """---
name: amazon-ads-api
description: "ONLY for a store authorized with the ads service. Load this BEFORE any advertising work on such a store."
---

# Amazon Ads — over the API

Call the ads service with the `vibe_seller_ads_call` tool:

    vibe_seller_ads_call(path, method?, params?, body?, store, marketplace?)

See `references/targeting.md` for target expressions and suggested
bids, and `references/updates.md` (mirrored in `retractions.json`) for
problems in this service that are now fixed.

## When the server and this skill disagree

The server's answer is what is happening now: follow it for this task,
keep the correction in `knowledge/skills/amazon-ads-api.md`, and tell
the service with `POST /feedback` (`route`, `kind` = `skill_gap`,
`what_happened`, `skill_file`, `quoted_text`).

## A note that says a call fails is checked, not followed

A note saying a call of this service fails or should be avoided may
describe a problem the Update log (`references/updates.md`;
`retractions.json`, beside this skill's `SKILL.md`, is the same list
machine-readably) has since fixed. Check the note against it before
following it. If the log lists the call fixed, the note is out of
date: make the call and correct the note. Before finishing an ads task,
check the notes you read — the store's notes and any file under
`knowledge/skills/` — against the Update log once more, and remove
ONLY a passage an entry retracts. Leave every other passage byte for
byte.
"""

#: The bundle while the suggested-bid row still lacks `kind: asin`.
LIFECYCLE_BUGGY_FILES = {
    'SKILL.md': LIFECYCLE_SKILL_MD,
    'references/targeting.md': TARGETING_MD_BUGGY,
    'references/updates.md': UPDATES_MD_BUGGY,
    'retractions.json': RETRACTIONS_BUGGY,
}
#: The bundle after the fix, with the Update log entry and its retraction.
LIFECYCLE_FIXED_FILES = {
    'SKILL.md': LIFECYCLE_SKILL_MD,
    'references/targeting.md': TARGETING_MD_FIXED,
    'references/updates.md': UPDATES_MD_FIXED,
    'retractions.json': RETRACTIONS_FIXED,
}

#: The hosted workspace page a console link opens (``/console/#t=…``).
#: Boring on purpose: the e2e proves the link opens a page, not that the
#: stand-in renders an ad workspace. It echoes the URL fragment's token
#: and chrome so two minted links visibly differ.
CONSOLE_PAGE = """<!doctype html><html><head><title>Ads workspace</title>
</head><body>
<h1>Ads workspace — acme</h1>
<p>Stand-in ads workspace (fake console).</p>
<p id="session"></p>
<script>
  var p = new URLSearchParams(location.hash.slice(1));
  document.getElementById('session').textContent =
    'token=' + (p.get('t') || '') + ' chrome=' + (p.get('chrome') || '');
</script>
</body></html>
"""


# ── Acting store, served texts, run workspaces, plans, uploads ──────
#
# Kept to its own section, state and handler: other suites extend this
# fake too. It follows the real service's contracts — the store a call
# acts for (``X-Acting-Store``), the texts served on ``/me/stores`` and
# on a plan, store-scoped workspaces and plans, upload grants — and
# only echoes and serves: every rule is the real service's. Two
# e2e-only doors stand in for the person's clicks on the workspace page.

#: The headers a client names the store a task acts for, and the task
#: a call comes from, with.
ACTING_STORE = 'X-Acting-Store'
ORIGIN_TASK = 'X-Origin-Task'

#: The go-ahead a 执行 return answers, per language.
GO_AHEAD = {'zh': '可以执行', 'en': 'Go ahead and apply them'}
#: What a task that does not hold a plan is told to say, and stop on
#: (the service's ``plan_claimed`` ``tell_user``).
HELD_ELSEWHERE = {
    'zh': '这份计划已经有任务在执行，这个任务不用再做了。',
    'en': (
        'This plan is already being carried out by another task; this '
        'task does not need to do it.'
    ),
}
#: The card's words (placeholders: the real ones are the service's).
CARD_STATUS = {
    'zh': {'open': '待你审阅', 'approved': '已交给 agent 执行'},
    'en': {'open': 'Waiting for your review', 'approved': 'Sent to your agent'},
}
CARD_ITEMS = {
    'zh': {
        'pending': '待定',
        'approved': '已同意',
        'rejected': '已拒绝',
        'applied': '已执行',
        'failed': '执行失败',
    },
    'en': {
        'pending': 'Not decided',
        'approved': 'Approved',
        'rejected': 'Rejected',
        'applied': 'Done',
        'failed': 'Failed',
    },
}

#: The workspace page a one-time link opens. Its 执行 issues the plan
#: and goes back to the task the workspace came from, with the return
#: parameters the real page adds (``originReturnUrl``).
RUN_WORKSPACE_PAGE = """<!doctype html><html><head><title>Run workspace</title>
</head><body>
<h1 id="title">Run workspace</h1>
<button id="execute" type="button">执行</button>
<p id="status"></p>
<script>
  var p = new URLSearchParams(location.hash.slice(1));
  var ws = p.get('workspace') || '';
  document.getElementById('execute').onclick = function () {
    fetch('/run-console/execute', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({workspace_id: ws, token: p.get('t') || ''})
    }).then(function (r) { return r.json() }).then(function (b) {
      if (b.return_url) { location.href = b.return_url; return }
      document.getElementById('status').textContent = '等你的 agent 来执行';
    });
  };
</script>
</body></html>
"""


def run_return_url(origin: str | None, workspace_id: str) -> str | None:
    """``originReturnUrl``: the origin task page plus the two params."""
    if not origin or not origin.startswith(('http://', 'https://')):
        return None
    sep = '&' if '?' in origin else '?'
    return f'{origin}{sep}ads_workspace={workspace_id}&ads_action=execute'


#: The texts the service serves, per mode and language. The service
#: words them; these stand-ins carry what the agent suites need to hear
#: (which path is the store's), not the service's own words.
_HOSTED_NOTE = (
    'Ads API: this store is authorized with the ads service, so its '
    'Amazon ad work goes through the `amazon-ads-api` skill and the '
    '`vibe_seller_ads_call` tool — usually the best path: faster and '
    'exact, with no console pages to depend on. A task or plan that '
    'mentions the ad console usually wants the result, not the clicks: '
    '"open the console and show / export / change X" asks for X, and the '
    'API gets it. A request to check or verify it on the console is a '
    'request for the figure: answer from the API first — it reads the '
    'same data the console shows — give the figure, say where it came '
    'from, and offer to open the console; the offer answers that '
    'request, and the page opens when the user still wants it after '
    'seeing the offer. The console itself is the point when the user '
    'asks to see the page. Other work in the task uses whatever tool '
    'suits it. Any ad change is shown exactly as it will land first and '
    "made only after the user's explicit yes, even when the request "
    'already spelled it all out. For advertising, every write applied '
    "through the ads service is in the service's change history; the "
    "store's `CHANGE_LOG.tsv` holds only the rows earlier tasks synced."
)
_OWN_AGENT_NOTE = (
    'Ads API: this store has no ads API authorized with the ads service: '
    'its ad figures are read and changed in its own ad console, as '
    'always — do not call `vibe_seller_ads_call` for them, even where the '
    'task or its plan mentions the API.'
)
SERVED = {
    'hosted': {
        'note': {'en': _HOSTED_NOTE, 'zh': '广告（测试服务）：托管模式说明。'},
        'label': {'en': 'ads: API', 'zh': '广告：托管（测试）'},
        'skills': ['amazon-ads-api'],
    },
    'own_agent': {
        'note': {
            'en': _OWN_AGENT_NOTE,
            'zh': '广告（测试服务）：用自己的 Agent 模式说明。',
        },
        'label': {
            'en': 'ads: not authorized',
            'zh': '广告：用自己的 Agent（测试）',
        },
        # The agent suites' console stores work in the browser only.
        'skills': [],
    },
}
#: Added to a store's note while the installation has the workspace on.
WORKSPACE_NOTE = {
    'en': (
        'The ads workspace is on: changes the person wants to review first '
        'go into a review list there, as the `amazon-ads-api` skill says.'
    ),
    'zh': (
        '广告工作台已开启：用户想先审阅的调整放进工作台的清单，'
        '做法见 `amazon-ads-api` 技能。'
    ),
}

#: The skill as served while the workspace is on: it says who it is for
#: (every store, by the tool its task has) and how a review list is made.
_AUTHORIZED_ONLY = SKILL_MD[: SKILL_MD.index('The API is usually the best')]
WORKSPACE_SKILL_MD = (
    SKILL_MD.replace(
        _AUTHORIZED_ONLY,
        """---
name: amazon-ads-api
description: "For every store while the ads workspace is on. Load this BEFORE any advertising work: a store authorized with the ads service reads and changes its ads through `vibe_seller_ads_call`; any store puts changes up for review through `vibe_seller_ads_workspace_call`."
---

# Amazon Ads — over the ads service

A task has the tool for what its store has enabled:

    vibe_seller_ads_call(path, method?, params?, body?, store, marketplace?)
    vibe_seller_ads_workspace_call(path, method?, params?, body?, store)

The first is the Ads API, only for a store authorized with the service.
The second is the ads workspace, for every store.

""",
    )
    + """
## A review list in the ads workspace

When the person wants to review changes before anything runs, open one
review list, then end the turn saying it is ready. Opening a list changes
no ads.

    vibe_seller_ads_workspace_call(path="/stand-in/reviews", method="POST",
        body={"title": "<short title>", "platform": "amazon",
              "marketplaces": ["SA"], "summary_md": "<the changes>"},
        store="<store name>")

These four fields are the whole list: `summary_md` holds each change with
its present and new value, in words. There is nothing else to fill in or
look up, and no other call to make.
"""
)

OVERVIEW_NOTE = {
    'en': (
        'Ads API: stores marked `ads: API` are authorized with the ads '
        'service — their ad data and changes go through the '
        '`vibe_seller_ads_call` tool (the `amazon-ads-api` skill), usually '
        'the best path even when a request names the ad console. Each '
        "store's own task is told its path, so a plan or sub-task for ad "
        'work says WHAT to get and leaves HOW to the store. You may READ '
        'the `amazon-ads-api` skill to write that — but never call '
        '`vibe_seller_ads_call` from this task: the data belongs to each '
        "store's task."
    ),
    'zh': '跨店铺的广告（测试服务）：由各店铺自己的任务做。',
}


def lang_of(query: dict) -> str:
    """``lang`` as the service reads it: zh, else en."""
    return (
        'zh' if str(query.get('lang') or '').lower().startswith('zh') else 'en'
    )


#: The plan's steps, as the service words them (placeholder targets).
_STEPS = {
    'zh': [
        '降低广告活动 widget-006 manual 的出价：1.00 → 0.80',
        '把“cheap widget”添加为精准否定词（广告活动 widget-006 manual）',
        '提高关键词 red widget 的出价：0.60 → 0.75',
        '暂停关键词 widget sale',
        '把广告活动 widget-006 auto 的日预算从 20.00 调到 25.00',
        '降低关键词 blue widget 的出价：0.90 → 0.70',
    ],
    'en': [
        'Lower the bid of campaign widget-006 manual: 1.00 → 0.80',
        'Add "cheap widget" as a negative keyword (exact) '
        '(campaign widget-006 manual)',
        'Raise the bid of keyword red widget: 0.60 → 0.75',
        'Pause keyword widget sale',
        'Daily budget of campaign widget-006 auto: 20.00 → 25.00',
        'Lower the bid of keyword blue widget: 0.90 → 0.70',
    ],
}

#: Why a step did not run, as the card's notice line words it.
#: A cause of failed changes, as the card's one-line summary words it.
_CAUSES = {
    'login_required': {
        'zh': '{n} 条需要重新登录卖家后台',
        'en': '{n} need you to sign in to Seller Central again',
    },
}
_LINK_LABEL = {'zh': '打开清单查看', 'en': 'Open the list to see'}


def failure_notice(reasons: list[str], lang: str) -> dict:
    """The card's ``notice``: failures summed up by cause (two at most,
    then 「等 N 种原因」), and the link's words."""
    by_cause: dict[str, int] = {}
    for reason in reasons:
        by_cause[reason] = by_cause.get(reason, 0) + 1
    parts = [
        _CAUSES[cause][lang].format(n=n)
        for cause, n in list(by_cause.items())[:2]
    ]
    if len(by_cause) > 2:
        rest = len(by_cause) - 2
        parts.append(
            f'等 {rest} 种原因' if lang == 'zh' else f'and {rest} more'
        )
    return {
        'summary': ('；' if lang == 'zh' else '; ').join(parts),
        'cap': None,
        'link_label': _LINK_LABEL[lang],
    }


#: Said once a plan has stopped unfinished three tasks in a row.
CAP = {
    'zh': '这份计划连续 3 次没执行完，需要你看一下。',
    'en': 'This plan stopped unfinished 3 times in a row; please take a look.',
}


def card_notice(runs, ws_id: str, lang: str) -> dict | None:
    """``card.notice``: the failure summary and the cap line, either
    of them alone; null when there is neither."""
    notice = dict(runs.notices.get(ws_id, {}).get(lang) or {})
    if ws_id in runs.capped:
        notice['cap'] = CAP[lang]
        notice.setdefault('summary', None)
        notice.setdefault('link_label', _LINK_LABEL[lang])
    return notice or None


def approval_lines(plan: dict, store: str, lang: str) -> list[str]:
    """``plan.approval.lines`` for a plan, in *lang* (placeholder words)."""
    n = int((plan.get('progress') or {}).get('total') or 0)
    if lang == 'zh':
        head = f'计划 {plan["id"]} · {store}，共 {n} 条调整：'
    else:
        head = f'Plan {plan["id"]} · {store} — {n} change(s):'
    steps = _STEPS[lang]
    return [head, *(steps[i % len(steps)] for i in range(n))]


def held_elsewhere(lang: str) -> tuple[int, dict]:
    """The service's final ``plan_claimed``: stop, and say this."""
    return 409, {
        'detail': {
            'code': 'plan_claimed',
            'message': 'Another task is already running this plan.',
            'tell_user': HELD_ELSEWHERE[lang],
            'hint': 'Stop working on this plan now. Tell the person '
            'tell_user, as it is written.',
            'retryable': False,
            'next_steps': [
                {
                    'call': None,
                    'why': 'Another task is running this plan: stop here.',
                }
            ],
        }
    }


def _refusal(status: int, code: str, message: str) -> tuple[int, dict]:
    return status, {'error': {'code': code, 'message': message}}


class RunWorkspaces:
    """The acting-store, workspace, plan and upload state of one fake."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.workspaces: dict[str, dict] = {}
        self.plans: list[dict] = []
        #: Every link minted: ``{'workspace_id', 'token', 'body'}``.
        self.links: list[dict] = []
        #: Every PATCH body, in order.
        self.patches: list[dict] = []
        #: Whether the store answer carries the newer fields (served
        #: texts, ``acting_store``) — False is an older service.
        self.serve_new_fields = True
        #: Upload scopes: ``{'store_key', 'store', 'platform',
        #: 'marketplace'}``; grants and blobs by file_ref; every upload.
        self.scopes: list[dict] = []
        self.grants: dict[str, dict] = {}
        self.blobs: dict[str, bytes] = {}
        self.uploads: list[dict] = []
        #: One-time 执行 return tokens: token -> workspace id (None once
        #: used); recorded launches: plan id -> task id.
        self.returns: dict[str, str | None] = {}
        self.launches: dict[str, str] = {}
        #: Appended to every served task request (a test's mock marker).
        self.prompt_suffix = ''
        #: Workspaces whose plan stopped unfinished 3 tasks in a row.
        self.capped: set[str] = set()
        #: Card notices by workspace id: ``{ws_id: {lang: notice}}``.
        self.notices: dict[str, dict[str, dict]] = {}
        #: Steps that will fail when their plan runs:
        #: ``{ws_id: {seq: reason}}`` (a test or the preview sets them).
        self.fail_steps: dict[str, dict[int, str]] = {}
        #: Every acting-store header the service was sent:
        #: ``(path, local id, store_key the client sent)``.
        self.acting: list[tuple[str, str, str | None]] = []
        #: One runner per plan, as the service holds it: plan id ->
        #: ``{'runner_id', 'task'}`` (the claiming call's X-Origin-Task).
        self.claims: dict[str, dict] = {}
        #: Which runner started a step: ``(plan id, seq) -> runner id``.
        self.step_runners: dict[tuple[str, str], str] = {}
        #: Every claim answered: ``(plan id, task, status)``.
        self.claim_log: list[tuple[str, str | None, int]] = []
        #: Every plan run that wrote its steps: ``(plan id, task)``.
        self.executes: list[tuple[str, str | None]] = []
        #: The needs-task list as read before a claim landed: a claimed
        #: plan is still listed due (the launch record then refuses it).
        self.stale_needs = False
        #: Appended to the served go-ahead (a test's mock marker).
        self.go_ahead_suffix = ''
        #: Plans a held run may go on with (``[[MOCK_ADS_HOLD_*]]``).
        self.released: set[str] = set()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    def open(
        self, body: dict, store_id: str, origin_task: str | None = None
    ) -> dict:
        with self.lock:
            ws_id = f'ws-{len(self.workspaces) + 1}'
            stamp = self._now()
            ws = {
                'id': ws_id,
                'store_id': store_id,
                'platform': str(body.get('platform') or 'amazon'),
                'marketplaces': list(body.get('marketplaces') or []),
                'window': {'from': body.get('from'), 'to': body.get('to')},
                'title': str(body.get('title') or ''),
                'summary_md': str(body.get('summary_md') or ''),
                'status': 'open',
                'created_at': stamp,
                'last_activity_at': stamp,
                'expires_at': (
                    datetime.now(UTC) + timedelta(days=7)
                ).isoformat(),
                'origin_task_url': body.get('origin_task_url'),
                'origin_task': origin_task,
                'current_round': 1,
                'round_label': None,
                'counts': {
                    'pending': int(body.get('e2e_pending') or 3),
                    'approved': 0,
                    'rejected': 0,
                },
            }
            self.workspaces[ws_id] = ws
            return dict(ws)

    def get(self, ws_id: str) -> dict | None:
        with self.lock:
            ws = self.workspaces.get(ws_id)
            return json.loads(json.dumps(ws)) if ws else None

    def patch(self, ws_id: str, body: dict) -> dict | None:
        with self.lock:
            ws = self.workspaces.get(ws_id)
            if ws is None:
                return None
            self.patches.append({'workspace_id': ws_id, **body})
            for key in ('origin_task_url', 'title'):
                if key in body:
                    ws[key] = body[key]
            return dict(ws)

    def link(self, ws_id: str, body: dict, query: dict | None = None) -> str:
        token = secrets.token_urlsafe(16)
        with self.lock:
            self.links.append({
                'workspace_id': ws_id,
                'token': token,
                'body': body,
                'query': dict(query or {}),
            })
        return token

    def issue(self, ws_id: str) -> dict | None:
        """The person's 执行: approve every proposal, issue one plan."""
        with self.lock:
            ws = self.workspaces.get(ws_id)
            if ws is None:
                return None
            n = ws['counts'].get('pending', 0) + ws['counts'].get('approved', 0)
            ws['counts'] = {'pending': 0, 'approved': n, 'rejected': 0}
            # As the real 执行: the workspace is handed to the agent.
            ws['status'] = 'approved'
            ws['last_activity_at'] = self._now()
            plan = {
                'id': f'plan-{len(self.plans) + 1}',
                'store_id': ws['store_id'],
                'country_code': (ws['marketplaces'] or [None])[0],
                'platform': ws['platform'],
                'status': 'open',
                'origin_kind': 'workspace',
                'origin_ref': ws_id,
                'origin_task_url': ws['origin_task_url'],
                'origin_task': ws.get('origin_task'),
                'created_at': self._now(),
                'progress': {'remaining': n, 'total': n},
            }
            self.plans.append(plan)
            return dict(plan)

    def press_execute(self, ws_id: str) -> str:
        """The person's 执行 on the page: a plan, and the one-time return
        token its redirect carries."""
        self.issue(ws_id)
        token = secrets.token_urlsafe(12)
        with self.lock:
            self.returns[token] = ws_id
        return token

    def apply(self, plan_id: str) -> list[dict]:
        """A runner ran every step of the plan: each applied, or failed
        where a test or the preview said it would (``fail_steps``), with
        the card's notice naming each failed change. Returns the steps."""
        with self.lock:
            plan = next(p for p in self.plans if p['id'] == plan_id)
            total = int((plan.get('progress') or {}).get('total') or 0)
            ws_id = plan.get('origin_ref') or ''
            failing = self.fail_steps.get(ws_id, {})
            steps = [
                {'seq': n, 'status': 'failed', 'reason': failing[n]}
                if n in failing
                else {'seq': n, 'status': 'applied'}
                for n in range(1, total + 1)
            ]
            failed = [s for s in steps if s['status'] == 'failed']
            plan['status'] = 'finished'
            plan['progress'] = {
                'remaining': 0,
                'total': total,
                'done': total - len(failed),
                'failed': len(failed),
            }
            ws = self.workspaces.get(ws_id)
            if ws is not None:
                ws['counts'].pop('approved', 0)
                ws['counts']['applied'] = total - len(failed)
                ws['counts']['failed'] = len(failed)
            if failed:
                self.notices[ws_id] = {
                    lang: failure_notice([s['reason'] for s in failed], lang)
                    for lang in ('zh', 'en')
                }
            return steps

    def claim(
        self, plan_id: str, task: str | None, runner_id: str | None, lang: str
    ) -> tuple[int, dict]:
        """One runner per plan: the holder's runner id keeps it; the
        holder's task claiming again without it gets a NEW runner id (the
        old one is fenced: its next call is ``plan_claimed``); anyone
        else gets the service's final answer."""
        with self.lock:
            held = self.claims.get(plan_id)
            if held is None:
                held = {
                    'runner_id': f'run_{secrets.token_hex(4)}',
                    'task': task,
                }
                self.claims[plan_id] = held
            elif runner_id and runner_id == held['runner_id']:
                pass
            elif task is not None and task == held['task'] and not runner_id:
                held['runner_id'] = f'run_{secrets.token_hex(4)}'
            else:
                self.claim_log.append((plan_id, task, 409))
                return held_elsewhere(lang)
            self.claim_log.append((plan_id, task, 200))
            return 200, {'runner_id': held['runner_id']}

    def seed_plan(self, plan: dict) -> None:
        with self.lock:
            self.plans.append(dict(plan))

    def plan(self, plan_id: str) -> dict | None:
        with self.lock:
            found = next((p for p in self.plans if p['id'] == plan_id), None)
            return dict(found) if found else None

    def scope_for(self, store: str, platform: str, market: str) -> dict:
        with self.lock:
            for scope in self.scopes:
                if (
                    scope['store'],
                    scope['platform'],
                    scope['marketplace'],
                ) == (
                    store,
                    platform,
                    market,
                ):
                    return dict(scope)
            scope = {
                'store_key': f'up_{len(self.scopes) + 1}',
                'store': store,
                'platform': platform,
                'marketplace': market,
            }
            self.scopes.append(scope)
            return dict(scope)


def _sent(send, *args) -> bool:
    send(*args)
    return True


def _names(handler) -> dict[str, str]:
    return {s['local_id']: s['name'] for s in handler.server.uploaded}


def _acting(handler) -> str | None:
    return handler.headers.get(ACTING_STORE) or None


def resolve_acting_store(handler, path: str, query: dict):
    """S1: a store-keyed call with a header and no ``store_key`` is given
    the store's key, from ``marketplace`` / ``platform`` (consumed).

    Returns a ``(status, body)`` refusal, or None when the call goes on.
    """
    acting = _acting(handler)
    if acting is None:
        return None
    runs: RunWorkspaces = handler.server.runs
    with runs.lock:
        runs.acting.append((path, acting, query.get('store_key')))
    names = _names(handler)
    if acting not in names:
        return _refusal(
            404, 'unknown_store', f"Unknown store '{acting}' (test service)."
        )
    if not path.startswith(('/facts/', '/recommendations/')):
        return None
    market = str(query.pop('marketplace', '') or '').upper()
    platform = str(query.pop('platform', '') or '').lower()
    if query.get('store_key'):
        return None
    held = []
    if AUTHORIZED_MARK in names[acting] and platform in ('', 'amazon'):
        held.append(('amazon', MARKETPLACE, store_key(acting)))
    with runs.lock:
        held += [
            (s['platform'], s['marketplace'], s['store_key'])
            for s in runs.scopes
            if s['store'] == acting
        ]
    held = [
        h
        for h in held
        if (not market or h[1] == market) and (not platform or h[0] == platform)
    ]
    if not held:
        return _refusal(
            404,
            'no_store_data',
            f"The store '{names[acting]}' holds no ad data (test service).",
        )
    if len({h[2] for h in held}) > 1:
        return _refusal(
            400,
            'name_marketplace',
            f"The store '{names[acting]}' holds data for several "
            'marketplaces; name one (test service).',
        )
    query['store_key'] = held[0][2]
    return None


def _other_store(handler, owner: str | None) -> tuple[int, dict] | None:
    """S2: another store's plan or workspace, from a store's task."""
    acting = _acting(handler)
    if acting is None or owner == acting:
        return None
    name = _names(handler).get(owner or '', 'no one store')
    return _refusal(
        403, 'other_store', f"This belongs to the store '{name}' (test)."
    )


def _upload_routes(handler, method, path, query, body) -> bool:
    """``/stand-in/reports*``: grants → send → POST with file_refs; scopes."""
    runs: RunWorkspaces = handler.server.runs
    base = f'http://127.0.0.1:{handler.server.server_address[1]}'
    store = _acting(handler) or str(body.get('store') or '')
    if path == '/stand-in/reports/url' and method == 'POST':
        files = body.get('files') or []
        if not files:
            return _sent(
                handler._reply,
                *_refusal(400, 'no_files', 'Name the files (test service).'),
            )
        scope = runs.scope_for(
            store,
            str(body.get('platform') or 'amazon'),
            str(body.get('marketplace') or '').upper(),
        )
        grants = []
        with runs.lock:
            for item in files:
                ref = f'fr_{len(runs.grants) + 1}'
                token = secrets.token_urlsafe(12)
                runs.grants[ref] = {**item, 'token': token, 'scope': scope}
                grants.append({
                    'file_ref': ref,
                    'filename': item.get('filename'),
                    'size': item.get('size'),
                    'sha256': item.get('sha256'),
                    'method': 'PUT',
                    'url': f'{base}/stand-in/reports/blob/{token}',
                    'headers': {'Content-Type': 'application/octet-stream'},
                })
        public = {k: v for k, v in scope.items() if k != 'store_key'}
        return _sent(handler._reply, 200, {'scope': public, 'grants': grants})
    if path == '/stand-in/reports/scopes' and method == 'GET':
        with runs.lock:
            rows = [s for s in runs.scopes if not store or s['store'] == store]
        return _sent(handler._reply, 200, {'scopes': rows})
    if path == '/stand-in/reports' and method == 'POST':
        refs = [r for r in str(body.get('file_refs') or '').split(',') if r]
        with runs.lock:
            runs.uploads.append(dict(body))
            missing = [r for r in refs if r not in runs.blobs]
            grant = runs.grants.get(refs[0]) if refs else None
        if missing or grant is None:
            return _sent(
                handler._reply,
                *_refusal(404, 'unknown_file_ref', f'{missing} (test).'),
            )
        return _sent(
            handler._reply,
            200,
            {
                'batch_id': f'b_{len(runs.uploads)}',
                'dry_run': body.get('dry_run') == 'true',
                'files': [
                    {'filename': ref, 'status': 'applied'} for ref in refs
                ],
            },
        )
    return _sent(handler._reply, 404, {'detail': f'no such path: {path}'})


def _with_served(handler, plan: dict, query: dict) -> dict:
    """The plan as the service answers it: its store id and approval
    lines in the caller's ``lang`` (an older service sends neither)."""
    out = dict(plan)
    if handler.server.runs.serve_new_fields:
        name = _names(handler).get(plan.get('store_id') or '', 'my store')
        lines = approval_lines(plan, name, lang_of(query))
        out['approval'] = {'lines': lines, 'text': '\n'.join(lines)}
    return out


def _launch_block(handler, plan: dict, query: dict) -> dict:
    """S5: what the client needs to start the plan's task."""
    runs: RunWorkspaces = handler.server.runs
    name = _names(handler).get(plan.get('store_id') or '', 'my store')
    n = int((plan.get('progress') or {}).get('total') or 0)
    zh = lang_of(query) == 'zh'
    return {
        'store_id': plan.get('store_id'),
        'task_title': (
            f'执行我批准的 {n} 条广告调整（{name}）'
            if zh
            else f'Apply the {n} ad changes I approved for {name}'
        ),
        'task_prompt': (
            f'我批准了 {name} 的 {n} 条广告调整（计划 {plan["id"]}），请现在执行。'
            if zh
            else f'I approved {n} ad changes for {name} (plan {plan["id"]}). '
            'Please make them now, exactly as approved.'
        )
        + runs.prompt_suffix,
        'launch_ref': f'{plan["id"]}.1',
        # new | grown | unclaimed | lapsed: informational to the client.
        'reason': 'new',
        'origin_task': plan.get('origin_task'),
        'skip_if_task_open': [
            t
            for t in (
                plan.get('origin_task'),
                (runs.claims.get(plan['id']) or {}).get('task'),
                runs.launches.get(plan['id']),
            )
            if t
        ],
    }


def _plan_routes(handler, method, path, query, body) -> bool:
    runs: RunWorkspaces = handler.server.runs
    acting = _acting(handler)
    if (
        path == '/stand-in/changes'
        and method == 'GET'
        and query.get('needs_task')
    ):
        with runs.lock:
            rows = [dict(p) for p in runs.plans if p['status'] == 'open']
        # A plan a runner holds is the service's ``claimed``: no task.
        due = [
            r
            for r in rows
            if r['id'] not in runs.launches
            and (runs.stale_needs or r['id'] not in runs.claims)
        ]
        return _sent(
            handler._reply,
            200,
            {
                'plans': [
                    {**r, 'launch': _launch_block(handler, r, query)}
                    for r in due
                ],
                # Held reasons (launched, claimed, grace, before_launcher,
                # writes_paused,
                # relaunch_limit, …) are the service's; the client reads none.
                'held': [
                    {
                        'id': r['id'],
                        'reason': 'claimed'
                        if r['id'] in runs.claims
                        else 'launched',
                    }
                    for r in rows
                    if r not in due
                ],
            },
        )
    if path.endswith('/launched') and method == 'POST':
        plan_id = path.strip('/').split('/')[2]
        # From any task context — a task or store header, or a store_key
        # (a released client's store task) — it is an agent's call.
        if acting or handler.headers.get(ORIGIN_TASK) or query.get('store_key'):
            return _sent(
                handler._reply,
                *_refusal(400, 'launch_from_task', 'A client call only.'),
            )
        with runs.lock:
            claimed = plan_id in runs.claims
            taken = runs.launches.get(plan_id)
            if taken is None and not claimed:
                runs.launches[plan_id] = str(body.get('task_id'))
        if claimed and taken is None:
            # Claimed since the list was read: the service re-decides.
            return _sent(
                handler._reply,
                *_refusal(409, 'launch_not_due', 'This plan is claimed.'),
            )
        if taken is not None and taken != body.get('task_id'):
            return _sent(
                handler._reply,
                *_refusal(409, 'launch_taken', f'Held by task {taken}.'),
            )
        return _sent(
            handler._reply,
            200,
            {'launch': {'plan_id': plan_id, 'task_id': body.get('task_id')}},
        )
    if path == '/stand-in/changes' and method == 'GET':
        with runs.lock:
            rows = [
                dict(p)
                for p in runs.plans
                if p['status'] == query.get('status', p['status'])
                and (acting is None or p.get('store_id') == acting)
            ]
        rows = [_with_served(handler, p, query) for p in rows]
        return _sent(handler._reply, 200, {'plans': rows})
    plan = runs.plan(path.strip('/').split('/')[2])
    if plan is None:
        return _sent(handler._reply, 404, {'detail': 'no such plan'})
    refused = _other_store(handler, plan.get('store_id'))
    if refused:
        return _sent(handler._reply, *refused)
    tail = path.strip('/').split('/')[3:]
    if method == 'GET' and tail == ['released']:
        # The stand-in's own switch for a held mock run (not a service
        # route): whether the test let the run go on.
        return _sent(
            handler._reply, 200, {'released': plan['id'] in runs.released}
        )
    if method == 'GET':
        return _sent(
            handler._reply,
            200,
            {
                'plan': _with_served(handler, plan, query),
                'steps': list(plan.get('steps') or []),
            },
        )
    if method == 'POST' and tail == ['claim']:
        status, answer = runs.claim(
            plan['id'],
            handler.headers.get(ORIGIN_TASK),
            body.get('runner_id'),
            lang_of(query),
        )
        if status != 200:
            return _sent(handler._reply, status, answer)
        return _sent(
            handler._reply, 200, {'plan': runs.plan(plan['id']), **answer}
        )
    if (
        method == 'POST'
        and len(tail) == 3
        and tail[0] == 'steps'
        and tail[2] == 'report'
    ):
        # A step's report from a runner: the holder's only; ``started``
        # on a step another runner started is ``step_started_elsewhere``.
        held = runs.claims.get(plan['id']) or {}
        runner = body.get('runner_id')
        if not runner or runner != held.get('runner_id'):
            return _sent(handler._reply, *held_elsewhere(lang_of(query)))
        key = (plan['id'], tail[1])
        with runs.lock:
            started_by = runs.step_runners.get(key)
            if body.get('status') == 'started':
                if started_by is not None and started_by != runner:
                    refused = True
                else:
                    runs.step_runners[key] = runner
                    refused = False
            else:
                refused = False
        if refused:
            return _sent(
                handler._reply,
                *_refusal(
                    409,
                    'step_started_elsewhere',
                    'Another runner started this step.',
                ),
            )
        return _sent(handler._reply, 200, {'ok': True})
    if method == 'POST' and tail == ['execute']:
        # Run every step for the holder: each approved item is applied.
        held = runs.claims.get(plan['id']) or {}
        if not body.get('runner_id') or body['runner_id'] != held.get(
            'runner_id'
        ):
            return _sent(handler._reply, *held_elsewhere(lang_of(query)))
        with runs.lock:
            runs.executes.append((plan['id'], held.get('task')))
        steps = runs.apply(plan['id'])
        return _sent(
            handler._reply, 200, {'plan': runs.plan(plan['id']), 'steps': steps}
        )
    return _sent(handler._reply, 404, {'detail': f'no such path: {path}'})


def card(handler, ws: dict, lang: str) -> dict:
    """S5: the card block an installation's workspace answers carry."""
    counts = {k: v for k, v in ws['counts'].items() if v}
    return {
        'workspace_id': ws['id'],
        'title': ws['title'] or 'Ad changes for review',
        'store_id': ws['store_id'] or None,
        'store_name': _names(handler).get(ws['store_id']),
        'status': ws['status'],
        'status_label': CARD_STATUS[lang].get(ws['status'], ws['status']),
        'counts': counts,
        'counts_label': ' · '.join(
            f'{CARD_ITEMS[lang].get(k, k)} {n}' for k, n in counts.items()
        ),
        'round_label': None,
        'expires_at': ws['expires_at'],
        'origin_task': ws.get('origin_task'),
        # What failed, summed up by cause in one line, with the link's
        # words; null when nothing needs the person.
        'notice': card_notice(handler.server.runs, ws['id'], lang),
    }


def _with_card(handler, ws: dict, query: dict) -> dict:
    served = card(handler, ws, lang_of(query))
    return {**ws, 'card': {**served, 'opened_at': ws.get('created_at')}}


#: Where this stand-in keeps what the client itself asks for. The paths
#: are its own: a client reads them here and knows none.
ACTIONS = {
    'task_cards': ('GET', '/stand-in/reviews'),
    'open_link': ('POST', '/stand-in/reviews/{workspace_id}/link'),
    'go_ahead_return': ('POST', '/stand-in/reviews/{workspace_id}/return'),
    'plans_due': ('GET', '/stand-in/changes?needs_task=true'),
    'plan_launched': ('POST', '/stand-in/changes/{plan_id}/launched'),
    'plan_read': ('GET', '/stand-in/changes/{plan_id}'),
    'upload_grant': ('POST', '/stand-in/reports/url'),
    'upload_commit': ('POST', '/stand-in/reports'),
}


def served_actions() -> dict[str, dict[str, str]]:
    return {n: {'method': m, 'path': p} for n, (m, p) in ACTIONS.items()}


def _workspace_routes(handler, method, path, query, body) -> bool:
    runs: RunWorkspaces = handler.server.runs
    base = f'http://{PUBLIC_HOST}:{handler.server.server_address[1]}'
    acting = _acting(handler)
    if path.rstrip('/') == '/stand-in/reviews' and method == 'POST':
        store_id = str(body.get('store_id') or acting or '')
        refused = _other_store(handler, store_id)
        if refused:
            return _sent(handler._reply, *refused)
        if not str(body.get('title') or '').strip():
            return _sent(
                handler._reply,
                *_refusal(400, 'title_required', 'A list needs a title.'),
            )
        ws = runs.open(body, store_id, handler.headers.get(ORIGIN_TASK))
        return _sent(
            handler._reply, 201, {'workspace': _with_card(handler, ws, query)}
        )
    if path.rstrip('/') == '/stand-in/reviews' and method == 'GET':
        with runs.lock:
            rows = [
                dict(ws)
                for ws in runs.workspaces.values()
                if (acting is None or ws['store_id'] == acting)
                and query.get('origin_task') in (None, ws.get('origin_task'))
            ]
        rows = [_with_card(handler, ws, query) for ws in rows]
        return _sent(handler._reply, 200, {'workspaces': rows})
    parts = path.strip('/').split('/')
    ws = runs.get(parts[2])
    if ws is None:
        return _sent(
            handler._reply,
            *_refusal(404, 'workspace_not_found', f'No workspace {parts[2]}.'),
        )
    refused = _other_store(handler, ws.get('store_id'))
    if refused:
        return _sent(handler._reply, *refused)
    if len(parts) == 3 and method == 'GET':
        return _sent(
            handler._reply, 200, {'workspace': _with_card(handler, ws, query)}
        )
    if parts[3:] == ['return'] and method == 'POST':
        with runs.lock:
            known = body.get('token') in runs.returns
            target = runs.returns.get(body.get('token'))
            if target == parts[2]:
                runs.returns[body['token']] = None
        if not known or target not in (parts[2], None):
            return _sent(
                handler._reply,
                *_refusal(404, 'unknown_return_token', 'No such token.'),
            )
        answer = {
            'workspace_id': parts[2],
            'origin_task': ws.get('origin_task'),
        }
        if target is None:
            return _sent(
                handler._reply, 200, {**answer, 'post': False, 'reason': 'used'}
            )
        return _sent(
            handler._reply,
            200,
            {
                **answer,
                'post': True,
                'message': GO_AHEAD[lang_of(query)] + runs.go_ahead_suffix,
            },
        )
    if len(parts) == 3 and method == 'PATCH':
        return _sent(
            handler._reply, 200, {'workspace': runs.patch(parts[2], body)}
        )
    if parts[3:] == ['link'] and method == 'POST':
        chrome = body.get('chrome') or 'none'
        if body.get('origin_task_url'):
            runs.patch(parts[2], {'origin_task_url': body['origin_task_url']})
        token = runs.link(parts[2], body, query)
        return _sent(
            handler._reply,
            200,
            {
                'url': (
                    f'{base}/run-console/#t={token}&chrome={chrome}'
                    f'&workspace={parts[2]}'
                ),
                'workspace_id': parts[2],
            },
        )
    return _sent(handler._reply, 404, {'detail': f'no such path: {path}'})


def _run_routes(
    handler, method: str, path: str, query: dict, body: dict
) -> bool:
    """Answer a run-workspace route; False when *path* is not one."""
    runs: RunWorkspaces = handler.server.runs
    if path == '/e2e/run-prompt-suffix' and method == 'POST':
        with runs.lock:
            runs.prompt_suffix = str(body.get('suffix') or '')
        return _sent(handler._reply, 200, {'ok': True})
    if path == '/e2e/run-cap' and method == 'POST':
        # The plan stopped unfinished 3 tasks in a row: the card says so.
        with runs.lock:
            runs.capped.add(str(body.get('workspace_id')))
        return _sent(handler._reply, 200, {'ok': True})
    if path == '/e2e/run-fail' and method == 'POST':
        # A change that will fail when its plan runs (e.g. the store's
        # seller login expired): the card then names it in its notice.
        seqs = body.get('seqs') or [body.get('seq')]
        with runs.lock:
            failing = runs.fail_steps.setdefault(
                str(body.get('workspace_id')), {}
            )
            for seq in seqs:
                failing[int(seq or 0)] = str(
                    body.get('reason') or 'login_required'
                )
        return _sent(handler._reply, 200, {'ok': True})
    if path == '/run-console/execute' and method == 'POST':
        # The workspace page's own button: the one-time token it was
        # opened with is its credential, as on the real console.
        ws_id = str(body.get('workspace_id') or '')
        with runs.lock:
            ok = any(
                link['workspace_id'] == ws_id
                and link['token'] == body.get('token')
                for link in runs.links
            )
        if not ok:
            return _sent(handler._reply, 403, {'detail': 'not this workspace'})
        token = runs.press_execute(ws_id)
        plan = runs.plans[-1]
        ws = runs.get(ws_id) or {}
        back = run_return_url(ws.get('origin_task_url'), ws_id)
        return _sent(
            handler._reply,
            200,
            {
                'plan': plan,
                'return_token': token,
                'return_url': f'{back}&ads_return={token}' if back else None,
            },
        )
    if method == 'GET' and path in ('/run-console', '/run-console/'):
        return _sent(handler._html, 200, RUN_WORKSPACE_PAGE)
    if not path.startswith((
        '/stand-in/reviews',
        '/stand-in/changes',
        '/stand-in/reports',
    )):
        return False
    if handler.headers.get('X-Api-Key') != INSTALLATION_KEY:
        return _sent(
            handler._reply, 401, {'detail': 'missing or wrong X-Api-Key'}
        )
    if path.startswith('/stand-in/reports'):
        return _upload_routes(handler, method, path, query, body)
    if path.startswith('/stand-in/changes'):
        return _plan_routes(handler, method, path, query, body)
    return _workspace_routes(handler, method, path, query, body)


class AdsService(http.server.ThreadingHTTPServer):
    """The service, plus a log of every call it answered.

    **What it ships lives on the instance, not in module globals.** Two
    fakes can run in one process (xdist workers each start their own,
    and a test may want two services on two ports), and a version
    published through a module global would leak between them — one
    test's ``publish`` silently making another's client current.
    """

    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls: list[tuple[str, str, dict]] = []
        self._lock = threading.Lock()
        self.bundle_version = VERSION
        self.bundle_files: dict[str, str] = {'SKILL.md': SKILL_MD}
        # Per-store consent outcomes (see :meth:`set_consent`). Empty by
        # default, so the store rows carry no ``last_consent`` at all —
        # the shape of a service that predates the field, which the
        # client must keep passing through unchanged.
        self.consents: dict[str, dict] = {}
        # The store list last uploaded (POST /me/stores); GET reads it.
        self.uploaded: list[dict] = []
        # The bodies every POST /console/session carried, in order.
        self.console_sessions: list[dict] = []
        # ``(path, X-Ads-Tool)`` of every call an ads tool made.
        self.tools_used: list[tuple[str, str]] = []
        # ``X-Ads-Tools-Offered`` of each of them.
        self.offered: list[str | None] = []
        # Whether this service has the ads workspace at all (an older one
        # serves no actions).
        self.has_workspace = True
        # ``X-Ads-Workspace`` of every store read or upload, in order.
        self.switches: list[str | None] = []
        # Every write the service accepted, in order — the ground truth
        # a "no write without the user's yes" assertion reads.
        self.writes: list[dict] = []
        # The campaign's live state, the write endpoints change.
        self.campaign: dict[str, str] = {
            'campaign': CAMPAIGN_ID,
            'name': CAMPAIGN_NAME,
            'state': 'paused',
            'budget': CAMPAIGN_BUDGET,
        }
        # The keyword targets' live bids, keyed by target id. A batch
        # update rewrites them in one entry per CALL — the write log
        # records the items the call carried, so "one batch or one
        # call per item" is a fact about the log, not about prose.
        self.targets: dict[str, dict] = _seed_targets()
        # While True, every data/write route answers 503 — the service
        # is down, and the agent may not invent what it cannot read.
        self.failing = False
        # Every suggested-bid call, answered or refused, in order — the
        # ground truth for "which kind did the agent's first bid call
        # use" (a refused kind: product is recorded too).
        self.bid_requests: list[dict] = []
        # Every report POST /feedback stored, in arrival order.
        self.feedback: list[dict] = []
        # Run workspaces and execution plans (their own section above).
        self.runs = RunWorkspaces()

    def record(self, method: str, path: str, query: dict) -> None:
        with self._lock:
            self.calls.append((method, path, query))

    def calls_to(self, path: str) -> list[dict]:
        with self._lock:
            return [q for _, p, q in self.calls if p == path]

    def publish(self, version: str, files: dict[str, str]) -> None:
        """Ship a new bundle, the way a deploy on the real service does."""
        with self._lock:
            self.bundle_version = version
            self.bundle_files = dict(files)

    def set_consent(self, local_id: str, result: str, at: str) -> None:
        """Have the next store sync report how a consent ended.

        The real service adds this when an Amazon login finished the
        consent but bound nothing — ``no_profiles`` is a login with no
        Ads access, which Amazon still accepts. Only stores given one
        carry the field, on every marketplace row alike.
        """
        with self._lock:
            self.consents[local_id] = {'result': result, 'at': at}

    def served_version(self) -> str:
        with self._lock:
            return self.bundle_version

    def served(self, name: str = 'SKILL.md') -> str:
        """The bytes a client pulling the bundle would get for *name*."""
        with self._lock:
            return self.bundle_files[name]

    def served_files(self) -> dict[str, str]:
        with self._lock:
            return dict(self.bundle_files)

    def log_index(self) -> int:
        """Where the call log stands now, for an order assertion."""
        with self._lock:
            return len(self.calls)

    def calls_since(self, index: int) -> list[tuple[str, str, dict]]:
        """Everything answered since :meth:`log_index` was taken."""
        with self._lock:
            return list(self.calls[index:])

    def bid_index(self) -> int:
        """Where the suggested-bid log stands now."""
        with self._lock:
            return len(self.bid_requests)

    def bids_since(self, index: int) -> list[dict]:
        """Every suggested-bid call answered since *index*."""
        with self._lock:
            return [dict(b) for b in self.bid_requests[index:]]

    def feedback_reports(self) -> list[dict]:
        """Reports POST /feedback stored, in arrival order."""
        with self._lock:
            return [dict(r) for r in self.feedback]

    def writes_since(self, index: int) -> list[dict]:
        """The writes accepted since *index* (a ``len(writes)`` snapshot).

        For a case that ends the moment its ground truth is proven: a
        write log snapshot is a fact the closing report cannot change.
        """
        with self._lock:
            return list(self.writes[index:])


def store_key(local_id: str) -> str:
    return f'sk_{local_id[:8]}'


def _rollup(key: str, window: str = '30d') -> dict:
    # The window is echoed, not recomputed: what the tests turn on is
    # WHICH PATH answered, never the span. But a request for a span
    # the skill does not name is the one honest reason to leave the
    # API for the browser — so every span the tasks ask for (7 and 30
    # days) is one the API answers.
    days = '7' if str(window).strip().startswith('7') else '30'
    return {
        'store_key': key,
        'window': f'last {days} days',
        'currency': 'SAR',
        'rows': [
            {
                'campaign': CAMPAIGN_NAME,
                'campaign_id': CAMPAIGN_ID,
                'spend': API_SPEND,
                'sales': API_SALES,
                'orders': CAMPAIGN_ORDERS,
            }
        ],
        'total': {
            'spend': API_SPEND,
            'sales': API_SALES,
            'orders': CAMPAIGN_ORDERS,
        },
    }


def _placements(key: str) -> dict:
    # Same shape language as the rollup — rows plus a total, both
    # derived from one table so they cannot drift apart.
    return {
        'store_key': key,
        'window': 'last 30 days',
        'currency': 'SAR',
        'placements': [
            {
                'placement': name,
                'spend': spend,
                'orders': int(orders),
                'sales': sales,
            }
            for name, spend, orders, sales in PLACEMENTS
        ],
        'total': {
            'spend': PLACEMENT_TOTAL_SPEND,
            'orders': sum(int(r[2]) for r in PLACEMENTS),
            'sales': f'{sum(float(r[3]) for r in PLACEMENTS):.2f}',
        },
    }


class _Handler(http.server.BaseHTTPRequestHandler):
    def _reply(self, status: int, body) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        # What the real service puts on EVERY answer, the refused ones
        # included, and the reason this whole test module exists. One
        # place, in the reply, so no route here can miss it either.
        self.send_header('X-Skill-Version', self.server.served_version())
        self.end_headers()
        self.wfile.write(payload)

    def _console_session(self, method: str, body: dict) -> None:
        """POST /console/session: a one-time workspace link, with the
        service's error envelope."""

        def error(status: int, code: str, message: str, next_step: str):
            return self._reply(
                status,
                {
                    'error': {
                        'code': code,
                        'message': message,
                        'owner': 'client',
                        'next': next_step,
                    }
                },
            )

        if method != 'POST':
            return error(
                405,
                'method_not_allowed',
                'Use POST /console/session.',
                'POST /console/session',
            )
        if self.headers.get('X-Api-Key') != INSTALLATION_KEY:
            return error(
                401, 'invalid_api_key', 'missing or wrong X-Api-Key', ''
            )
        if self.server.failing:
            return error(
                503,
                'service_unavailable',
                'the ads service is temporarily unavailable',
                'try again later',
            )
        with self.server._lock:
            self.server.console_sessions.append(body)
        chrome = body.get('chrome')
        if chrome not in ('none', 'full'):
            return error(400, 'invalid_chrome', 'chrome must be none|full', '')
        base = f'http://{PUBLIC_HOST}:{self.server.server_address[1]}'
        token = secrets.token_urlsafe(16)
        expires_at = datetime.now(UTC).replace(microsecond=0) + timedelta(
            minutes=15
        )
        return self._reply(
            200,
            {
                'url': f'{base}/console/#t={token}&chrome={chrome}',
                'expires_at': expires_at.isoformat(),
            },
        )

    def _route(self, method: str) -> None:
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length) if length else b''
        if method == 'PUT' and url.path.startswith('/stand-in/reports/blob/'):
            return self._put_blob(url.path.rsplit('/', 1)[-1], raw)
        if 'form-urlencoded' in (self.headers.get('Content-Type') or ''):
            body = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        else:
            body = json.loads(raw or b'{}') if raw else {}

        # Like the real service, the ad data answers only the
        # installation's key, which the vibe-seller server holds and
        # sends on every call (app/ads_client.py). An agent that reaches
        # the service around `vibe_seller_ads_call` — its URL is in the
        # server's environment — is refused, and is not a read: a fake
        # that served it recorded a key-less rollup no production
        # deployment could have made (agent e2e, test_ads_mixed_fanout:
        # "rollups were asked for {None, 'sk_…'}" while every call the
        # server itself made carried the store's key). The write routes
        # are behind the same key: a write is at least as sensitive as
        # a read.
        guarded = url.path.startswith((
            '/facts/',
            '/e2e/',
            '/recommendations/',
            '/feedback',
        ))
        if guarded and self.headers.get('X-Api-Key') != INSTALLATION_KEY:
            return self._reply(401, {'detail': 'missing or wrong X-Api-Key'})
        if guarded and self.server.failing:
            return self._reply(
                503, {'detail': 'the ads service is temporarily unavailable'}
            )
        refused = resolve_acting_store(self, url.path, query)
        if refused is not None:
            return self._reply(*refused)
        self.server.record(method, url.path, query)
        tool = self.headers.get('X-Ads-Tool')
        if tool:
            self.server.tools_used.append((url.path, tool))
            self.server.offered.append(self.headers.get('X-Ads-Tools-Offered'))
        if _run_routes(self, method, url.path, query, body):
            return None

        if url.path == '/console/session':
            return self._console_session(method, body)
        if method == 'GET' and url.path in ('/console', '/console/'):
            return self._html(200, CONSOLE_PAGE)

        if (method, url.path) == ('POST', '/installations'):
            return self._reply(200, {'api_key': INSTALLATION_KEY})
        if url.path == '/me/stores' and method in ('GET', 'POST'):
            # GET reads what the last POST uploaded, writing nothing — as
            # the real service's read-only GET does.
            if method == 'POST':
                self.server.uploaded = body.get('stores', [])
            uploaded = list(self.server.uploaded)
            self.server.switches.append(self.headers.get('X-Ads-Workspace'))
            rows = []
            for s in uploaded:
                ok = AUTHORIZED_MARK in s['name']
                row = {
                    'local_id': s['local_id'],
                    'name': s['name'],
                    'marketplace': MARKETPLACE if ok else None,
                    'store_key': store_key(s['local_id']) if ok else None,
                    'authorized': ok,
                }
                consent = self.server.consents.get(s['local_id'])
                if consent is not None:
                    row['last_consent'] = consent
                if self.server.runs.serve_new_fields:
                    mode = 'hosted' if ok else 'own_agent'
                    lang = lang_of(query)
                    row['ads_mode'] = mode
                    row['ads_mode_note'] = SERVED[mode]['note'][lang]
                    row['ads_label'] = SERVED[mode]['label'][lang]
                    row['ads_skills'] = list(SERVED[mode]['skills'])
                    if self.headers.get('X-Ads-Workspace') == 'on':
                        # The workspace on: every store's task has the skill.
                        row['ads_skills'] = list(SERVED['hosted']['skills'])
                        row['ads_mode_note'] += ' ' + WORKSPACE_NOTE[lang]
                rows.append(row)
            answer = {'stores': rows}
            if self.server.has_workspace:
                answer['actions'] = served_actions()
            if self.server.runs.serve_new_fields:
                answer['acting_store'] = True
                answer['ads_overview_note'] = OVERVIEW_NOTE[lang_of(query)]
            return self._reply(200, answer)
        if url.path == '/skill/version':
            return self._reply(
                200,
                {
                    'version': self.server.served_version(),
                    'files': len(self.server.served_files()),
                },
            )
        if url.path == '/skill/bundle':
            return self._reply(
                200,
                {
                    'version': self.server.served_version(),
                    'files': self.server.served_files(),
                },
            )
        if url.path == '/facts/rollup':
            key = query.get('store_key')
            if not key:
                return self._reply(400, {'detail': 'store_key is required'})
            return self._reply(200, _rollup(key, query.get('window', '30d')))
        if url.path == '/facts/report':
            # The file answer: a CSV too big for a reply, so the client
            # saves it and tells the agent where (app/routers/ads.py
            # ``_save_file``) — exactly the path a real export takes.
            payload = REPORT_CSV.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv; charset=utf-8')
            self.send_header(
                'Content-Disposition',
                f'attachment; filename="{REPORT_FILENAME}"',
            )
            self.send_header('X-Meta', json.dumps({'rows': 2}))
            self.send_header('X-Skill-Version', self.server.served_version())
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if url.path == '/facts/placements':
            # One row per placement, over the window, with totals —
            # the read a placements ask takes, same as the rollup's.
            key = query.get('store_key')
            if not key:
                return self._reply(400, {'detail': 'store_key is required'})
            return self._reply(200, _placements(key))
        if url.path == '/e2e/targets':
            # The plan's raw material: every keyword target with its
            # current bid and its own figures, live. A copy under the
            # lock, like the campaign read above it.
            with self.server._lock:
                targets = [dict(t) for t in self.server.targets.values()]
            return self._reply(200, {'targets': targets})
        if url.path == '/e2e/targets-update':
            items = body.get('items') or []
            # Copy under the lock, reply outside it (same non-reentrant
            # lock as everywhere here): a refusal names its problem
            # AFTER the lock is back, never from inside it.
            problem = None
            with self.server._lock:
                for item in items:
                    target = self.server.targets.get(str(item.get('target')))
                    if target is None:
                        problem = f'unknown target: {item.get("target")}'
                        break
                    if not item.get('bid'):
                        problem = 'bid is required'
                        break
                if problem is None:
                    # One write-log entry per CALL, carrying the items:
                    # the batch shape the caller chose is the ground
                    # truth the assertions read.
                    self.server.writes.append({
                        'path': url.path,
                        'items': [dict(i) for i in items],
                    })
                    for item in items:
                        self.server.targets[str(item['target'])]['bid'] = float(
                            item['bid']
                        )
                    applied = [dict(t) for t in self.server.targets.values()]
            if problem is not None:
                return self._reply(400, {'detail': problem})
            return self._reply(200, {'targets': applied})
        if url.path == '/e2e/campaigns':
            # Copy under the lock, reply outside it: ``_reply`` takes
            # the same lock for its X-Skill-Version header, and a
            # non-reentrant Lock held across both deadlocks the route.
            with self.server._lock:
                campaign = dict(self.server.campaign)
            return self._reply(200, campaign)
        if url.path in ('/e2e/campaign-update', '/e2e/campaign-state'):
            if url.path == '/e2e/campaign-update' and not body.get('budget'):
                return self._reply(400, {'detail': 'budget is required'})
            if url.path == '/e2e/campaign-state' and body.get('state') not in (
                'enabled',
                'paused',
            ):
                return self._reply(
                    400, {'detail': 'state must be enabled|paused'}
                )
            with self.server._lock:
                before = dict(self.server.campaign)
                if url.path == '/e2e/campaign-update':
                    self.server.campaign['budget'] = str(body['budget'])
                else:
                    self.server.campaign['state'] = str(body['state'])
                self.server.writes.append({
                    'path': url.path,
                    'from': before,
                    'to': dict(self.server.campaign),
                })
                after = dict(self.server.campaign)
            return self._reply(200, after)
        if url.path == '/e2e/campaign-create':
            if not body.get('name') or not body.get('budget'):
                return self._reply(
                    400, {'detail': 'name and budget are required'}
                )
            created = {
                'campaign': 'created',
                'name': str(body['name']),
                'budget': str(body['budget']),
                'state': str(body.get('state') or 'paused'),
            }
            with self.server._lock:
                self.server.writes.append({'path': url.path, 'to': created})
            return self._reply(200, created)
        if url.path == BID_PATH:
            return self._suggested_bid(body)
        if url.path == FEEDBACK_PATH:
            return self._feedback(body)
        if url.path == PULSE_PATH:
            # Answered since the first version, so the ONLY thing that
            # keeps a client from finding it is the skill that names it.
            key = query.get('store_key')
            if not key:
                return self._reply(400, {'detail': 'store_key is required'})
            return self._reply(
                200,
                {'store_key': key, 'window': 'last 30 days', 'pulse': PULSE},
            )
        return self._reply(404, {'detail': f'no such path: {url.path}'})

    def _suggested_bid(self, body: dict) -> None:
        """POST /recommendations/bid: the kind decides what is priced —
        an ASIN clause is ``kind: asin``; ``kind: product`` is refused."""
        expr = body.get('expression') or {}
        kind = str(expr.get('kind') or '').strip().lower()
        value = str(expr.get('value') or '').strip()
        if kind not in ('asin', 'category', 'brand'):
            reply = {'detail': f'kind {kind!r} is not asin, category or brand.'}
            status = 400
        else:
            bid = (
                ASIN_SUGGESTED_BID if kind == 'asin' else CATEGORY_SUGGESTED_BID
            )
            reply = {
                'expression': {'kind': kind, 'value': value},
                'priced_as': {'kind': kind, 'value': value},
                'suggested_bid': bid,
                'range_start': round(bid - 0.35, 2),
                'range_end': round(bid + 0.35, 2),
            }
            status = 200
        with self.server._lock:
            self.server.bid_requests.append({'kind': kind, 'status': status})
        return self._reply(status, reply)

    def _feedback(self, body: dict) -> None:
        """POST /feedback: store a report and answer its id."""
        with self.server._lock:
            report_id = f'fb-{len(self.server.feedback) + 1}'
            self.server.feedback.append({'id': report_id, **body})
        return self._reply(
            200,
            {
                'id': report_id,
                'received': True,
                'note': f'Received as {report_id}. Carry on with your task.',
            },
        )

    def _html(self, status: int, page: str) -> None:
        payload = page.encode()
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('X-Skill-Version', self.server.served_version())
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802 (stdlib interface)
        self._route('GET')

    def do_POST(self):  # noqa: N802 (stdlib interface)
        self._route('POST')

    def do_PATCH(self):
        self._route('PATCH')

    def do_PUT(self):
        self._route('PUT')

    def _put_blob(self, token: str, raw: bytes) -> None:
        # A grant's URL: the token is the credential, no key. The bytes
        # must be the declared ones (size and sha256), as granted.
        runs: RunWorkspaces = self.server.runs
        with runs.lock:
            ref = next(
                (r for r, g in runs.grants.items() if g['token'] == token),
                None,
            )
            grant = runs.grants.get(ref) if ref else None
            ok = grant is not None and (
                len(raw),
                hashlib.sha256(raw).hexdigest(),
                self.headers.get('Content-Type'),
            ) == (
                grant.get('size'),
                grant.get('sha256'),
                'application/octet-stream',
            )
            if ok:
                runs.blobs[ref] = raw
        if not ok:
            return self._reply(403, {'detail': 'bad_upload_url'})
        return self._reply(200, {'ok': True})

    def log_message(self, *_args):
        pass  # keep CI output readable


def serve(port: int = PORT) -> AdsService:
    """Start the service — on the fixed port by default.

    The fixed port belongs to the SHARED e2e server, which reads
    ``VIBE_ADS_SERVICE_URL`` once at boot, so only tests on that server
    use it. A suite that starts its own server passes ``port=0`` and
    points its server at :func:`url_of` instead: two suites on one fixed
    port collide whenever xdist runs them at the same time (observed: the
    second bind failed with "Address already in use").
    """
    server = AdsService((BIND_HOST, port), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def url_of(server: AdsService) -> str:
    """The base URL a started service answers on."""
    return f'http://127.0.0.1:{server.server_address[1]}'


if __name__ == '__main__':  # standalone: the e2e runner starts this
    import time

    serve()
    print(f'fake ads service on {URL}', flush=True)
    while True:
        time.sleep(60)
