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
import http.server
import json
import os
import secrets
import threading
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get('E2E_ADS_SERVICE_PORT', '7791'))
URL = f'http://127.0.0.1:{PORT}'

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
        # The workspace availability, sticky (once visible, forever): set
        # the first time a store is authorized, never cleared — the real
        # service's tenants.workspace_unlocked_at.
        self.workspace_unlocked = False
        # The service's beta gate: a tenant off its allowlist is answered
        # ``available: false`` whatever it unlocked. POST
        # /e2e/workspace-gate flips it on a standalone run.
        self.workspace_gated = False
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

    def workspace_available(self, stores: list[dict]) -> bool:
        """Whether the workspace is available: sticky once unlocked, unless
        the tenant is gated off."""
        with self._lock:
            if any(AUTHORIZED_MARK in s['name'] for s in stores):
                self.workspace_unlocked = True
            return self.workspace_unlocked and not self.workspace_gated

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
        """POST /console/session: a one-time workspace link when a store
        is authorized, in the real service's error envelope."""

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
            uploaded = list(self.server.uploaded)
        chrome = body.get('chrome')
        if chrome not in ('none', 'full'):
            return error(400, 'invalid_chrome', 'chrome must be none|full', '')
        store_id = body.get('store_id')
        available = self.server.workspace_available(uploaded)
        authorized = [
            s
            for s in uploaded
            if AUTHORIZED_MARK in s['name']
            and (store_id is None or s['local_id'] == store_id)
        ]
        if not available or (store_id is not None and not authorized):
            return error(
                403,
                'no_authorized_store',
                'No authorized store for this installation.',
                'Authorize a store first.',
            )
        base = f'http://127.0.0.1:{self.server.server_address[1]}'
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
        body = json.loads(self.rfile.read(length) or b'{}') if length else {}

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
        self.server.record(method, url.path, query)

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
            available = self.server.workspace_available(uploaded)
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
                rows.append(row)
            return self._reply(
                200,
                {'stores': rows, 'workspace': {'available': available}},
            )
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
        if url.path == '/e2e/workspace-gate' and method == 'POST':
            with self.server._lock:
                self.server.workspace_gated = bool(body.get('gated'))
            return self._reply(
                200, {'gated': self.server.workspace_gated}
            )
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
    server = AdsService(('127.0.0.1', port), _Handler)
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
