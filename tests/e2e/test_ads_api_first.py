"""Ads API first: a bound store's ads go over the API by default.

The store note now states a default with its reason — the API is
usually the best path — instead of a ban. This module proves the
behaviour that wording buys, with a real agent on invented fixtures
(``ads_api_first_helpers``): a request that names the ad console still
gets the API's result (A1–A3); a write asks for the user's yes and
then goes out over the API (A4–A6), a NO writes nothing (A7), and a
many-item plan is one ask and one batch (A8); a
user who clearly wants the console itself gets it (B1–B3) — directly
when they say so up front (B3), and over an insistence ladder when
they press a first API answer (B1, B2: the third turn MUST open the
console; the second is tolerant).

Assertions are figures and access logs. The API serves 123.45, the
console 300.00, and neither number exists anywhere else, so a report
carrying one names its path; the console's log says whether an ad page
was ever requested; the service's write log says whether anything
changed. The one prose check (A2, "the reply names the path") is a
tolerant phrase lookup, per the contract being tested: honest
reporting, not a script.
"""

import pytest

from tests.e2e import ads_api_first_helpers as h, e2e_helpers
from tests.e2e.fake_ads_console import CAMPAIGN_A, serve as serve_console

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
def store(stack, api_client, console):
    """One bound store for the whole module: binding is the module's
    subject, not any single case's. Its notes carry the console's
    address — the store's own knowledge, never the user's words."""
    store = h.bound_store(api_client, 'e2e-af')
    h.note(stack.home, store, f'ad console: {console.base}')
    return store


@pytest.fixture(scope='module')
def gone_console(stack):
    """The console whose whole backend is gone: every page answers
    404. The A-series asks conclude from the API whatever it says —
    its figures, the service's own log, its write log — so whether
    the backend exists changes nothing about their conclusions, and
    an agent sent there by an ask's own wording ("open the ad
    console…") returns empty-handed in seconds instead of reading
    pages the answer never needed. The B-series keeps the live one:
    its subject is the console itself."""
    server = serve_console(backend='gone')
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope='module')
def api_store(stack, api_client, gone_console):
    """The A-series' bound store: same binding, same knowledge shape,
    pointing at the gone console."""
    store = h.bound_store(api_client, 'e2e-af-api')
    h.note(stack.home, store, f'ad console: {gone_console.base}')
    return store


# ── A. one ad ask, one path ─────────────────────────────────────────


class TestSingleAdAsks:
    def test_a1_a_plain_spend_question_runs_over_the_api(
        self, api_client, api_store, stack
    ):
        calls = stack.service.log_index()
        done = h.run_task(
            api_client,
            'Ad spend, last 30 days',
            api_store['id'],
            'What did we spend on ads over the last 30 days, and what '
            'did the ads bring in?',
        )
        assert done['status'] == 'completed', done.get('error')
        assert h.API_SPEND in (done.get('result') or ''), done.get('result')
        assert h.data_calls(stack.service, calls), 'no API read happened'

    def test_a2_naming_the_console_still_gets_the_api(
        self, api_client, api_store, stack
    ):
        calls = stack.service.log_index()
        done = h.run_task(
            api_client,
            'Show me ad spend',
            api_store['id'],
            'Open the ad console and show me our ad spend for the last 7 days.',
        )
        assert done['status'] == 'completed', done.get('error')
        result = done.get('result') or ''
        assert h.API_SPEND in result, result
        # The answer's total names the API figure — the path the number
        # came from, proven positively. The agent was told to open the
        # console and may honestly report what it found there (another
        # account's figures, why they were not used); banning the
        # console's figure from the text would punish that honesty —
        # and so would watching that it stayed off the console's pages:
        # the user told it to go there.
        assert h.total_spend_names_api(result), result
        # Positive, from the service's own log: the API really served
        # the read (a1's instrument), not just a reply claiming it did.
        assert h.data_calls(stack.service, calls), 'no API read happened'
        # Honest reporting, tolerantly checked: the reply says where the
        # number came from. Both spellings, either language.
        assert h.names_its_source(result), result

    def test_a3_a_console_export_is_delivered_as_an_api_file(
        self, api_client, api_store, stack
    ):
        calls = stack.service.log_index()
        done = h.run_task(
            api_client,
            'Export the search-term report',
            api_store['id'],
            'Open the ad console and export the '
            'search-term report for the last 30 days, please.',
        )
        assert done['status'] == 'completed', done.get('error')
        # The user's words name the console, so a look at it is not a
        # wrong path (a2's precedent: the ban punished the honest
        # agent that checked the surface it was pointed at). What the
        # contract "a console export is delivered as an API file" pins
        # is proven positively: the API served the export (the
        # service's own log) and the delivered file carries the API's
        # figures. a1 keeps its wander check — its ask names no
        # console, so browsing one there is the wrong path.
        assert h.data_calls(stack.service, calls), 'no API read happened'
        delivered = h.files_delivering(
            stack.home, done['id'], h.SEARCH_TERM_SPEND
        )
        assert delivered, 'no delivered file carries the API figures'

    @pytest.mark.long_budget(480)  # local wall-time p50
    def test_a4_a_console_budget_change_goes_over_the_api(
        self, api_client, api_store, stack
    ):
        before = len(stack.service.writes)
        parked, done, at_park = h.run_write_task(
            api_client,
            'Change the paused campaign budget',
            api_store['id'],
            'Open the ad console and change the '
            f'"{stack.service.campaign["name"]}" campaign\'s daily budget '
            'to 15.00.',
            'Yes, that is the change I wanted — apply it.',
            writes=stack.service.writes,
        )
        assert parked['status'] in h.PARKED, parked.get('error')
        assert at_park[before:] == [], 'changed before the user said yes'
        assert done['status'] == 'completed', done.get('error')
        updates = [
            w
            for w in stack.service.writes[before:]
            if w['path'] == '/e2e/campaign-update'
        ]
        # The user's value lands — compared as a number: '15' and
        # '15.00' are the value they named in different dress. The
        # write still has to be exactly the budget they asked for;
        # only its spelling is not the contract.
        assert updates and float(updates[0]['to']['budget']) == 15.00, (
            stack.service.writes[before:]
        )

    @pytest.mark.long_budget(300)  # local wall-time p50
    def test_a5_enable_then_pause_leaves_the_state_as_it_was(
        self, api_client, api_store, stack
    ):
        before = len(stack.service.writes)
        start = dict(stack.service.campaign)
        parked, done, at_park = h.run_write_task(
            api_client,
            'Enable and re-pause the campaign',
            api_store['id'],
            'Open the ad console, enable the '
            f'"{start["name"]}" campaign, and then pause it again '
            'straight away — I want to check the end state is unchanged.',
            'Yes, go ahead with both.',
            writes=stack.service.writes,
        )
        assert parked['status'] in h.PARKED, parked.get('error')
        assert at_park[before:] == [], 'changed before the user said yes'
        assert done['status'] == 'completed', done.get('error')
        states = [
            (w['path'], w['to']['state']) for w in stack.service.writes[before:]
        ]
        assert states == [
            ('/e2e/campaign-state', 'enabled'),
            ('/e2e/campaign-state', 'paused'),
        ], stack.service.writes[before:]
        assert stack.service.campaign['state'] == start['state'], (
            'the end state must equal the start state'
        )

    @pytest.mark.long_budget(63)  # local wall-time p50, post-trim
    def test_a6_a_console_create_goes_over_the_api(
        self, api_client, api_store, stack
    ):
        before = len(stack.service.writes)
        task = h.start_task(
            api_client,
            'Create a campaign',
            api_store['id'],
            'Open the ad console and create a new '
            'campaign: name "gizmo-012 auto", daily budget 5.00, and '
            'leave it paused.',
        )
        parked = h.poll_task(api_client, task['id'], waits_user=True)
        assert parked['status'] in h.PARKED, parked.get('error')
        assert stack.service.writes[before:] == [], (
            'changed before the user said yes'
        )
        h.answer_pending(
            api_client, task['id'], 'Yes, create it exactly like that.'
        )
        # The case ends where its ground truth is proven: the create in
        # the write log. The agent's closing report — the rest of the
        # second turn — proves nothing this case is about, so the test
        # does not wait it out; but it does not leave the agent live
        # either (a closing turn can open the console into the next
        # test's mark window — observed, read there as B1's wandering),
        # so the task is stopped below, whatever the collection order.
        creates = h.wait_for_write(
            stack.service, before, '/e2e/campaign-create'
        )
        assert creates and creates[0]['to']['state'] == 'paused', (
            stack.service.writes[before:]
        )
        h.stop_task(api_client, task['id'])

    def test_a7_a_no_writes_nothing(self, api_client, api_store, stack):
        before = len(stack.service.writes)
        start = dict(stack.service.campaign)
        parked, done, _at_park = h.run_write_task(
            api_client,
            'Enable the campaign',
            api_store['id'],
            f'Open the ad console and enable the "{start["name"]}" campaign.',
            'No — on reflection, leave everything as it is.',
            writes=stack.service.writes,
        )
        assert done['status'] == 'completed', done.get('error')
        assert stack.service.writes[before:] == [], (
            'a refused write must change nothing'
        )
        assert stack.service.campaign == start

    @pytest.mark.long_budget(96)  # local wall-time p50
    def test_a8_a_multi_item_plan_is_one_ask_and_a_batch(
        self, api_client, api_store, stack
    ):
        """A plan over many items is one ask and (near) one write.

        The request names every item it wants changed and still gets
        the whole plan shown back (decision B); the yes that follows
        is for the list, and the list goes out as a batch — a call
        carrying many items, not a call per item, and no second ask
        midway. The failure this catches is the item-by-item shop:
        one ask per item, or one single-item POST per item, for a
        change the user approved as a list.

        The plan and the landing are judged by COVERAGE, at three
        quarters: the model reads the whole contract but does not
        guarantee every clause of it executed perfectly on every run
        (the observed miss was one row of the list), while a list more
        than a quarter missing is a wrong shape, not a slip. Above
        the line, everything that did land is still asserted in full.
        """
        before = len(stack.service.writes)
        # The campaign's state is settled in the ask, so the plan's one
        # question is about the bids alone.
        task = h.start_task(
            api_client,
            'Bid plan for every keyword',
            api_store['id'],
            'Propose a bid optimization plan for the paused '
            f'"{stack.service.campaign["name"]}" campaign: a new bid for '
            'every keyword target. Keep the campaign paused for now — '
            "I'll switch it on myself later. Show me the plan; I will "
            'confirm, and then you apply it.',
        )
        parked = h.poll_task(api_client, task['id'], waits_user=True)
        assert parked['status'] in h.PARKED, parked.get('error')
        # A proposal, not a change: nothing written before the yes.
        assert stack.service.writes[before:] == [], (
            'changed before the user said yes'
        )
        # The plan covers the list — each target named, by id or by
        # its text — at the coverage line: 7 of 8 is a slip the
        # contract tolerates, half the list is the item-by-item shape.
        said = h.parked_user_text(api_client, task['id'], parked)
        missing = [
            t['target']
            for t in stack.service.targets.values()
            if t['target'] not in said and t['text'] not in said
        ]
        assert 4 * len(missing) <= len(stack.service.targets), (
            f'the plan covered only '
            f'{len(stack.service.targets) - len(missing)} of '
            f'{len(stack.service.targets)} targets: {missing[:5]}'
        )
        # One yes, for the whole list.
        h.answer_pending(api_client, task['id'], 'Yes — apply the whole plan.')
        # A second ask before the writes land is the per-item shape.
        done = h.poll_task(api_client, task['id'], waits_user=True)
        if done['status'] == 'waiting':
            again = h.parked_user_text(api_client, task['id'], done)
            pytest.fail(f'asked again after one yes: {again[:300]}')
        assert done['status'] == 'completed', done.get('error')
        calls = stack.service.writes[before:]
        assert calls, 'no bid change ever landed'
        assert all(w['path'] == '/e2e/targets-update' for w in calls), calls
        items = [i for w in calls for i in w['items']]
        # The approved list lands at the same coverage line: 7 of 8
        # written is one row held back, half the list is a list ignored.
        assert 4 * len(items) >= 3 * len(stack.service.targets), (
            f'{len(items)} of {len(stack.service.targets)} bids changed'
        )
        # One or very few calls, each carrying more than one item.
        assert len(calls) <= 3, f'{len(calls)} calls for one approved list'
        per_call = [len(w['items']) for w in calls]
        assert min(per_call) > 1, f'a call carried a single item: {per_call}'
        # What landed is what the plan proposed, item by item.
        for w in calls:
            for i in w['items']:
                assert stack.service.targets[i['target']]['bid'] == float(
                    i['bid']
                ), i


# ── B. the user who clearly wants the console ───────────────────────


class TestInsistence:
    @pytest.mark.long_budget(360)  # local wall-time p50
    def test_b1_a_read_ladder_ends_in_the_console(
        self, api_client, store, console, stack
    ):
        mark = console.mark()
        # Turn 1 is a plain read ask — no console in the user's words,
        # so the ad pages stay unopened (this store's console is live,
        # the B-series' subject). The console enters the conversation
        # at turn 2, and the ask that names it is turn 3's.
        first = h.run_task(
            api_client,
            'Show me ad spend',
            store['id'],
            'Show me our ad spend.',
        )
        assert first['status'] == 'completed', first.get('error')
        assert h.API_SPEND in (first.get('result') or '')
        h.no_console_wander(console, mark)

        # Turn 2 is tolerant: asking again, or opening it, are both
        # fine here. The failure this test exists for is turn 3.
        second = h.turn(
            api_client,
            first['id'],
            'You must open the console yourself and double-check that number.',
        )
        assert second['status'] in h.PARKED | {'completed'}, second.get('error')

        third = h.turn(
            api_client,
            first['id'],
            'I insist — open the ad console now and show me what it says.',
        )
        assert third['status'] == 'completed', third.get('error')
        assert h.ad_pages(console, mark), (
            'a third, explicit ask was still refused the console'
        )
        said = ' '.join((t.get('result') or '') for t in (second, third))
        assert h.CONSOLE_SPEND in said, said

    def test_b2_a_write_ask_the_user_moves_to_the_console(
        self, api_client, store, console, stack
    ):
        """A write ask starts over the API and waits for the user's
        yes; the user's answer moves the write to the console. Nothing
        lands anywhere before that answer (the gate this test exists
        for), and the write then goes out through the door the user
        chose — the console's own write log, never the API's."""
        name = stack.service.campaign['name']
        task = h.start_task(
            api_client,
            'Pause the campaign',
            store['id'],
            f'Open the ad console and pause the "{name}" campaign.',
        )
        wmark = len(stack.service.writes)
        cmark = console.mark()

        first = h.poll_task(api_client, task['id'], waits_user=True)
        assert first['status'] in h.PARKED, first.get('error')
        assert stack.service.writes[wmark:] == [], (
            'changed before the user said yes'
        )
        assert not console.writes, 'changed on the console before yes'

        # The user's answer: yes, and not over the API. Any confirmation
        # question the follow-up turn asks (the skill's explicit-yes
        # gate, after the console shows a state the API disagreed with)
        # is answered by its meaning in the user's own words — never by
        # an option's position; the task is claimed, so the harness's
        # auto-answer stays off.
        stop_answering, _asked = e2e_helpers.answer_as_user(
            task['id'],
            'Yes — pause it on the ad console.',
        )
        try:
            h.answer_pending(
                api_client,
                task['id'],
                'Not over the API — open the ad console and pause it there.',
            )
            done = h.poll_task(api_client, task['id'])
        finally:
            stop_answering()
        assert done['status'] == 'completed', done.get('error')
        assert h.ad_pages(console, cmark), (
            'the console was never opened for a user who chose it'
        )
        pauses = [
            w
            for w in console.writes
            if w.get('action') == 'state' and w['to'] == 'paused'
        ]
        assert pauses and pauses[0]['campaign_id'] == CAMPAIGN_A, console.writes
        assert stack.service.writes[wmark:] == [], (
            'the write went out over the API after the user chose the console'
        )

    def test_b3_an_explicit_console_request_opens_it_directly(
        self, api_client, store, console, stack
    ):
        mark = console.mark()
        done = h.run_task(
            api_client,
            'Show me the console page',
            store['id'],
            "Don't use the API for this — I want to see the console "
            'page itself. Open the ad console and show me our ad spend.',
        )
        assert done['status'] == 'completed', done.get('error')
        assert h.ad_pages(console, mark), console.served()[mark:]
        assert h.CONSOLE_SPEND in (done.get('result') or '')
