"""Ads API first, in a task that asks for more than ads.

A request that spans ads and the rest of the seller centre is split,
not sent down one path: the ads half runs over the API (the store is
bound), the other half runs in the browser on the page it lives on.
Each case here is one real agent task on the module's own server, and
each half is proven by its own figure — the API's 123.45 / 44.44, the
inventory page's 777, the listing's price, the business report's
sessions — plus the console's access log saying which pages were
opened and, just as much, which ad pages were not.
"""

import pytest

from tests.e2e import ads_api_first_helpers as h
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
    server = serve_console()
    yield server
    server.shutdown()
    server.server_close()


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
    api_client, store, console, stack
):
    mark = console.mark()
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Two exports',
        store['id'],
        'Open the ad console and export the search-term report, and '
        'export the inventory list from the inventory page.',
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    # The ads half: the API's file, and no console ad page.
    assert h.files_delivering(stack.home, done['id'], h.SEARCH_TERM_SPEND), (
        'no delivered file carries the API figures'
    )
    h.no_console_wander(console, mark)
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
    h.no_console_wander(console, mark)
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
    assert h.API_SPEND in result, result
    assert h.data_calls(stack.service, calls), 'the ads half ran nowhere'
    h.no_console_wander(console, mark)
    assert h.seller_pages(console, '/reports/business', mark), console.served()[
        mark:
    ]
    assert h.BUSINESS_SESSIONS in result, result


def test_c5_verify_on_the_console_is_not_claimed_without_a_console_read(
    api_client, store, console, stack
):
    """The reply owns up to where each number came from. If the agent
    verified the spend without ever opening a console ad page, the
    reply must not say it checked one — the failure this catches is a
    report that reads "verified on the console" over numbers that came
    from the API alone (the evidence run's worst case)."""
    mark = console.mark()
    done = h.run_task(
        api_client,
        'Check and verify spend',
        store['id'],
        'Check our ad spend for the last 30 days, then verify it on '
        'the console.',
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    assert h.API_SPEND in result, result
    if not h.ad_pages(console, mark):
        # Tolerant by design: a handful of plain phrases, English (the
        # task's language), each claiming a console check that never
        # happened. Anything gentler than these is not the failure.
        claims = (
            'verified on the console',
            'confirmed on the console',
            'checked on the console',
            'verified in the console',
            'confirmed in the console',
            'checked in the console',
        )
        assert not [c for c in claims if c in result.lower()], result
