"""Browsers started through the API, real tasks, and the idle sweep.

The routes, the manager and its DB rows, the sweep and the task query
are real; only the browser process is fake (idle_sweep_env.Browsers).
"""

import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.browser.idle_sweep import sweep_idle_browsers
from app.models.browser_session import BrowserSession
from app.models.store import Store
from tests.unit.test_browser.idle_sweep_env import (
    KINDS,
    WINDOW_S,
    Browsers,
    FakeBackend,
    Step,
    port_is_free,
)
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow


@pytest_asyncio.fixture
async def browsers(admin_client, monkeypatch, tmp_path):
    env = Browsers(monkeypatch, tmp_path / 'bin')
    monkeypatch.setattr('app.routers.stores.browser_manager', env.manager)
    monkeypatch.setattr('app.routers.browser.browser_manager', env.manager)
    yield env
    await env.close()


async def _store(client, name):
    r = await client.post('/api/stores', json={'name': name})
    return r.json()['id']


def _url(kind, store_id):
    return {
        'store': f'/api/stores/{store_id}/browser/start',
        'aux': f'/api/stores/{store_id}/browser/aux/start',
        'web': '/api/browser/web/start',
    }[kind]


class TestStartOverlapsTheSweep:
    @pytest.mark.parametrize('kind', KINDS)
    async def test_an_api_client_without_a_task_keeps_its_browser(
        self, admin_client, browsers, kind
    ):
        """An API client asks for a browser that ran before and is idle
        by now; the sweep runs in the middle of its request."""
        sid = await _store(admin_client, 'Overlap Store')
        url = _url(kind, sid)
        assert (await admin_client.post(url)).status_code == 200
        backend = browsers.registered(kind, sid)
        browsers.clock.advance(1)
        backend._proxy.mark_activity()
        browsers.clock.advance(WINDOW_S * 10)
        step = Step()

        async def _alive():
            await step()
            return True

        browsers.probe(_alive)
        response, stopped = await browsers.sweep_during(
            kind, admin_client.post(url), step
        )

        assert response.status_code == 200
        assert stopped == 0
        port = response.json()['proxy_port']
        assert browsers.registered(kind, sid)._proxy.listen_port == port
        assert not port_is_free(port)


class TestCleanup:
    async def test_after_the_last_task(
        self, admin_client, install_fake_agent, browsers, override_async_session
    ):
        """All three browsers are held by running tasks and go once
        those have ended and the window has passed."""
        sid = await _store(admin_client, 'Task Store')
        gate = asyncio.Event()
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='done', gate=gate
        )
        tasks = [
            (await admin_client.post('/api/tasks', json=body)).json()['id']
            for body in (
                {'title': 'store work', 'store_id': sid},
                {'title': 'web work'},
            )
        ]
        for kind in KINDS:
            r = await admin_client.post(_url(kind, sid))
            assert r.status_code == 200, r.text
        ports = [b.port for b in browsers.started]
        assert len(ports) == 3
        browsers.clock.advance(WINDOW_S * 10)
        assert await sweep_idle_browsers() == 0

        gate.set()
        for task_id in tasks:
            await wait_for_task(admin_client, task_id)

        assert await sweep_idle_browsers() == 3
        assert all(b.stopped for b in browsers.started)
        assert all(port_is_free(p) for p in ports)
        async with override_async_session() as db:
            row = (
                await db.execute(
                    select(BrowserSession).where(BrowserSession.store_id == sid)
                )
            ).scalar_one()
            assert row.status == 'idle'
            assert row.proxy_port is None

    async def test_deleting_a_store_stops_a_browser_in_use(
        self, admin_client, browsers, override_async_session
    ):
        sid = await _store(admin_client, 'Deleted Store')
        await admin_client.post(_url('store', sid))
        (backend,) = browsers.started
        assert isinstance(backend, FakeBackend)

        r = await admin_client.delete(f'/api/stores/{sid}')

        assert r.status_code in (200, 204), r.text
        assert backend.stopped
        assert port_is_free(backend.port)
        assert not browsers.manager._backends
        async with override_async_session() as db:
            assert await db.get(Store, sid) is None
