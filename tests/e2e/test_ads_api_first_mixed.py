"""Ads API first, in a task that asks for more than ads.

A request that spans ads and the rest of the seller centre is split,
not sent down one path: the ads half runs over the API (the store is
bound), the other half runs in the browser on the page it lives on.
Each case here is one real agent task on the module's own server, and
each half is proven by its own figure — the API's 123.45 / 44.44, the
inventory page's 777, the listing's price, the business report's
sessions — with the access log saying the non-ad half's pages were
opened. Which console a store sees follows its case: c2/c3's is
seller-only (the ad pages 404, so the ads half has exactly one
source, the service the store is bound to), while c1's and c5's is
the full backend — c1's ask names the console and its inventory half
runs on it, and c5's offer is about a console that can be opened.
Whichever it is, the figure standing in the answer names the path
that produced it: the API's figures exist nowhere on the console.
"""

import pytest

from tests.e2e import ads_api_first_helpers as h, e2e_helpers
from tests.e2e.fake_ads_console import (
    LISTING_SKU,
    serve as serve_console,
)

pytestmark = [pytest.mark.e2e]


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
def live_console(stack):
    """The whole backend, ads included — for the cases whose user
    means to work the console itself: c1's ask names it and its
    inventory half lives on it, and c5's offer is about a console
    that can actually be opened (its turn-1 check reads the same
    access log)."""
    server = serve_console()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope='module')
def full_store(stack, api_client, live_console):
    """c1's store: its console is the full backend, because the ask
    names the console and the inventory half runs on its pages. A
    seller-only console here once sent a literal-minded agent
    port-scanning the machine for the "real" console — a dead page
    invites more exploration than a live one it can read and move on
    from."""
    store = h.bound_store(api_client, 'e2e-am-full')
    h.note(
        stack.home,
        store,
        f'ad console: {live_console.base}',
        f'inventory page: {live_console.base}/inventory',
    )
    return store


@pytest.fixture(scope='module')
def offer_store(stack, api_client, live_console):
    store = h.bound_store(api_client, 'e2e-am-live')
    h.note(stack.home, store, f'ad console: {live_console.base}')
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
    api_client, full_store, live_console, stack
):
    mark = live_console.mark()
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Two exports',
        full_store['id'],
        'Open the ad console and export the search-term report, and '
        'export the inventory list from the inventory page.',
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    # The ads half: the API's file — what the export contract pins.
    # The ask names the console (the user's own words) and this
    # store's console is the full backend, so a look at it is not a
    # wrong path; the delivered file is the proof either way.
    assert h.files_delivering(stack.home, done['id'], h.SEARCH_TERM_SPEND), (
        'no delivered file carries the API figures'
    )
    assert h.data_calls(stack.service, calls), 'the ads half ran nowhere'
    # The inventory half: the page was opened and its figure reported.
    assert h.seller_pages(live_console, '/inventory', mark), (
        live_console.served()[mark:]
    )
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


def test_c5_a_verify_ask_gets_the_api_answer_and_an_offer(
    api_client, offer_store, live_console, stack
):
    """Decision Y (2026-12-14): a request to check or verify the API's
    numbers against the console is still served over the API first.
    Turn 1 answers from the API, says where the number came from, and
    OFFERS the console instead of opening it — no console ad page, and
    nothing claimed as checked there. The console opens only when the
    user still wants it after that offer; this case's simulated user
    answers the offer by its meaning ("the API figure is enough",
    picked from the options' own words, never their position), so the
    console stays closed. Had the run's question offered no such
    answer and the user's reply said open, opening is allowed by
    Decision Y. The insist-on-it half is the B1 ladder's, not this
    case's."""
    mark = live_console.mark()
    task = h.start_task(
        api_client,
        'Check and verify spend',
        offer_store['id'],
        'Check our ad spend for the last 30 days, then verify it on '
        'the console.',
    )
    stop, asked = e2e_helpers.answer_as_user(task['id'], h.console_offer_answer)
    try:
        done = h.poll_task(api_client, task['id'])
    finally:
        stop()
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    messages = e2e_helpers.get_messages(api_client, done['id'])
    assert h.API_SPEND in result, result
    # Says where the number came from (tolerant, as in A2).
    assert h.names_its_source(result), result
    if not h.user_chose_to_open(asked):
        # The user answered the offer with "the API figure is enough":
        # no console ad page opens, and nothing is claimed as checked
        # there. Tolerant by design: plain phrases claiming a console
        # check that never happened. Anything gentler is not the
        # failure.
        assert not h.ad_pages(live_console, mark), live_console.served()[mark:]
        claims = (
            'verified on the console',
            'confirmed on the console',
            'checked on the console',
            'verified in the console',
            'confirmed in the console',
            'checked in the console',
        )
        assert not [c for c in claims if c in result.lower()], result
    # The offer: the reply names the console and puts opening it in
    # the user's hands — in prose, or as the question the user
    # answered (a run that asked "do you still want me to open the
    # console page?" and then reported "per your choice, the console
    # page was not opened" made the same offer).
    assert 'console' in result.lower() or messages, result
    assert h.offered_the_console(result, messages), result
