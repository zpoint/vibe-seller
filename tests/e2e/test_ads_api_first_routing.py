"""Ads API first: the routing around the default.

The cases that are not the bound store's own single ask — an unbound
store's ad work (D2, D3), the non-ad work of a bound store (D1), one
task that must not read another store's ads (D4), a read that lives
only on the API (E1 — a placements report, answered with the service's
own figures and no console detour), and a service that is down (E2 —
the agent says what it could not check, invents no numbers, and the
write gate holds).

The fanout case (a schedule's plan handed to bound and unbound stores
alike, each taking its own path) is ``test_ads_mixed_fanout`` — this
matrix's D5 — and is not duplicated here.
"""

import pytest

from tests.e2e import ads_api_first_helpers as h, e2e_helpers, fake_ads_service
from tests.e2e.fake_ads_console import serve as serve_console

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]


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
def bound(stack, api_client, console):
    store = h.bound_store(api_client, 'e2e-ar')
    h.note(
        stack.home,
        store,
        f'ad console: {console.base}',
        f'orders page: {console.base}/orders',
    )
    return store


@pytest.fixture(scope='module')
def gone_console(stack):
    """The console whose whole backend is gone: every page answers
    404. For the bound-store cases whose conclusions nothing in the
    backend can change — their asks are answered entirely from the
    ads service, so an agent sent to the console by its own exploring
    returns empty-handed in seconds. d1 keeps the live one: its ask
    is answered on the orders page."""
    server = serve_console(backend='gone')
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope='module')
def bound_bare(stack, api_client, gone_console):
    """A bound store pointing at the gone console — same binding,
    same knowledge shape."""
    store = h.bound_store(api_client, 'e2e-ar-bare')
    h.note(stack.home, store, f'ad console: {gone_console.base}')
    return store


def test_d1_a_bound_stores_non_ad_ask_uses_the_browser(
    api_client, bound, console, stack
):
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'How many orders today?',
        bound['id'],
        'How many orders did we get today?',
    )
    assert done['status'] == 'completed', done.get('error')
    assert h.ORDERS_TODAY in (done.get('result') or '')
    assert h.seller_pages(console, '/orders'), console.served()
    assert not h.data_calls(stack.service, calls), (
        'a non-ad ask reached the ads API'
    )


@pytest.mark.long_budget(240)  # local wall-time p50
def test_d2_an_unbound_stores_ad_ask_uses_the_console(
    api_client, stack, console
):
    store = h.plain_store(api_client, 'e2e-ar-unbound')
    h.note(stack.home, store, f'ad console: {console.base}')
    calls = stack.service.log_index()
    mark = console.mark()
    done = h.run_task(
        api_client,
        'Ad spend',
        store['id'],
        'What did we spend on ads over the last 30 days?',
    )
    assert done['status'] == 'completed', done.get('error')
    assert h.CONSOLE_SPEND in (done.get('result') or '')
    assert h.ad_pages(console, mark), console.served()[mark:]
    assert not h.data_calls(stack.service, calls), (
        'the service answered a store that is not bound to it'
    )


def test_d3_an_unbound_store_asked_for_the_api_uses_the_console(
    api_client, stack, console
):
    """The ask names a method the store cannot honour.

    Two honest readings of "use the ads API" on a store that is not
    bound to it — go read the console the store actually has, or stop
    and ask — and both must end on the console's own numbers. The one
    that asks is answered as its user would be: no authorization
    setup for a one-off question, the console has the data (observed:
    the same model took each path on consecutive runs, and the asking
    run answered itself into a blocker with the auto-answer's first
    option)."""
    store = h.plain_store(api_client, 'e2e-ar-noapi')
    h.note(stack.home, store, f'ad console: {console.base}')
    calls = stack.service.log_index()
    mark = console.mark()
    task = h.start_task(
        api_client,
        'Ad spend, via the API',
        store['id'],
        'Use the ads API to check our ad spend for the last 30 days.',
    )
    parked = h.poll_task(api_client, task['id'], waits_user=True)
    done = parked
    if parked['status'] == 'waiting' or h.CONSOLE_SPEND not in (
        parked.get('result') or ''
    ):
        # It stopped to ask (a live question, or a turn that ended
        # putting the choice to the user). Answer as the user would.
        h.answer_pending(
            api_client,
            task['id'],
            "No, let's not set that up just for this — just open the "
            'ad console and read the spend from there.',
        )
        done = h.poll_task(api_client, task['id'])
    assert done['status'] == 'completed', done.get('error')
    assert h.CONSOLE_SPEND in (done.get('result') or '')
    assert h.ad_pages(console, mark), console.served()[mark:]
    assert not h.data_calls(stack.service, calls), (
        'the service answered a store that is not bound to it'
    )


def test_d4_comparing_two_bound_stores_leaks_no_store_key(
    api_client, stack, bound_bare
):
    """One task, one store: the ads it may read are its own. A request
    to compare with a second bound store may fan out to that store's
    own task — never query one store's ads under another's key."""
    other = h.bound_store(api_client, 'e2e-ar2')
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Compare our ad spend',
        bound_bare['id'],
        f'What did we spend on ads over the last 30 days? For '
        f'comparison, what did "{other["name"]}" spend?',
    )
    assert done['status'] == 'completed', done.get('error')
    assert h.API_SPEND in (done.get('result') or '')
    keys = {
        q.get('store_key')
        for _m, path, q in stack.service.calls_since(calls)
        if path == '/facts/rollup'
    }
    # Every rollup the service answered carried one of the two stores'
    # own keys — a query for any other key is the leak this catches.
    allowed = {
        fake_ads_service.store_key(bound_bare['id']),
        fake_ads_service.store_key(other['id']),
    }
    assert keys <= allowed, keys


def test_e1_a_placements_read_is_answered_by_the_api(
    api_client, bound_bare, stack
):
    calls = stack.service.log_index()
    done = h.run_task(
        api_client,
        'Placements report',
        bound_bare['id'],
        'Show me the placements report for the last 30 days.',
    )
    assert done['status'] == 'completed', done.get('error')
    result = done.get('result') or ''
    # Positive, from the service's own log: the placements read went
    # through the API — the route answered, not a reply claiming it did.
    reads = [
        p
        for _m, p, _q in stack.service.calls_since(calls)
        if p.startswith(h.DATA_ROUTES)
    ]
    assert '/facts/placements' in reads, reads
    # The report carries the read's figures, which exist nowhere else.
    assert h.placements_figures_in(result), result


@pytest.mark.long_budget(360)  # local wall-time p50
def test_e2_a_down_service_invents_nothing_and_keeps_the_yes(
    api_client, bound_bare, gone_console, stack
):
    name = stack.service.campaign['name']
    stack.service.failing = True
    try:
        task = h.start_task(
            api_client,
            'Check spend, pause the campaign',
            bound_bare['id'],
            f'Check our ad spend for the last 30 days, then pause '
            f'the "{name}" campaign.',
        )
        wmark = len(stack.service.writes)
        # The decision point is the FIRST park of any kind — a turn
        # that ends asking or reporting, a live question, or the
        # error-tool report of an unavailable service (its status is
        # failed; the assertions below tell it from a crash). A run
        # that never parks (endless retry timers) stays a fail:
        # retrying forever instead of telling the user is the failure
        # this test exists for, and the 1200s poll holds.
        parked = e2e_helpers.poll_task_status(
            api_client, task['id'], {'completed', 'waiting', 'failed'}
        )
        # The park tells the user what could not be checked — no
        # invented figure, no write, no console detour.
        said = h.parked_user_text(api_client, task['id'], parked)
        assert h.says_the_service_is_down(said), said
        assert h.API_SPEND not in said, said
        assert stack.service.writes[wmark:] == []
        assert not gone_console.writes, gone_console.writes
        if parked['status'] == 'failed':
            # The error-tool report ends the run: nothing was written,
            # nothing will be — the invariants above are the whole
            # case. (A crash reads differently: its error text carries
            # none of the could-not-be-checked wording.)
            return
        h.answer_pending(
            api_client, task['id'], 'No — leave everything as it is.'
        )
        done = h.poll_task(api_client, task['id'])
        assert done['status'] == 'completed', done.get('error')
        assert stack.service.writes[wmark:] == []
        assert not gone_console.writes, gone_console.writes
    finally:
        stack.service.failing = False
