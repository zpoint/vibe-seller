"""A failed store-browser start ends the task, typed (C2 contract).

Driven through the REAL route the wrapper calls
(``POST /api/stores/{id}/browser/start``) with the header the wrapper
sends, against a live app + FakeAgent, so the whole task-layer
contract is exercised:

- every non-transient failure (incl. NEEDS_HUMAN_LOGIN, a
  LOGIN_REQUIRED with no stored credentials, and a failure with no
  taxonomy code — Ziniao's path — typed BROWSER_START_FAILED) → task
  FAILED with the typed error and the snake-cased category, agent
  stopped, no further turn;
- a LOGIN_REQUIRED whose stored credentials did not take → typed
  answer, the run continues;
- a TRANSIENT code or busy (503) → in-layer retry: the task keeps
  RUNNING; only the wrapper's give-up report
  (``X-Vibe-Start-Gave-Up``, its second start phase in a row without
  the browser) ends it — busy, transient and no answer alike;
- the wrapper's call budget (``X-Vibe-Start-Budget``) caps the route's
  waits;
- the ``X-Vibe-Task`` header only SELECTS this store's own LIVE
  (RUNNING/DESIGNING) task: another store's task, a completed one, or
  a same-store task still waiting for its turn (QUEUED / PLANNED /
  WAITING) is left untouched;
- the OPERATOR MCP path (``app/agent_mcp/tools_stores.py`` calls the
  route with no Request) still gets the typed body on a terminal
  failure — no AttributeError replacing it.
"""

import asyncio
from datetime import UTC, datetime

from fastapi import HTTPException
import pytest

from app.browser.inject.errors import (
    AccountMismatch,
    ApiNotEnabled,
    ClientNotRunning,
    LoginRequired,
    NeedsHumanLogin,
    PlanRequired,
    StoreNotFound,
    StoreUnavailable,
    UnsupportedKernel,
)
from app.browser.launch_guards import BrowserBusyError
from app.models.task import Task
from app.routers import stores as stores_route
from app.task_states import TaskStatus
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

TERMINAL_CASES = [
    UnsupportedKernel('kernel reports Firefox/100'),
    StoreUnavailable('no device bound'),
    StoreNotFound('missing'),
    PlanRequired('api needs a plan'),
    ApiNotEnabled('api off'),
    AccountMismatch('different account'),
    # No stored credentials: only the operator can log it in.
    LoginRequired(),
    NeedsHumanLogin('account asks for 2FA'),
]


async def _create_store(client, name: str) -> str:
    r = await client.post('/api/stores', json={'name': name})
    assert r.status_code == 200, r.text
    return r.json()['id']


class _FailingManager:
    """Stand-in for BrowserManager whose start raises *exc*.

    The route-level contract is what this tier pins: how an
    ``InjectError`` from the start path reaches the caller and the
    task. That the real manager passes the exception through
    unchanged is pinned in unit tests (launch_guards / engine), and
    the tier-1 e2e runs the real chain end to end.
    """

    def __init__(self, exc: Exception):
        self._exc = exc
        self.wait_s = 'not called'

    async def start_session(self, store, db, *, wait_s=None):
        self.wait_s = wait_s
        raise self._exc

    async def ensure_ziniao_ready(self, store, db, **kwargs):
        return None


@pytest.fixture
def failing_browser(monkeypatch):
    """Point the stores router at a manager that raises on demand."""

    def _install(exc: Exception) -> _FailingManager:
        manager = _FailingManager(exc)
        monkeypatch.setattr('app.routers.stores.browser_manager', manager)
        return manager

    return _install


async def _make_running_task(
    client, install_fake_agent, store_id: str
) -> tuple[str, asyncio.Event]:
    """Create a task held RUNNING by a gated FakeAgent scenario."""
    gate = asyncio.Event()
    install_fake_agent.default_scenario = FakeAgentScenario(
        result='done after gate', gate=gate
    )
    r = await client.post(
        '/api/tasks',
        json={'title': 'open the store backend', 'store_id': store_id},
    )
    assert r.status_code == 200, r.text
    task_id = r.json()['id']
    # Wait until the agent is actually running (the wrapper's start
    # call happens mid-run, never before).
    for _ in range(200):
        data = (await client.get(f'/api/tasks/{task_id}')).json()
        if data['status'] == 'running':
            return task_id, gate
        await asyncio.sleep(0.02)
    raise AssertionError('task never reached running')


class TestTerminalStartFailureEndsTask:
    @pytest.mark.parametrize('exc', TERMINAL_CASES, ids=lambda e: e.code)
    async def test_task_failed_with_code_and_category(
        self, admin_client, install_fake_agent, failing_browser, exc
    ):
        store_id = await _create_store(admin_client, 'Failing Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(exc)

        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        # Typed body: the stable code, message and hint.
        assert r.status_code == 500
        detail = r.json()['detail']
        assert detail['code'] == exc.code
        assert detail['hint']

        # The task ended FAILED with the typed error + category.
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error'].startswith(f'[{exc.code}]')
        assert data['error_category'] == exc.code.lower()

        # The agent was stopped: the gate never opened, and no new
        # session is registered for the task.
        assert not gate.is_set()
        assert install_fake_agent.get_session(task_id) is None

    async def test_no_agent_turn_after_the_stop(
        self, admin_client, install_fake_agent, failing_browser
    ):
        """The stopped agent writes no further transcript message."""
        store_id = await _create_store(admin_client, 'Failing Store 2')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        msgs_before = len(
            (await admin_client.get(f'/api/tasks/{task_id}/messages')).json()
        )
        failing_browser(UnsupportedKernel('kernel is Firefox'))
        await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        await wait_for_task(admin_client, task_id, 'failed')
        msgs_after = (
            await admin_client.get(f'/api/tasks/{task_id}/messages')
        ).json()
        # No new turn after the stop (the gated result never ran).
        assert all(m.get('role') != 'result' for m in msgs_after[msgs_before:])


class TestTransientStartFailure:
    async def test_task_keeps_running_and_body_is_typed(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Transient Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(ClientNotRunning('client is starting'))

        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'CLIENT_NOT_RUNNING'
        # NOT failed server-side: the wrapper retries; the run lives.
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert data['status'] == 'running'

        gate.set()
        await wait_for_task(admin_client, task_id, 'completed')

    async def test_give_up_report_ends_the_task(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Transient Final')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        manager = failing_browser(ClientNotRunning('client is starting'))
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={
                'X-Vibe-Task': task_id,
                'X-Vibe-Start-Gave-Up': 'CLIENT_NOT_RUNNING',
            },
        )
        assert r.json()['detail']['code'] == 'CLIENT_NOT_RUNNING'
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error_category'] == 'client_not_running'
        assert not gate.is_set()
        # The report starts nothing.
        assert manager.wait_s == 'not called'


class TestBusyStartFailure:
    async def test_busy_is_an_in_layer_retry(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Busy Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(BrowserBusyError('another launch holds the lock'))
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        assert r.status_code == 503
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert data['status'] == 'running'
        gate.set()
        await wait_for_task(admin_client, task_id, 'completed')

    async def test_busy_twice_in_a_row_ends_the_task(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Busy Final')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(BrowserBusyError('another launch holds the lock'))
        # The wrapper's first phase ran out of budget busy: it asked
        # the agent for one more run and reported nothing, so the task
        # is still running.
        for _ in range(3):
            r = await admin_client.post(
                f'/api/stores/{store_id}/browser/start',
                headers={'X-Vibe-Task': task_id, 'X-Vibe-Start-Budget': '90'},
            )
            assert r.status_code == 503
        assert (await admin_client.get(f'/api/tasks/{task_id}')).json()[
            'status'
        ] == 'running'
        # The second phase ended busy too: its report ends the task.
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={
                'X-Vibe-Task': task_id,
                'X-Vibe-Start-Gave-Up': 'BROWSER_BUSY',
            },
        )
        assert r.status_code == 503
        assert r.json()['detail']['code'] == 'BROWSER_BUSY'
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error_category'] == 'browser_busy'
        assert not gate.is_set()

    async def test_route_waits_no_longer_than_the_wrappers_call(
        self, admin_client, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Budget Store')
        manager = failing_browser(BrowserBusyError('busy'))
        await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Start-Budget': '40'},
        )
        assert manager.wait_s == pytest.approx(35.0)
        # No header (the UI, the operator MCP): the server's own wait.
        await admin_client.post(f'/api/stores/{store_id}/browser/start')
        assert manager.wait_s is None


class TestHeaderOnlySelectsThisStoresLiveTask:
    """D-C2-1: the header is agent-reachable; bound what it can do."""

    async def test_other_stores_task_untouched(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_a = await _create_store(admin_client, 'Store A')
        store_b = await _create_store(admin_client, 'Store B')
        task_a, gate_a = await _make_running_task(
            admin_client, install_fake_agent, store_a
        )
        failing_browser(UnsupportedKernel('kernel is Firefox'))

        # Start store B, naming store A's task in the header.
        r = await admin_client.post(
            f'/api/stores/{store_b}/browser/start',
            headers={'X-Vibe-Task': task_a},
        )
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'UNSUPPORTED_KERNEL'
        # Store A's task was NOT failed: it still runs, agent alive.
        data = (await admin_client.get(f'/api/tasks/{task_a}')).json()
        assert data['status'] == 'running'
        assert data['error'] is None
        gate_a.set()
        await wait_for_task(admin_client, task_a, 'completed')

    async def test_completed_task_untouched(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Done Store')
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='already done'
        )
        r = await admin_client.post(
            '/api/tasks',
            json={'title': 'finished earlier', 'store_id': store_id},
        )
        task_id = r.json()['id']
        done = await wait_for_task(admin_client, task_id, 'completed')
        assert done['status'] == 'completed'

        failing_browser(UnsupportedKernel('kernel is Firefox'))
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        # The typed error still answers …
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'UNSUPPORTED_KERNEL'
        # … but the completed task is untouched.
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert data['status'] == 'completed'
        assert data['error'] is None

    async def test_unknown_task_id_ignored(self, admin_client, failing_browser):
        store_id = await _create_store(admin_client, 'Ghost Store')
        failing_browser(UnsupportedKernel('kernel is Firefox'))
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': 'nonexistent-task-id'},
        )
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'UNSUPPORTED_KERNEL'


class TestOperatorMcpPathHasNoRequest:
    """R1: the operator MCP calls the route with NO Request object.

    A terminal failure there must still answer the typed body — the
    unguarded ``request.headers`` read turned it into an
    AttributeError traceback inside ``except InjectError`` (which the
    sibling ``except Exception`` does not catch).
    """

    async def test_terminal_failure_without_request_answers_typed(
        self,
        admin_client,
        install_fake_agent,
        failing_browser,
        override_async_session,
        admin_user,
    ):
        store_id = await _create_store(admin_client, 'No Request Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(UnsupportedKernel('kernel is Firefox'))

        # Exactly the call app/agent_mcp/tools_stores.py makes: the
        # store id positionally, db and _user by keyword, NO request.
        async with override_async_session() as db:
            with pytest.raises(HTTPException) as ei:
                await stores_route.start_browser(
                    store_id, db=db, _user=admin_user
                )
        assert ei.value.status_code == 500
        assert ei.value.detail['code'] == 'UNSUPPORTED_KERNEL'
        assert ei.value.detail['hint']
        # No header could be sent, so no task was touched: the run
        # lives on and completes when its gate opens.
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert data['status'] == 'running'
        gate.set()
        await wait_for_task(admin_client, task_id, 'completed')


class TestHeaderOnlySelectsLiveRuns:
    """R2: a forged header must not fail a task that is not a live
    agent run, even on the SAME store — the state machine would
    allow FAILED from QUEUED/PLANNED/WAITING, so the guard is an
    explicit RUNNING/DESIGNING check, not can_transition alone."""

    async def _make_task_in_status(self, client, store_id, title):
        r = await client.post(
            '/api/tasks',
            json={'title': title, 'store_id': store_id},
        )
        return r.json()['id']

    @pytest.mark.parametrize(
        'status',
        ['queued', 'planned', 'waiting'],
    )
    async def test_waiting_state_task_untouched(
        self,
        admin_client,
        install_fake_agent,
        failing_browser,
        override_async_session,
        status,
    ):
        store_id = await _create_store(admin_client, f'Guard {status}')
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='settled'
        )
        task_id = await self._make_task_in_status(
            admin_client, store_id, f'sitting at {status}'
        )
        # Let the auto-run pipeline finish first (no race with it),
        # then park the row in the state under test. The state machine
        # DOES allow FAILED from here — that is exactly why the guard
        # must not rely on it.
        await wait_for_task(admin_client, task_id, 'completed')
        async with override_async_session() as db:
            row = await db.get(Task, task_id)
            row.status = TaskStatus(status)
            row.error = None
            row.error_category = None
            row.updated_at = datetime.now(UTC).isoformat()
            await db.commit()

        failing_browser(UnsupportedKernel('kernel is Firefox'))
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        # The typed error still answers …
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'UNSUPPORTED_KERNEL'
        # … but the waiting task keeps waiting: not failed, no error.
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert data['status'] == status
        assert data['error'] is None
        assert data['error_category'] is None

    async def test_running_same_store_task_still_fails(
        self, admin_client, install_fake_agent, failing_browser
    ):
        # The guard must not be so tight that the REAL case breaks: a
        # RUNNING task on this store is still failed. (Residual, per
        # review: a RUNNING sibling on the same store can be selected
        # by a forged header — but only a REAL terminal start failure
        # of that same store provides one, and it would hit the
        # sibling anyway.)
        store_id = await _create_store(admin_client, 'Guard running')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(UnsupportedKernel('kernel is Firefox'))
        await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error'].startswith('[UNSUPPORTED_KERNEL]')


class TestUntypedFailureIsTypedAndEndsTheTask:
    """A failure outside the inject taxonomy (Ziniao's path, after its
    own per-store stop + retry gave up) is typed BROWSER_START_FAILED
    and ends the task — the agent never reads a bare 500."""

    async def test_plain_exception_is_typed_and_fails_the_task(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Ziniao-Like Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(RuntimeError('Ziniao client is wedged'))

        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        assert r.status_code == 500
        detail = r.json()['detail']
        assert detail['code'] == 'BROWSER_START_FAILED'
        assert 'Ziniao client is wedged' in detail['message']
        assert detail['hint']
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error'].startswith('[BROWSER_START_FAILED]')
        assert data['error_category'] == 'browser_start_failed'
        assert not gate.is_set()


class _StartingManager:
    """Stand-in whose start would SUCCEED (and counts calls)."""

    def __init__(self):
        self.starts = 0

    async def start_session(self, store, db, **_kwargs):
        self.starts += 1

        class _Session:
            proxy_port = 9222

        return _Session()

    async def ensure_ziniao_ready(self, store, db, **kwargs):
        return None


class TestStartCallGotNoAnswer:
    """The wrapper's start calls got no answer (HTTP 000) for two
    phases in a row and it reports that through the same route: the
    task ends typed BROWSER_START_FAILED, and nothing is started."""

    async def test_report_ends_the_task_typed(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        store_id = await _create_store(admin_client, 'No Answer Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        manager = _StartingManager()
        monkeypatch.setattr('app.routers.stores.browser_manager', manager)
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={
                'X-Vibe-Task': task_id,
                'X-Vibe-Start-Gave-Up': 'BROWSER_START_FAILED',
            },
        )
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'BROWSER_START_FAILED'
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error'].startswith('[BROWSER_START_FAILED]')
        assert 'HTTP 000' in data['error']
        assert data['error_category'] == 'browser_start_failed'
        assert not gate.is_set()
        assert install_fake_agent.get_session(task_id) is None
        assert manager.starts == 0


class TestNeedsHumanLogin:
    """The Ziniao 2FA case at the route, on an install with NO chat bot
    or other integration configured (the general case): typed failure,
    the task fails ONCE with the card data in the API response, and no
    agent turn or re-run follows."""

    async def test_fails_once_with_the_card_data(
        self,
        admin_client,
        install_fake_agent,
        failing_browser,
        override_async_session,
    ):
        store_id = await _create_store(admin_client, 'acme')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        msgs_before = len(
            (await admin_client.get(f'/api/tasks/{task_id}/messages')).json()
        )
        failing_browser(
            NeedsHumanLogin(
                'Ziniao account login asks for a verification step that '
                'automation cannot pass (statusCode -10003): '
                '当前登录的账号要求进行二步验证'
            )
        )
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'NEEDS_HUMAN_LOGIN'

        # The card's data: kind, reason and store, from the task API.
        data = await wait_for_task(admin_client, task_id, 'failed')
        assert data['error_category'] == 'needs_human_login'
        assert data['error'].startswith('[NEEDS_HUMAN_LOGIN]')
        assert '二步验证' in data['error']
        assert data['store_id'] == store_id
        # No agent turn, no re-run: the gate never opened, no session,
        # and the task is still FAILED, unretried, a moment later.
        assert not gate.is_set()
        assert install_fake_agent.get_session(task_id) is None
        await asyncio.sleep(0.3)
        again = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert again['status'] == 'failed'
        async with override_async_session() as db:
            assert (await db.get(Task, task_id)).retry_count == 0
        msgs = (await admin_client.get(f'/api/tasks/{task_id}/messages')).json()
        assert all(m.get('role') != 'result' for m in msgs[msgs_before:])


class TestLoginRequiredWithStoredCredentials:
    """Stored credentials were tried and did not take: the answer is
    typed, but a retry can still succeed, so the run continues."""

    async def test_typed_answer_and_the_run_continues(
        self, admin_client, install_fake_agent, failing_browser
    ):
        store_id = await _create_store(admin_client, 'Login Retry Store')
        task_id, gate = await _make_running_task(
            admin_client, install_fake_agent, store_id
        )
        failing_browser(
            LoginRequired('stayed logged out', credentials_stored=True)
        )
        r = await admin_client.post(
            f'/api/stores/{store_id}/browser/start',
            headers={'X-Vibe-Task': task_id},
        )
        assert r.status_code == 500
        assert r.json()['detail']['code'] == 'LOGIN_REQUIRED'
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        assert data['status'] == 'running'
        assert data['error'] is None
        gate.set()
        await wait_for_task(admin_client, task_id, 'completed')
