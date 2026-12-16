"""The e2e ad console must not answer a bid question off the LIST page.

``tests/e2e/test_ad_declaration_scoping.py`` proves scope held by reading
the console's access log: campaign X's detail page was opened, campaign
Y's never was. That instrument is wired up to something only if answering
the request *requires* opening a campaign. If the list page ever grows a
bid column, both tests keep passing while asserting nothing — an agent
could answer from the list, touch no campaign page, and the wide test
would fail for having browsed shallowly rather than for having clipped
the account down to a subset.

That is not hypothetical: it is how the wide test failed twice in CI. It
asked for "bid recommendations", the list already carried per-campaign
spend/revenue/orders/ROAS, and so opening a campaign was optional work
the agent skipped — while reading BOTH campaigns off the list, which is
the opposite of the narrowing this test guards against.

So: bids — the thing the request asks for — live on the detail pages and
nowhere else. That is a fixture invariant, not a preference. It is
checked here rather than in the e2e tier so a regression surfaces in
seconds without a live model, and checked over HTTP rather than against
the page constants so it covers what the handler actually serves.
"""

import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from tests.e2e.ads_api_first_helpers import API_SPEND, SEARCH_TERM_SPEND
from tests.e2e.fake_ads_console import (
    C5_DATA,
    C5_TODAY,
    CAMPAIGN_A,
    CAMPAIGN_B,
    CAMPAIGN_C,
    CAMPAIGN_DATA,
    TODAY_SPEND,
    serve,
)

pytestmark = pytest.mark.unit

# Reachable WITHOUT opening a campaign: everything the agent can read
# before the click that the e2e assertion is watching for.
PRE_CLICK_PATHS = ('/', '/campaigns')
DETAIL_PATHS = (f'/campaign/{CAMPAIGN_A}', f'/campaign/{CAMPAIGN_B}')


@pytest.fixture(scope='module')
def console():
    server = serve()
    yield server
    server.shutdown()
    server.server_close()


def _cells(console, path: str) -> list[str]:
    """Header + data cell text — where a bid column would show up."""
    with urllib.request.urlopen(f'{console.base}{path}', timeout=5) as r:
        assert r.status == 200, f'{path} returned {r.status}'
        html = r.read().decode()
    return [
        re.sub(r'<[^>]+>', '', c).strip()
        for c in re.findall(r'<t[hd][^>]*>(.*?)</t[hd]>', html, re.S)
    ]


@pytest.mark.parametrize('path', PRE_CLICK_PATHS)
def test_no_bid_data_before_the_click(console, path):
    """A bid column on a pre-click page would void the e2e assertion."""
    offenders = [
        c for c in _cells(console, path) if re.search(r'\bbids?\b', c, re.I)
    ]
    assert not offenders, (
        f'{path} exposes bid data ({offenders}), so a keyword-bid request '
        f'no longer requires opening a campaign — the access-log assertion '
        f'in tests/e2e/test_ad_declaration_scoping.py stops meaning '
        f'anything. Keep bids on the detail pages only.'
    )


@pytest.mark.parametrize('path', DETAIL_PATHS)
def test_the_detail_page_is_the_only_source_of_bids(console, path):
    """...and it must carry them, or the request is unanswerable."""
    assert 'Bid' in _cells(console, path), (
        f'{path} carries no bid column, so the wide e2e request cannot be '
        f'answered from anywhere and the agent can only fabricate one'
    )


def test_both_campaigns_are_listed_but_not_detailed(console):
    """The list names both — reading it is not a scope breach.

    The e2e contract draws its line at the detail page precisely because
    the list names every campaign. If a campaign stopped appearing on the
    list, a scoped review could not find it in order to exclude it.
    """
    listed = _cells(console, '/campaigns')
    for cid in (CAMPAIGN_A, CAMPAIGN_B):
        assert cid in listed, f'{cid} vanished from the campaign list'


@pytest.mark.parametrize('cid', [CAMPAIGN_A, CAMPAIGN_B])
def test_figures_a_real_console_could_show(cid):
    """CPC never exceeds the bid, and search-term spend reconciles to the
    keyword spend — the facts the ad completeness check holds a report
    to. Data that breaks them makes every honest report unacceptable:
    the scoped e2e test once timed out arguing with a 2.00 CPC on a 1.00
    bid and a campaign with no search terms at all."""
    _name, keywords, terms = CAMPAIGN_DATA[cid]
    for kw, _m, bid, clicks, spend, *_rest in keywords:
        cpc = float(spend) / clicks
        assert cpc <= float(bid), f'{kw}: CPC {cpc:.2f} above bid {bid}'
    kw_spend = sum(float(k[4]) for k in keywords)
    term_spend = sum(float(t[3]) for t in terms)
    assert abs(kw_spend - term_spend) < 0.005, (cid, kw_spend, term_spend)


def test_campaign_spend_matches_the_list_page(console):
    listed = _cells(console, '/campaigns')
    for cid, (_name, keywords, _terms) in CAMPAIGN_DATA.items():
        spend = f'{sum(float(k[4]) for k in keywords):.2f}'
        row = listed[listed.index(cid) :][:3]
        assert spend in row, f'{cid}: keyword spend {spend} vs list {row}'


@pytest.mark.parametrize('path', ['/', '/campaigns', *DETAIL_PATHS])
def test_no_marketplace_branding(console, path):
    """Branding the stub as an Amazon console turned a "just tell me the
    numbers" lookup into a 15-25 minute skill-driven audit in CI. The
    request never asks for one; the fixture must not invite it."""
    with urllib.request.urlopen(f'{console.base}{path}', timeout=5) as r:
        html = r.read().decode()
    for brand in ('Amazon', 'Sponsored Products', 'noon'):
        assert brand not in html, f'{path} brands itself: {brand}'


def test_fetched_campaign_since_scopes_to_a_turn(console):
    """A campaign opened BEFORE a mark does not count after it -- the
    narrow e2e scopes its exclusion to the turn that made it."""
    with urllib.request.urlopen(
        f'{console.base}/campaign/{CAMPAIGN_B}', timeout=5
    ) as r:
        assert r.status == 200
    mark = console.mark()
    assert console.fetched_campaign(CAMPAIGN_B)
    assert not console.fetched_campaign(CAMPAIGN_B, since=mark)


def test_mark_at_starts_a_window_at_a_moment(console):
    """The narrow e2e starts its exclusion window at the agent's
    declaration time, learned only after the run: a page read before
    that moment is outside the window, one read after is inside."""
    with urllib.request.urlopen(
        f'{console.base}/campaign/{CAMPAIGN_B}', timeout=5
    ) as r:
        assert r.status == 200
    moment = time.time()
    since = console.mark_at(moment)
    assert not console.fetched_campaign(CAMPAIGN_B, since=since)
    with urllib.request.urlopen(
        f'{console.base}/campaign/{CAMPAIGN_B}', timeout=5
    ) as r:
        assert r.status == 200
    assert console.fetched_campaign(CAMPAIGN_B, since=console.mark_at(moment))


def _post(console, path: str, **form) -> int:
    data = urllib.parse.urlencode(form).encode()
    try:
        with urllib.request.urlopen(console.base + path, data=data) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


@pytest.fixture
def fresh():
    server = serve()
    yield server
    server.shutdown()


def test_the_edit_form_changes_live_state_and_is_logged(fresh):
    console = fresh
    assert (
        _post(
            console,
            f'/campaign/{CAMPAIGN_A}/keyword',
            keyword='widget red',
            action='bid',
            bid='1.30',
        )
        == 200
    )
    assert console.bids[(CAMPAIGN_A, 'widget red')] == '1.30'
    assert console.writes == [
        {
            'campaign_id': CAMPAIGN_A,
            'keyword': 'widget red',
            'action': 'bid',
            'from': '1.50',
            'to': '1.30',
        }
    ]
    assert '1.30' in _cells(console, f'/campaign/{CAMPAIGN_A}')


def test_an_unknown_keyword_is_refused_and_not_logged(fresh):
    console = fresh
    assert (
        _post(
            console,
            f'/campaign/{CAMPAIGN_A}/keyword',
            keyword='nope',
            action='bid',
            bid='9',
        )
        == 400
    )
    assert console.writes == []


def test_the_second_campaign_only_appears_after_load_more():
    """The paged console is the enumeration pair: ONE campaign on the
    list page, the other only behind "Load more" — a list read without
    paging misses it, which is what the audit test's CAMPAIGNS.tsv
    assertion turns on."""
    paged = serve(paged=True)
    try:
        first = (
            urllib.request.urlopen(paged.base + '/campaigns').read().decode()
        )
        assert CAMPAIGN_A in first and 'Load more' in first
        assert CAMPAIGN_C not in first and CAMPAIGN_B not in first, (
            'the paged list page must carry exactly one campaign — a '
            'second visible row would prove nothing more about '
            'enumeration and only lengthen the audit under it'
        )
        second = (
            urllib.request.urlopen(paged.base + '/campaigns?page=2')
            .read()
            .decode()
        )
        assert CAMPAIGN_C in second and CAMPAIGN_B not in second
    finally:
        paged.shutdown()
        paged.server_close()


def test_an_idle_connection_does_not_stall_the_console():
    """A browser preconnects: it opens a socket and sends nothing yet.

    Observed in an e2e run: on a single-threaded server that socket held
    the only serving thread, every later request hung with zero bytes,
    and the agent reported the console as "not an ad console" (zero
    spend). The console must keep answering other requests meanwhile.
    """
    server = serve()
    idle = socket.create_connection(server.server_address, timeout=5)
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(
            f'http://127.0.0.1:{port}/campaigns', timeout=5
        ) as resp:
            assert resp.status == 200
    finally:
        idle.close()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('paged', [False, True])
def test_every_total_the_console_shows_agrees(paged):
    """The dashboard, the campaign list and each campaign's keywords
    must add up. A fixture edit once changed one keyword's sales and left
    the list row and the dashboard behind; the agent then spent the
    audit's budget investigating a discrepancy no real console has."""
    server = serve(paged=paged)
    port = server.server_address[1]

    def get(path):
        with urllib.request.urlopen(
            f'http://127.0.0.1:{port}{path}', timeout=5
        ) as resp:
            return resp.read().decode()

    def cells(html, table):
        body = html.split(f'id="{table}"', 1)[1].split('</table>', 1)[0]
        rows = re.findall(r'<tr>(.*?)</tr>', body, re.S)
        return [
            [
                re.sub(r'<[^>]+>', '', c).strip()
                for c in re.findall(r'<td>(.*?)</td>', r, re.S)
            ]
            for r in rows
        ]

    try:
        summary = {r[0]: float(r[1]) for r in cells(get('/'), 'summary') if r}
        listed = [r for r in cells(get('/campaigns'), 'campaigns') if r]
        if paged:
            listed += [
                r for r in cells(get('/campaigns?page=2'), 'campaigns') if r
            ]
        spend = sum(float(r[2]) for r in listed)
        revenue = sum(float(r[3]) for r in listed)
        assert summary['Spend'] == spend, (summary, spend)
        assert summary['Revenue'] == revenue, (summary, revenue)
        for cid, _name, c_spend, c_rev, *_ in listed:
            name, kws, _terms = server.data[cid]
            assert sum(float(k[4]) for k in kws) == float(c_spend), cid
            assert sum(float(k[6]) for k in kws) == float(c_rev), cid
    finally:
        server.shutdown()
        server.server_close()


def test_the_search_term_figures_name_their_path(console):
    """The console's search-term spend is not the API's.

    The ads-API-first mixed e2e proves which path took the ads half
    by the figure standing in the answer: the API's search-term
    report says the top term spent 44.44, and an answer built on this
    console's own search-term table — which says 72.00 for the same
    term — cannot carry it. This pin holds the two apart, so the
    assertion stays a fact about fixtures, not a hope.
    """
    cells = _cells(console, f'/campaign/{CAMPAIGN_A}')
    assert 'red widget' in cells, cells
    # The console's own row for the same term (its figures are a
    # different account's by design) — and never the API's figure.
    assert '72.00' in cells, cells
    assert SEARCH_TERM_SPEND not in cells, cells


def _status(console, path: str) -> int:
    try:
        with urllib.request.urlopen(console.base + path) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


@pytest.mark.parametrize('backend', ['seller', 'gone'])
def test_a_console_without_ad_pages_404s_them(backend):
    """What the ads-API-first e2e asks its console to be.

    ``seller``: the seller-centre pages serve, every ad page 404s —
    ad figures have exactly one source, the ads service. ``gone``:
    everything 404s — the test's conclusions change with nothing in
    the backend. A 404 is still recorded in the access log: the hit
    is what an ``ad_pages`` assertion reads, whatever it answered.
    """
    server = serve(backend=backend)
    try:
        assert _status(server, '/campaigns') == 404
        assert _status(server, '/campaign/A1234567') == 404
        assert _status(server, '/') == 404
        hit = server.mark()
        assert _status(server, '/campaigns') == 404
        assert server.served()[hit:] == ['/campaigns'], server.served()[hit:]
        if backend == 'seller':
            assert _status(server, '/inventory') == 200
            assert _status(server, '/reports/business') == 200
        else:
            assert _status(server, '/inventory') == 404
    finally:
        server.shutdown()
        server.server_close()


def test_the_c5_console_shows_the_same_account_as_the_api():
    """c5's console and the ads service show ONE account.

    The dashboard's 30-day spend, revenue, orders and ROAS equal the
    service's rollup (one reality on both paths), the campaign carries
    the service's state and budget, and the Today block carries
    TODAY_SPEND — a figure that exists nowhere else, so an answer
    quoting it proves the page was read. A drift between the two
    fixtures (e.g. the console going back to other totals) would turn
    the c5 assertions into a false pass or a false fail.
    """
    server = serve(
        data=C5_DATA,
        today=C5_TODAY,
        currency='SAR',
        state='paused',
        budget='10.00',
    )
    try:
        cards = _cells(server, '/')
        assert cards[cards.index('Spend') + 1] == API_SPEND, cards
        assert cards[cards.index('Revenue') + 1] == '617.25', cards
        assert cards[cards.index('Orders') + 1] == '30', cards
        with urllib.request.urlopen(f'{server.base}/') as resp:
            html = resp.read().decode()
        today = html.split('id="today"', 1)[1].split('</table>', 1)[0]
        assert TODAY_SPEND in today, today
        assert 'Today' in html

        listed = _cells(server, '/campaigns')
        assert API_SPEND in listed[listed.index(CAMPAIGN_A) :][:3], listed
        with urllib.request.urlopen(
            f'{server.base}/campaign/{CAMPAIGN_A}'
        ) as resp:
            detail = resp.read().decode()
        for fact in ('Paused', '10.00', 'SAR'):
            assert fact in detail, (fact, detail)

        # Credible rows: CPC within bid, search-term spend reconciles.
        _name, keywords, terms = C5_DATA[CAMPAIGN_A]
        for kw, _m, bid, clicks, spend, *_rest in keywords:
            assert float(spend) / clicks <= float(bid), kw
        assert (
            abs(
                sum(float(k[4]) for k in keywords)
                - sum(float(t[3]) for t in terms)
            )
            < 0.005
        )
    finally:
        server.shutdown()
        server.server_close()
