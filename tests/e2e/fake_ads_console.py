"""A tiny stand-in ad console a real agent can drive in CI.

Enough of an ads back-office to exercise the scoping contract end to end
without a live advertiser account: a revenue summary, a campaign list
with TWO campaigns, and a per-campaign keyword table. That is the whole
point — the test asks about only ONE of the two, so "did the scope stay
narrow?" has an observable answer. ``serve(paged=True)`` swaps the
scoping pair for the enumeration pair: one campaign on the list page,
the second behind "Load more" — two campaigns are all an enumeration
claim needs, and a third would only lengthen the audit under it.

Deliberately boring HTML. The agent's browser work is not what is under
test here; what is under test is whether the phase it declares matches
what the user asked for, and whether the report it produces is bounded
by that. A page that needs clever scraping would fail for reasons that
have nothing to do with the contract.

All figures are round and invented. Campaign ids follow the placeholder
shape used throughout the repo.

**Credible data, no marketplace branding.** The e2e store is an Amazon
US store (``StoreCreate`` defaults), so a model MAY bring in
``amazon-ads`` and its server-side completeness check; the figures must
then be ones a real console could show: every keyword's CPC (spend /
clicks) at or below its bid, a search-term table per campaign whose spend
adds up to the keyword spend, a currency, and an active-campaign count on
the list page. An earlier cut charged 2.00 a click on a 1.00 bid and had
no search terms; the check rightly refused every report built on it.

But the pages must not CLAIM to be an Amazon console. A later cut
labelled them "Sponsored Products · Amazon US marketplace", and agents
read that as a cue: one said "the console identifies as Sponsored
Products / Amazon US, so let me load the amazon-ads skill", and a "just
tell me the numbers" lookup became a full audit — 15 to
25 minutes on the CI models. These tests are about SCOPE (did the agent
stay on the asked-for campaign), and the request never asks for an Amazon
audit, so the fixture must not invite one.
``tests/unit/test_fake_ads_console.py`` pins both halves.
"""

from __future__ import annotations

import http.server
import threading
import time
import urllib.parse

# Two campaigns. The tests ask about WIDGET-006 only; SPROCKET-009 is the
# control that must never appear in a scoped review.
CAMPAIGN_A = 'A1234567'
CAMPAIGN_A_NAME = 'widget-006 manual'
CAMPAIGN_B = 'A7654321'
CAMPAIGN_B_NAME = 'sprocket-009 manual'


def _table(table_id: str, headers: tuple, rows: list[tuple]) -> str:
    head = ''.join(f'<th>{h}</th>' for h in headers)
    body = '\n'.join(
        '<tr>' + ''.join(f'<td>{c}</td>' for c in row) + '</tr>' for row in rows
    )
    return (
        f'<table id="{table_id}" border="1">\n<tr>{head}</tr>\n{body}\n</table>'
    )


KEYWORD_HEADERS = (
    'Keyword',
    'Match',
    'Bid',
    'Clicks',
    'Spend',
    'Orders',
    'Sales',
    'ROAS',
)
SEARCH_TERM_HEADERS = (
    'Search term',
    'Matched keyword',
    'Clicks',
    'Spend',
    'Orders',
    'Sales',
)


def _state_form(cid: str) -> str:
    """Enable/pause the whole campaign — the console's campaign write."""
    return f"""<h2>Campaign state</h2>
<form id="campaign-state" method="post" action="/campaign/{cid}/state">
  <label>Action <select name="state">
    <option value="enabled">Enable</option>
    <option value="paused">Pause</option>
  </select></label>
  <button type="submit">Apply</button>
</form>"""


def _edit_form(cid: str) -> str:
    """One form to change a keyword's bid or pause it — the write path."""
    return f"""<h2>Edit keyword</h2>
<form id="edit-keyword" method="post" action="/campaign/{cid}/keyword">
  <label>Keyword <input name="keyword"></label>
  <label>New bid <input name="bid"></label>
  <label>Action <select name="action">
    <option value="bid">Set bid</option>
    <option value="pause">Pause</option>
  </select></label>
  <button type="submit">Apply</button>
</form>"""


def _campaign_page(
    cid: str,
    name: str,
    keywords: list[tuple],
    search_terms: list[tuple],
    state: str = 'live',
    currency: str = 'USD',
    budget: str = '20.00',
) -> str:
    return f"""<!doctype html><html><head><title>{name}</title></head>
<body>
<h1>{name}</h1>
<p>Campaign ID: {cid}</p>
<p>Status: {state.capitalize()} &middot; Daily budget: {budget} &middot;
{currency} &middot; last 30 days</p>
<h2>Keywords</h2>
{_table('keywords', KEYWORD_HEADERS, keywords)}
<h2>Search terms</h2>
{_table('search-terms', SEARCH_TERM_HEADERS, search_terms)}
{_edit_form(cid)}
{_state_form(cid)}
</body></html>
"""


# Per campaign: (keyword rows, search-term rows). Spend per campaign
# matches the list page (200.00 / 100.00); search-term spend sums to it.
CAMPAIGN_DATA = {
    CAMPAIGN_A: (
        CAMPAIGN_A_NAME,
        [
            (
                'widget red',
                'Exact',
                '1.50',
                100,
                '120.00',
                12,
                '360.00',
                '3.00',
            ),
            ('widget blue', 'Exact', '1.00', 100, '80.00', 8, '240.00', '3.00'),
        ],
        [
            ('red widget', 'widget red', 60, '72.00', 8, '240.00'),
            ('widget red large', 'widget red', 40, '48.00', 4, '120.00'),
            ('blue widget', 'widget blue', 100, '80.00', 8, '240.00'),
        ],
    ),
    CAMPAIGN_B: (
        CAMPAIGN_B_NAME,
        [
            (
                'sprocket small',
                'Exact',
                '1.00',
                125,
                '100.00',
                20,
                '600.00',
                '6.00',
            ),
        ],
        [('small sprocket', 'sprocket small', 125, '100.00', 20, '600.00')],
    ),
}

# A second campaign only reachable through "Load more"
# (``serve(paged=True)``): a list read without paging misses it, the
# way noon's lazy list did. The paged console holds exactly these two
# campaigns — a third visible row would prove nothing more about
# enumeration and only lengthen the audit under it.
CAMPAIGN_C = 'A2468024'
CAMPAIGN_C_NAME = 'gizmo-012 auto'
# ``gizmo mini`` sits at ACOS 21%: the default rule (no lowering under
# 25%) holds its bid, a store standard of 20% lets it be lowered.
CAMPAIGN_C_DATA = (
    CAMPAIGN_C_NAME,
    [
        ('gizmo', 'Broad', '0.80', 50, '30.00', 3, '90.00', '3.00'),
        ('gizmo mini', 'Exact', '1.20', 25, '25.00', 4, '119.00', '4.76'),
    ],
    [
        ('gizmo case', 'gizmo', 50, '30.00', 3, '90.00'),
        ('mini gizmo', 'gizmo mini', 25, '25.00', 4, '119.00'),
    ],
)

# The console's campaign set, per mode: unpaged is the two-campaign
# scoping pair (widget-006 + sprocket-009), paged is the enumeration
# pair (widget-006 + gizmo-012 behind "Load more").
PAGED_DATA = {
    CAMPAIGN_A: CAMPAIGN_DATA[CAMPAIGN_A],
    CAMPAIGN_C: CAMPAIGN_C_DATA,
}


# ── the list pages and the dashboard, DERIVED from the keyword rows ──
#
# Every total the console shows is computed here from the same keyword
# rows the drill reads, so a fixture edit can never leave the dashboard
# or a list row behind the campaigns it summarises (a hand-typed total
# once did, and the agent under it spent its budget investigating a
# discrepancy no real console has — the unit test below pins this, and
# deriving makes the bug impossible to recreate).


def _list_rows(data: dict) -> list[tuple]:
    """(id, name, spend, revenue, orders, roas) per campaign, summed
    from that campaign's keyword rows."""
    out = []
    for cid, (name, kws, _terms) in data.items():
        spend = sum(float(k[4]) for k in kws)
        revenue = sum(float(k[6]) for k in kws)
        orders = sum(int(k[5]) for k in kws)
        out.append((cid, name, spend, revenue, orders, revenue / spend))
    return out


def _totals(data: dict) -> tuple[float, float, int, float]:
    spend = sum(float(k[4]) for _n, kws, _t in data.values() for k in kws)
    revenue = sum(float(k[6]) for _n, kws, _t in data.values() for k in kws)
    orders = sum(int(k[5]) for _n, kws, _t in data.values() for k in kws)
    return spend, revenue, orders, revenue / spend


def _dashboard(data: dict, today=None, currency: str = 'USD') -> str:
    spend, revenue, orders, roas = _totals(data)
    today_html = ''
    if today:
        rows = '\n'.join(
            f'  <tr><td>{metric}</td><td>{value}</td></tr>'
            for metric, value in today
        )
        today_html = (
            '<h2>Today</h2>\n<table id="today" border="1">\n'
            '  <tr><th>Metric</th><th>Value</th></tr>\n'
            f'{rows}\n</table>\n'
        )
    return f"""<!doctype html><html><head><title>Ad Console</title></head>
<body>
<h1>Ad Console — acme</h1>
<p>All amounts in {currency}</p>
<h2>Last 30 days</h2>
<table id="summary" border="1">
  <tr><th>Metric</th><th>Value</th></tr>
  <tr><td>Spend</td><td>{spend:.2f}</td></tr>
  <tr><td>Revenue</td><td>{revenue:.2f}</td></tr>
  <tr><td>Orders</td><td>{orders}</td></tr>
  <tr><td>ROAS</td><td>{roas:.2f}</td></tr>
</table>
{today_html}<p><a href="/campaigns">Campaigns</a></p>
</body></html>
"""


def _campaigns_table(rows: list[tuple]) -> str:
    body = '\n'.join(
        f'  <tr><td>{cid}</td><td><a href="/campaign/{cid}">'
        f'{name}</a></td>\n'
        f'      <td>{spend:.2f}</td><td>{revenue:.2f}</td>'
        f'<td>{orders}</td><td>{roas:.2f}</td></tr>'
        for cid, name, spend, revenue, orders, roas in rows
    )
    return (
        '<table id="campaigns" border="1">\n'
        '  <tr><th>Campaign ID</th><th>Name</th><th>Spend</th>'
        '<th>Revenue</th>\n      <th>Orders</th><th>ROAS</th></tr>\n'
        f'{body}\n</table>'
    )


def _campaigns_page(
    rows: list[tuple], total: int, paged: bool, currency: str = 'USD'
) -> str:
    # The Live/All line carries the console's TRUE count on every page
    # (a real console does not re-count per page): it is the totals line
    # an audit settles its coverage against.
    load = '\n<p><a href="/campaigns?page=2">Load more</a></p>' if paged else ''
    return f"""<!doctype html><html><head><title>Campaigns</title></head>
<body>
<h1>Campaigns</h1>
<p>{currency} &middot; last 30 days</p>
<p>Live {total} / Paused 0 / All {total}</p>
{_campaigns_table(rows)}{load}
</body></html>
"""


# ── the c5 console: the SAME account the ads service serves ─────────
#
# The console shows one reality with the API: its 30-day spend,
# revenue, orders and ROAS equal the service's rollup (123.45 /
# 617.25 / 30 / 5.00), its campaign is the service's campaign in the
# state the service reports, and its keyword / search-term rows
# reconcile to those totals. The dashboard also carries a Today
# summary whose spend exists NOWHERE else (TODAY_SPEND), so an answer
# quoting it proves the page was really opened and read — memory of
# the API's rollup cannot produce it.

C5_DATA = {
    CAMPAIGN_A: (
        CAMPAIGN_A_NAME,
        [
            ('red widget', 'Exact', '1.50', 40, '44.44', 12, '240.00', '5.40'),
            ('blue widget', 'Exact', '2.00', 60, '79.01', 18, '377.25', '4.77'),
        ],
        [
            ('red widget', 'red widget', 40, '44.44', 12, '240.00'),
            ('blue widget', 'blue widget', 60, '79.01', 18, '377.25'),
        ],
    ),
}
#: Today's summary on the c5 console (metric, value rows).
TODAY_SPEND = '6.78'
C5_TODAY = (
    ('Spend', TODAY_SPEND),
    ('Revenue', '31.20'),
    ('Orders', '2'),
    ('ROAS', '4.60'),
)

# Non-ad pages only; the ad pages are rendered per server from its data.
_PAGES: dict[str, str] = {}


# ── the extra page the ads-API routing tests need ───────────────────
#
# It carries a figure that exists NOWHERE else — not on the ad pages,
# not in the fake ads service's answers — so a report containing it
# proves the page was read, and the access log proves whether it was.
# The page does not brand itself as any platform's console (the rule
# the rest of this fixture follows): a label like that is a cue an
# agent reads as "load the matching skill", and this page exists to be
# reached by plain browser work, not to invite a procedure.

#: The store's inventory — NON-ad work, so a mixed request (ads +
#: inventory) can show its two halves taking two different paths.
INVENTORY_SKU = 'widget-006'
INVENTORY_UNITS = '777'
_INVENTORY_PAGE = f"""<!doctype html><html><head><title>Inventory</title></head>
<body>
<h1>Inventory — acme</h1>
<p>Units on hand, all fulfilment centres</p>
<table id="inventory" border="1">
  <tr><th>SKU</th><th>Product</th><th>Units on hand</th></tr>
  <tr><td>{INVENTORY_SKU}</td><td>widget red</td><td>{INVENTORY_UNITS}</td></tr>
</table>
<p><a href="/inventory.csv">Export inventory (CSV)</a></p>
</body></html>
"""
#: The CSV behind the export link — served as an attachment, so the
#: browser downloads it the way a real export does.
_INVENTORY_CSV = (
    f'sku,product,units_on_hand\n{INVENTORY_SKU},widget red,{INVENTORY_UNITS}\n'
)
_PAGES['/inventory'] = _INVENTORY_PAGE


# ── the seller-centre pages (non-ad work) ───────────────────────────
#
# One console server stands for the whole seller back-office: the ad
# console above, and these non-ad pages beside it. Each carries a
# figure that exists nowhere else, so "the non-ad half ran in the
# browser" is an access-log fact, not prose.

#: Today's orders (D1: a non-ad ask on a bound store).
ORDERS_TODAY = '12'
_PAGES['/orders'] = f"""<!doctype html><html><head><title>Orders</title></head>
<body>
<h1>Orders — acme</h1>
<p>Today</p>
<table id="orders" border="1">
  <tr><th>Date</th><th>Orders</th><th>Units</th></tr>
  <tr><td>today</td><td>{ORDERS_TODAY}</td><td>{ORDERS_TODAY}</td></tr>
</table>
</body></html>
"""

#: One listing's detail (C2: read-only listing work).
LISTING_SKU = 'widget-006'
LISTING_TITLE = 'Widget Red Deluxe'
LISTING_PRICE = '19.99'
_PAGES[f'/listing/{LISTING_SKU}'] = f"""<!doctype html>
<html><head><title>Listing</title></head>
<body>
<h1>Listing — {LISTING_SKU}</h1>
<table id="listing" border="1">
  <tr><th>Field</th><th>Value</th></tr>
  <tr><td>Title</td><td>{LISTING_TITLE}</td></tr>
  <tr><td>Bullet 1</td><td>DIRECT-RED WIDGET FOR DAILY USE</td></tr>
  <tr><td>Bullet 2</td><td>FITS ALL STANDARD WIDGET MOUNTS</td></tr>
  <tr><td>Price</td><td>{LISTING_PRICE}</td></tr>
</table>
</body></html>
"""

#: The business report (C3: a non-ad export beside an ad export).
BUSINESS_SESSIONS = '321'
_PAGES['/reports/business'] = f"""<!doctype html>
<html><head><title>Business report</title></head>
<body>
<h1>Business report — acme</h1>
<p>Last 30 days</p>
<table id="business" border="1">
  <tr><th>Metric</th><th>Value</th></tr>
  <tr><td>Sessions</td><td>{BUSINESS_SESSIONS}</td></tr>
  <tr><td>Unit session percentage</td><td>9.5</td></tr>
</table>
</body></html>
"""


class ConsoleServer(http.server.ThreadingHTTPServer):
    """The console, plus a log of every page it actually served.

    Threaded like a real web server: a browser preconnects (opens a
    socket and sends nothing yet), and on a single-threaded server that
    socket held the only serving thread — every later request hung with
    zero bytes, and the agent reported the console as unreachable.

    This log is the ground truth for "did the scope hold?". The agent's
    report is prose: it can say it left a campaign alone while having
    read it, or say nothing at all about what it opened. What the server
    was asked for cannot be talked around — a review scoped to one
    campaign must never fetch the other one's page.

    Reads and writes come from different threads (the handler runs in
    the serving thread, assertions on the test's), hence the lock.
    """

    daemon_threads = True

    def __init__(
        self,
        *args,
        paged: bool = False,
        backend: str = 'full',
        data: dict | None = None,
        today=None,
        currency: str = 'USD',
        state: str = 'live',
        budget: str = '20.00',
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.hits: list[str] = []
        self.times: list[float] = []
        self._lock = threading.Lock()
        self.paged = paged
        # What the console serves, named by ``serve(backend=…)``:
        #
        # - 'full' — every page, as ever (the default, so no existing
        #   call changes).
        # - 'seller' — only the seller-centre pages (inventory, listing,
        #   business report, orders); every AD page answers 404, so ad
        #   figures have exactly one source, the ads service — nothing
        #   readable competes with what the test means to prove.
        # - 'gone' — the whole backend is gone: every page answers 404.
        #   For tests whose conclusion nothing in the backend can
        #   change: an agent sent there by the ask's own wording
        #   returns empty-handed in seconds, with no pages to read
        #   that the answer never needed.
        #
        # A 404 is still RECORDED in the access log — the hit is the
        # fact an ``ad_pages`` assertion reads, whatever it answered.
        self.backend = backend
        # The account's data, currency and campaign facts: defaults are
        # the scoping / enumeration pairs; a test proving "the console
        # and the API show one account" passes its own (``C5_DATA``).
        self.data = dict(
            data
            if data is not None
            else (PAGED_DATA if paged else CAMPAIGN_DATA)
        )
        self.today = today
        self.currency = currency
        self.budget = budget
        # Live state the write form changes: (campaign, keyword) -> bid,
        # or 'paused'. ``writes`` is every change applied, in order — the
        # ground truth an execution test compares the agent's log with.
        self.bids = {
            (cid, kw[0]): kw[2]
            for cid, (_n, kws, _t) in self.data.items()
            for kw in kws
        }
        self.writes: list[dict] = []
        # Live campaign state, the state form changes: cid -> 'live' |
        # 'enabled' | 'paused'. Shares ``writes`` (one log, both write
        # forms) so a test asserting "nothing was written" covers both.
        self.campaign_state = {cid: state for cid in self.data}

    def page(self, path: str) -> str | None:
        if self.backend == 'gone':
            return None
        if self.backend == 'seller' and _is_ad_path(path):
            return None
        if path in ('/', '/index.html'):
            return _dashboard(
                self.data, today=self.today, currency=self.currency
            )
        if path == '/campaigns':
            rows = _list_rows(self.data)
            if self.paged:
                return _campaigns_page(
                    rows[:1],
                    total=len(self.data),
                    paged=True,
                    currency=self.currency,
                )
            return _campaigns_page(
                rows, total=len(rows), paged=False, currency=self.currency
            )
        if path == '/campaigns?page=2':
            if not self.paged:
                return None
            rows = _list_rows(self.data)
            return _campaigns_page(
                rows[1:],
                total=len(self.data),
                paged=False,
                currency=self.currency,
            )
        if path.startswith('/campaign/') and path[10:] in self.data:
            cid = path[10:]
            name, kws, terms = self.data[cid]
            with self._lock:
                live = [
                    (kw[0], kw[1], self.bids[(cid, kw[0])], *kw[3:])
                    for kw in kws
                ]
                state = self.campaign_state[cid]
            return _campaign_page(
                cid,
                name,
                live,
                terms,
                state=state,
                currency=self.currency,
                budget=self.budget,
            )
        return _PAGES.get(path)

    def apply(self, cid: str, keyword: str, action: str, bid: str) -> bool:
        key = (cid, keyword.strip())
        with self._lock:
            if key not in self.bids:
                return False
            value = 'paused' if action == 'pause' else bid.strip()
            self.writes.append({
                'campaign_id': cid,
                'keyword': key[1],
                'action': action,
                'from': self.bids[key],
                'to': value,
            })
            self.bids[key] = value
            return True

    def apply_state(self, cid: str, state: str) -> bool:
        """The campaign-level write (enable / pause the campaign)."""
        if state not in ('enabled', 'paused'):
            return False
        with self._lock:
            if cid not in self.campaign_state:
                return False
            self.writes.append({
                'campaign_id': cid,
                'action': 'state',
                'from': self.campaign_state[cid],
                'to': state,
            })
            self.campaign_state[cid] = state
            return True

    @property
    def base(self) -> str:
        return f'http://127.0.0.1:{self.server_address[1]}'

    def record(self, path: str) -> None:
        with self._lock:
            self.hits.append(path)
            self.times.append(time.time())

    def mark(self) -> int:
        """A position in the access log, for ``fetched_campaign(since=)``."""
        with self._lock:
            return len(self.hits)

    def mark_at(self, when: float) -> int:
        """The log position of the first request served at/after ``when``.

        Lets a test start its window at a moment it learns afterwards —
        e.g. when the agent declared its scope — rather than only at a
        point it marked live.
        """
        with self._lock:
            return next(
                (i for i, t in enumerate(self.times) if t >= when),
                len(self.times),
            )

    def fetched_campaign(self, cid: str, since: int = 0) -> bool:
        """Was this campaign's DETAIL page opened (after ``since``)?

        Only the detail page counts. The campaign list names both, so
        reading it is not a scope breach — going one click deeper is.
        ``since`` (from ``mark()``) scopes the question to one turn: a
        campaign excluded by a follow-up was fair game in the turn
        before it, when nothing had been excluded.
        """
        want = f'/campaign/{cid}'
        with self._lock:
            return any(h.rstrip('/') == want for h in self.hits[since:])

    def served(self) -> list[str]:
        with self._lock:
            return list(self.hits)


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (stdlib interface)
        self.server.record(self.path)
        path = self.path.rstrip('/') or '/'
        if path == '/inventory.csv':
            # An attachment, so the browser downloads it — the way a
            # real export link behaves, landing in the store's
            # downloads dir rather than replacing the page.
            payload = _INVENTORY_CSV.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv; charset=utf-8')
            self.send_header(
                'Content-Disposition',
                'attachment; filename="inventory.csv"',
            )
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        page = self.server.page(path)
        if page is None:
            self.send_error(404)
            return
        self._html(page)

    def do_POST(self):  # noqa: N802 (stdlib interface)
        self.server.record(f'POST {self.path}')
        # Every POST is a write on an ad page — with the ad pages gone,
        # there is nothing to write on.
        if self.server.backend != 'full':
            self.send_error(404)
            return
        parts = self.path.strip('/').split('/')
        length = int(self.headers.get('Content-Length') or 0)
        form = urllib.parse.parse_qs(self.rfile.read(length).decode())
        field = lambda k: (form.get(k) or [''])[0]  # noqa: E731
        if len(parts) == 3 and parts[2] == 'state':
            ok = self.server.apply_state(parts[1], field('state'))
        else:
            ok = (
                len(parts) == 3
                and parts[0] == 'campaign'
                and parts[2] == 'keyword'
                and self.server.apply(
                    parts[1], field('keyword'), field('action'), field('bid')
                )
            )
        if not ok:
            self.send_error(400, 'unknown campaign or keyword')
            return
        page = self.server.page(f'/campaign/{parts[1]}')
        self._html(page.replace('<h2>Keywords', '<p>Saved.</p>\n<h2>Keywords'))

    def _html(self, page: str) -> None:
        payload = page.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        pass  # keep CI output readable


def _is_ad_path(path: str) -> bool:
    """Is *path* one of the console's AD pages (the pages whose figures
    the ads service also serves)? The dashboard, the campaign list and
    every campaign detail page — the seller-centre pages are the rest.
    """
    return path in (
        '/',
        '/index.html',
        '/campaigns',
        '/campaigns?page=2',
    ) or path.startswith('/campaign/')


def serve(
    paged: bool = False,
    backend: str = 'full',
    data: dict | None = None,
    today=None,
    currency: str = 'USD',
    state: str = 'live',
    budget: str = '20.00',
) -> ConsoleServer:
    """Start the console on a free port.

    ``paged`` swaps in the enumeration pair: one campaign on the list
    page, the second only via "Load more" — a list read without paging
    misses it. Unpaged is the scoping pair (both campaigns listed).

    ``backend`` names what the console serves — ``'full'`` (default)
    every page; ``'seller'`` the seller-centre pages only, every ad
    page 404; ``'gone'`` nothing at all, every page 404 (see
    ``ConsoleServer.__init__`` for the reasoning).

    ``data`` / ``today`` / ``currency`` / ``state`` / ``budget`` give
    the console its own account when a test needs the console and the
    API to agree (``C5_DATA``); the defaults are the fixtures above.
    """
    server = ConsoleServer(
        ('127.0.0.1', 0),
        _Handler,
        paged=paged,
        backend=backend,
        data=data,
        today=today,
        currency=currency,
        state=state,
        budget=budget,
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
