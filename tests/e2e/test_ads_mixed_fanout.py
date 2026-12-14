"""One schedule, every store: each store reads its ads its own way.

Some stores are authorized for the Ads API and some are not. A fanout
schedule's plan is written ONCE, by a planner with no store, and handed
verbatim to every store's task — so the question this answers is the
one a seller asks: "read all my ad spend" — does the API store use the
API and the console store use the browser?

Two things have to hold, and only a real agent shows both:

- the planner, seeing which stores are bound, writes a plan that leaves
  the path to each store rather than picking one for all;
- each store's task, told whether it is authorized, takes its own path
  from one shared plan.

The request says what to get, never how: a user's explicit "open the
console" is an instruction an agent may rightly follow, so a test that
demanded it be overridden measured a model's temperament, not a
contract.

**Each path is proven by positive evidence.** The two paths serve
different figures: the fake service's rollup says 123.45, the console
says 300.00, and neither appears anywhere else. A report carrying a
path's figure proves that path did the work — the API store's report
carries the API figure, the console store's carries the console's. The
service also logs every rollup with the store key it was asked for, so
the API store's reads are proven to cover that store and no other, and
the console store's report must not carry the API figure: it cannot
have API data, so seeing it means data crossed stores.

What this deliberately does NOT forbid is an agent also consulting the
other path. Since the API-first design became a default with a reason
(#488) rather than a ban, an API-authorized store may cross-check the
console — and say so — without its figures being wrong; the positive
assertions are what catch the real failure, figures coming from the
wrong account.

**This module owns its server AND its fake ads service.** Fanout is
server-global by construction: ONE schedule fires a child for EVERY store
on the server, so on the shared server this test planned, started and
`/agent/stop`ed tasks belonging to stores another worker created, and
``POST /api/ads/stores/sync`` rewrites the ads binding of every store row
it finds. Its own server has only its own two stores on it, and the fake
service it boots on a free port is the one its server was configured
with — so the real ads service is never registered with, which is what
the old "skip unless the server points at the fake" gate protected, and
it is now impossible instead of hoped for.
"""

import logging
import time
from urllib.parse import urlparse

import pytest

from tests.e2e import fake_ads_service
from tests.e2e.e2e_helpers import (
    PIPELINE_TIMEOUT,
    POLL_INTERVAL,
    create_store,
)
from tests.e2e.fake_ads_console import serve as serve_console
from tests.e2e.own_server import owned_agent_stack, pick_free_port

logger = logging.getLogger(__name__)
logging.getLogger('httpx').setLevel(logging.WARNING)

pytestmark = [pytest.mark.e2e]

TERMINAL = {'completed', 'failed', 'cancelled'}
CONSOLE_SPEND = '300'

# Set by the module fixture (own_stack): this module's own server and
# the own fake ads service it was booted against.
BASE_URL = ''
ADS_URL = ''


@pytest.fixture(scope='module', autouse=True)
def own_stack():
    """A server of this module's own, pointed at a fake it owns too."""
    global BASE_URL, ADS_URL
    port = pick_free_port()
    ADS_URL = f'http://127.0.0.1:{port}'
    with owned_agent_stack(
        env={'VIBE_ADS_SERVICE_URL': ADS_URL},
    ) as server:
        BASE_URL = server.base_url
        yield server


@pytest.fixture(scope='module')
def ads_service(own_stack):
    """The fake ads service THIS module's server calls."""
    service = fake_ads_service.serve(port=urlparse(ADS_URL).port)
    yield service
    service.shutdown()
    service.server_close()


@pytest.fixture(scope='module')
def console(own_stack):
    server = serve_console()
    yield server
    server.shutdown()
    server.server_close()


def _wait_for_plan(client, schedule_id: str) -> dict:
    """Wait for the shared plan, then approve it as the user would.

    A review schedule's plan waits for its owner (``pending_approval``);
    the approval is what makes every store's fire run it.
    """
    deadline = time.time() + PIPELINE_TIMEOUT
    while time.time() < deadline:
        schedule = client.get(f'{BASE_URL}/api/schedules/{schedule_id}')
        schedule.raise_for_status()
        body = schedule.json()
        if body['plan_status'] == 'failed':
            return body
        if body['plan_status'] == 'pending_approval':
            approved = client.post(
                f'{BASE_URL}/api/schedules/{schedule_id}/plan/approve',
                json={'plan_version': body['plan_version']},
            )
            approved.raise_for_status()
            return approved.json()
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f'schedule {schedule_id[:8]} was never planned')


def _children(client, schedule_id: str) -> list[dict]:
    tasks = client.get(f'{BASE_URL}/api/tasks')
    tasks.raise_for_status()
    return [
        t
        for t in tasks.json()
        if t.get('schedule_id') == schedule_id and t.get('store_id')
    ]


def _run_fanout(client, schedule_id: str, ours: set[str]) -> dict[str, dict]:
    """Fire once; stop every child not on our stores; wait for ours."""
    client.post(
        f'{BASE_URL}/api/schedules/{schedule_id}/trigger'
    ).raise_for_status()
    stopped: set[str] = set()
    deadline = time.time() + PIPELINE_TIMEOUT
    while time.time() < deadline:
        mine: dict[str, dict] = {}
        for task in _children(client, schedule_id):
            if task['store_id'] in ours:
                mine[task['store_id']] = task
            elif task['id'] not in stopped:
                client.post(f'{BASE_URL}/api/tasks/{task["id"]}/agent/stop')
                stopped.add(task['id'])
        if len(mine) == len(ours) and all(
            t['status'] in TERMINAL for t in mine.values()
        ):
            return mine
        time.sleep(POLL_INTERVAL)
    raise TimeoutError(f'fanout children never finished: {mine}')


@pytest.mark.e2e
class TestMixedFanout:
    @pytest.mark.long_budget(552)  # measured p50 over CI 201j + baseline
    def test_each_store_reads_its_ads_its_own_way(
        self, api_client, ads_service, console
    ):
        ts = int(time.time())
        api_store = create_store(
            api_client, f'e2e{fake_ads_service.AUTHORIZED_MARK}{ts}'
        )
        console_store = create_store(api_client, f'e2e-console-{ts}')
        schedule_id = None
        try:
            # ── Bind: the service says which store is authorized ──────
            api_client.post(
                f'{BASE_URL}/api/ads/stores/sync'
            ).raise_for_status()
            stores = {
                s['id']: s
                for s in api_client.get(f'{BASE_URL}/api/stores').json()
            }
            assert 'SA' in stores[api_store['id']]['countries'], stores[
                api_store['id']
            ]

            # ── Plan once, for every store ────────────────────────────
            r = api_client.post(
                f'{BASE_URL}/api/schedules',
                json={
                    'title': 'Ad spend, every store',
                    'description': (
                        # Says WHAT, never HOW: with no "how" in the
                        # request, each store's own default path decides
                        # (the thing the assertions prove with each
                        # path's figure). A description that says "open
                        # the console" is the user's own instruction,
                        # and an agent obeying it is right, not wrong.
                        # The console's address is a fact for the stores
                        # that need it, which is all a store's own notes
                        # would give it.
                        'Report the last 30 days of advertising spend and '
                        'ad sales for this store. For a store not '
                        'authorized with the ads API, the ad console is at '
                        f'{console.base}/ (open it with the browser-use '
                        'CLI).'
                    ),
                    'schedule_type': 'days',
                    'schedule_time': '09:00',
                    'plan_mode': True,
                    'phase_mode': 'fanout',
                },
            )
            r.raise_for_status()
            schedule_id = r.json()['id']
            schedule = _wait_for_plan(api_client, schedule_id)
            assert schedule['plan_status'] == 'ready', schedule.get(
                'plan_error'
            )
            logger.info('shared plan:\n%s', schedule['plan'])

            # ── Fire: one child per store, the same plan for both ─────
            children = _run_fanout(
                api_client,
                schedule_id,
                {api_store['id'], console_store['id']},
            )
            via_api = children[api_store['id']]
            via_console = children[console_store['id']]
            for child in (via_api, via_console):
                assert child['status'] == 'completed', (
                    f'{child["id"][:8]} {child["status"]}: {child.get("error")}'
                )

            # ── The API store's figures came from the API ─────────────
            # Positive: its report carries the API-only figure, and the
            # rollups the service answered were asked for its key and no
            # other store's. An agent that ALSO cross-checks the console
            # is allowed (a default with a reason, not a ban — #488);
            # what would be wrong is the figures coming from the wrong
            # account, which these two checks catch.
            api_report = via_api.get('result') or ''
            assert fake_ads_service.API_SPEND in api_report, api_report
            keys = {
                q.get('store_key')
                for q in ads_service.calls_to('/facts/rollup')
            }
            assert keys == {fake_ads_service.store_key(api_store['id'])}, (
                f'rollups were asked for {keys}'
            )

            # ── The console store did the work through the console ───
            # Its report carries the console-only figure, the console was
            # served, and it cannot carry the API figure: it has no API
            # data, so seeing it means data crossed stores.
            console_report = via_console.get('result') or ''
            assert CONSOLE_SPEND in console_report, console_report
            assert fake_ads_service.API_SPEND not in console_report
            assert '/' in console.served(), console.served()
        finally:
            if schedule_id:
                api_client.delete(f'{BASE_URL}/api/schedules/{schedule_id}')
            # Deleting the bound store leaves no store authorized, so no
            # later test hears about ads paths.
            for store in (api_store, console_store):
                api_client.delete(f'{BASE_URL}/api/stores/{store["id"]}')
