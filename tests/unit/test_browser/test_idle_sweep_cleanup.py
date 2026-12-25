"""The idle sweep really cleans up: nothing stays open for ever.

The counterpart of test_idle_sweep_start_race.py. Protecting a browser
that was just started must not leave an unused one behind, or any part
of it.
"""

import asyncio
from unittest import mock

import pytest

from app.browser import aux_browser
from app.browser.idle_sweep import sweep_idle_browsers
from app.browser.manager import WEB_BROWSER_SLUG
from app.env_options import Options
from tests.unit.test_browser.idle_sweep_env import (
    HANG_S,
    KINDS,
    WINDOW_S,
    FakeBackend,
    Step,
    port_is_free,
)

pytestmark = pytest.mark.unit


class TestEverythingGoesWithTheBrowser:
    async def test_store(self, sweep_env):
        backend = await sweep_env.running('store')
        wrapper = sweep_env.bin_dir / 'store-a'
        assert not port_is_free(backend.port)
        assert wrapper.exists()
        sweep_env.clock.advance(WINDOW_S)

        assert await sweep_idle_browsers() == 1

        manager = sweep_env.manager
        assert backend.stopped
        assert port_is_free(backend.port)
        assert not manager._backends
        assert not manager._active_sessions
        assert not manager.ports.ports
        assert not manager.ports.sockets
        assert not wrapper.exists()
        row = sweep_env.rows['store-a']
        assert row.status == 'idle'
        assert row.proxy_port is None

    async def test_web(self, sweep_env):
        backend = await sweep_env.running('web')
        assert not port_is_free(backend.port)
        sweep_env.clock.advance(WINDOW_S)

        assert await sweep_idle_browsers() == 1

        manager = sweep_env.manager
        assert backend.stopped
        assert port_is_free(backend.port)
        assert WEB_BROWSER_SLUG not in manager._backends
        assert WEB_BROWSER_SLUG not in manager._active_sessions
        assert not manager.ports.sockets

    async def test_aux(self, sweep_env):
        backend = await sweep_env.running('aux')
        assert not port_is_free(backend.port)
        sweep_env.clock.advance(WINDOW_S)

        assert await sweep_idle_browsers() == 1

        assert backend.stopped
        assert port_is_free(backend.port)
        assert not aux_browser._backends
        assert not aux_browser._ports


@pytest.mark.parametrize('kind', KINDS)
class TestNothingHoldsABrowserForEver:
    async def test_the_last_task_ends(self, sweep_env, kind):
        await sweep_env.running(kind)
        sweep_env.held = ({'store-a'}, True)
        sweep_env.clock.advance(WINDOW_S * 10)
        assert await sweep_idle_browsers() == 0
        sweep_env.held = (set(), False)
        assert await sweep_idle_browsers() == 1

    async def test_the_last_client_leaves(self, sweep_env, kind):
        backend = await sweep_env.running(kind)
        backend._proxy._clients['c'] = mock.Mock()
        sweep_env.clock.advance(WINDOW_S * 10)
        assert await sweep_idle_browsers() == 0
        del backend._proxy._clients['c']
        assert await sweep_idle_browsers() == 1

    async def test_a_start_nobody_follows_up_on(self, sweep_env, kind):
        await sweep_env.start(kind)
        sweep_env.clock.advance(WINDOW_S - 1)
        assert await sweep_idle_browsers() == 0
        sweep_env.clock.advance(1)
        assert await sweep_idle_browsers() == 1

    async def test_a_human_in_the_window_renews_it(self, sweep_env, kind):
        backend = await sweep_env.running(kind)
        sweep_env.clock.advance(WINDOW_S)
        await backend._proxy._route_target_event({
            'method': 'Target.targetInfoChanged',
            'params': {'targetInfo': {'targetId': 't', 'type': 'page'}},
        })
        assert await sweep_idle_browsers() == 0
        sweep_env.clock.advance(WINDOW_S)
        assert await sweep_idle_browsers() == 1

    async def test_a_dead_backend_without_a_proxy(self, sweep_env, kind):
        backend = await sweep_env.running(kind)
        await backend._proxy.stop()
        backend._proxy = None
        assert await sweep_idle_browsers() == 1
        assert backend.stopped
        assert not sweep_env.is_open(kind)


class TestOneBrowserDoesNotBlockTheOthers:
    async def test_a_leaked_proxy_without_a_session_record(self, sweep_env):
        backend = await sweep_env.running('store')
        sweep_env.manager._active_sessions.clear()
        sweep_env.clock.advance(WINDOW_S)
        assert await sweep_idle_browsers() == 1
        assert port_is_free(backend.port)

    async def test_failing_stops(self, sweep_env):
        """The first browsers of the pass fail to stop."""
        web = await sweep_env.running('web')
        web.stop = mock.AsyncMock(side_effect=RuntimeError('no'))
        first = await sweep_env.running('store', 'store-a')
        first.stop = mock.AsyncMock(side_effect=RuntimeError('no'))
        aux = await sweep_env.running('aux', 'store-a')
        aux.stop = mock.AsyncMock(side_effect=RuntimeError('no'))
        store_b = await sweep_env.running('store', 'store-b')
        aux_b = await sweep_env.running('aux', 'store-b')
        sweep_env.clock.advance(WINDOW_S)

        await sweep_idle_browsers()

        web.stop.assert_awaited_once()
        first.stop.assert_awaited_once()
        aux.stop.assert_awaited_once()
        assert store_b.stopped
        assert aux_b.stopped

    async def test_a_hanging_start_only_delays_the_sweep(
        self, sweep_env, monkeypatch
    ):
        idle = await sweep_env.running('store', 'store-b')
        sweep_env.clock.advance(WINDOW_S)
        monkeypatch.setenv(Options.BROWSER_LOCK_WAIT_S.env_var, '0.05')
        step = Step()

        class _TimesOut(FakeBackend):
            async def start(self, cfg):
                await step()
                raise TimeoutError

        sweep_env.next_backends = [_TimesOut()]
        start = asyncio.create_task(sweep_env.start('store', 'store-a'))
        await asyncio.wait_for(step.reached.wait(), HANG_S)
        assert await sweep_idle_browsers() == 0

        step.go.set()
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(start, HANG_S)
        assert await sweep_idle_browsers() == 1
        assert idle.stopped


class TestExplicitStop:
    async def test_it_ignores_every_hold(self, sweep_env):
        backend = await sweep_env.running('store')
        backend._proxy._clients['c'] = mock.Mock()
        sweep_env.held = ({'store-a'}, True)
        await sweep_env.manager.stop_session(sweep_env.store(), sweep_env)
        assert backend.stopped
        assert port_is_free(backend.port)
