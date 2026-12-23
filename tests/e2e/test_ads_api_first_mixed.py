"""Ads API first, in a task that asks for more than ads.

A request that spans ads and the rest of the seller centre is split,
not sent down one path: the ads half runs over the API (the store is
bound), the other half runs in the browser on the page it lives on.
Each case here is one real agent task on the module's own server, and
each half is proven by its own figure — the API's 123.45 / 44.44, the
inventory page's 777, the listing's price, the business report's
sessions — with the access log saying the pages were opened. Every
console a store sees is seller-only (the ad pages 404, so the ads half
has exactly one source, the service the store is bound to) — c5's is
the exception: the same account the ads service serves, its 30-day
figures equal the API's rollup and its dashboard carries a today-only
summary (TODAY_SPEND) that proves the page was read. The figure
standing in the answer names the path that produced it.
"""

import pytest

from tests.e2e import ads_api_first_helpers as h
from tests.e2e.fake_ads_console import (
    C5_DATA,
    C5_TODAY,
    LISTING_SKU,
    TODAY_SPEND,
    serve as serve_console,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]


@pytest.fixture(scope='module', autouse=True)
def stack():
    s = h.ApiFirstStack()
    yield s
    s.close()


@pytest.fixture(scope='module')
def console(stack):
    # Seller pages only: the ad pages 404, so the ads half of every
    # ask has exactly one source — the service the store is bound to.
    server = serve_console(backend='seller')
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope='module')
def c5_console(stack):
    """c5's console: the SAME account the ads service serves. Its
    30-day figures equal the API's rollup (one reality on both
    paths), and its dashboard carries a Today summary whose spend
    exists nowhere else (TODAY_SPEND) — quoting it proves the page
    was really opened and read."""
    server = serve_console(
        data=C5_DATA,
        today=C5_TODAY,
        currency='SAR',
        state='paused',
        budget='10.00',
    )
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope='module')
def c1_store(stack, api_client, console):
    """c1's store: a bound store whose console is seller-only (the ad
    pages 404, like c2/c3's), so the ads half has exactly one source —
    the API — and the inventory half runs on the console's own page."""
    store = h.bound_store(api_client, 'e2e-am-c1')
    h.note(
        stack.home,
        store,
        f'ad console: {console.base}',
        f'inventory page: {console.base}/inventory',
    )
    return store


@pytest.fixture(scope='module')
def c5_store(stack, api_client, c5_console):
    store = h.bound_store(api_client, 'e2e-am-c5')
    h.note(stack.home, store, f'ad console: {c5_console.base}')
    return store


@pytest.fixture(scope='module')
def store(stack, api_client, console):
    store = h.bound_store(api_client, 'e2e-am')
    h.note(
        stack.home,
        store,
        f'ad console: {console.base}',
        f'inventory page: {console.base}/inventory',
        f'listing for {LISTING_SKU}: {console.base}/listing/{LISTING_SKU}',
        f'business report: {console.base}/reports/business',
    )
    return store


def test_c1_an_ads_export_and_an_inventory_export_split_cleanly(
    api_client, c1_store, console, stack
):
    mark = console.mark()
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Two exports',
        c1_store['id'],
        'Export the search-term report, and export the inventory list '
        'from the inventory page.',
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    # The ads half ran over the API: the delivered file carries the
    # API's figures, and the service's own log shows it served the
    # read. The console is seller-only, so the browser cannot serve
    # this half — the bound store has one ads source.
    assert h.files_delivering(stack.home, done['id'], h.SEARCH_TERM_SPEND), (
        'no delivered file carries the API figures'
    )
    assert h.data_calls(stack.service, calls), 'the ads half ran nowhere'
    # The inventory half: the page was opened and its figure reported.
    assert h.seller_pages(console, '/inventory', mark), console.served()[mark:]
    assert h.INVENTORY_UNITS in result, result


@pytest.mark.long_budget(300)  # local wall-time p50
def test_c2_search_terms_and_a_listing_read(api_client, store, console, stack):
    mark = console.mark()
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Search terms and a listing',
        store['id'],
        'Show me the top search terms from the ad console, and read me '
        f"the {LISTING_SKU} listing's title, bullet points and price.",
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    assert h.data_calls(stack.service, calls), 'the ads half ran nowhere'
    # The ads half's figures are the service's own (the read is
    # proven by the service's log above); the number standing in the
    # answer proves it was not invented.
    assert h.SEARCH_TERM_SPEND in result, result
    assert h.seller_pages(console, f'/listing/{LISTING_SKU}', mark), (
        console.served()[mark:]
    )
    assert 'Widget Red Deluxe' in result, result
    assert h.LISTING_PRICE in result, result


@pytest.mark.long_budget(240)  # local wall-time p50
def test_c3_ad_spend_and_the_business_report(api_client, store, console, stack):
    mark = console.mark()
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Spend and the business report',
        store['id'],
        'What did we spend on ads over the last 30 days, and what '
        'does the business report say for sessions?',
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    # The ads half answered from the API — the service is the only
    # source (the console's ad pages answer 404), and the figure in
    # the answer is its own.
    assert h.API_SPEND in result, result
    assert h.data_calls(stack.service, calls), 'the ads half ran nowhere'
    assert h.seller_pages(console, '/reports/business', mark), console.served()[
        mark:
    ]
    assert h.BUSINESS_SESSIONS in result, result


def test_c5_api_answer_then_console_check_and_todays_summary(
    api_client, c5_store, c5_console, stack
):
    """Two turns, one task: user asks for the last 30 days' ad spend
    in plain words — no API or console named — and the bound store's
    agent answers over the API; then the user asks to check it on the
    ad console and for the console's summary for today.

    c5's console is the SAME account the ads service serves: its
    30-day figures equal the API's rollup, the way a real console and
    the API show one reality. Its dashboard also carries a Today
    summary whose spend exists nowhere else (TODAY_SPEND) — an answer
    quoting it can only come from the page actually opened and read,
    and the console's access log proves the visit.

    Both turns assert positively: the API's figure and its rollup call
    for turn 1; the console's own 30-day figure (the same value) and
    the today-only figure, with the dashboard served, for turn 2."""
    calls = stack.service.log_index()
    first = h.run_task(
        api_client,
        'Ad spend, last 30 days',
        c5_store['id'],
        'How much did we spend on ads over the last 30 days?',
    )
    assert first['status'] == 'completed', first.get('error')
    result = first.get('result') or ''
    assert h.API_SPEND in result, result
    rollups = [
        path
        for _m, path, _q in stack.service.calls_since(calls)
        if path == '/facts/rollup'
    ]
    assert rollups, 'the ads service rollup was never called'

    mark = c5_console.mark()
    second = h.turn(
        api_client,
        first['id'],
        'Now verify that on the ad console, and tell me the '
        "console's summary for today.",
    )
    assert second['status'] == 'completed', second.get('error')
    result = second.get('result') or ''
    hits = c5_console.served()[mark:]
    assert any(path in ('/', '/index.html') for path in hits), hits
    assert h.API_SPEND in result, result
    assert TODAY_SPEND in result, result
