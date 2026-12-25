"""The idle sweep must not stop a browser that a start just returned.

A sweep may overlap a start at any point. Whatever it saw before the
start, the browser the start hands to its caller stays open, for the
store, ``web`` and aux browsers alike.
"""

import pytest

from app.browser import idle_sweep
from app.browser.idle_sweep import sweep_idle_browsers
from tests.unit.test_browser.idle_sweep_env import KINDS, FakeBackend, Step

pytestmark = pytest.mark.unit

LONG_AGO_S = 9999


class TestSweepDuringAStart:
    @pytest.mark.parametrize('kind', ['store', 'web'])
    async def test_a_first_start_survives(self, sweep_env, kind):
        """The backend is registered but has no proxy yet. (Aux
        registers a backend only once it is started.)"""
        step = Step()
        backend = FakeBackend(step)
        sweep_env.next_backends = [backend]

        _, stopped = await sweep_env.sweep_during(
            kind, sweep_env.start(kind), step
        )

        assert stopped == 0
        assert not backend.stopped
        assert sweep_env.registered(kind, 'store-a') is backend

    @pytest.mark.parametrize('kind', KINDS)
    async def test_a_reused_idle_browser_survives(self, sweep_env, kind):
        """The start finds the browser running, unused for hours."""
        backend = await sweep_env.running(kind)
        sweep_env.clock.advance(LONG_AGO_S)
        step = Step()

        async def _alive():
            await step()
            return True

        sweep_env.probe(_alive)

        _, stopped = await sweep_env.sweep_during(
            kind, sweep_env.start(kind), step
        )

        assert stopped == 0
        # The next pass leaves the caller time to connect, too.
        assert await sweep_idle_browsers() == 0
        assert not backend.stopped

    @pytest.mark.parametrize('kind', KINDS)
    async def test_a_relaunch_of_a_dead_browser_survives(self, sweep_env, kind):
        await sweep_env.running(kind)
        sweep_env.clock.advance(LONG_AGO_S)
        step = Step()

        async def _dead():
            await step()
            return False

        sweep_env.probe(_dead)

        _, stopped = await sweep_env.sweep_during(
            kind, sweep_env.start(kind), step
        )

        assert stopped == 0
        assert not sweep_env.started[-1].stopped
        assert len(sweep_env.started) == 2


class TestDecisionUnderTheLock:
    @pytest.mark.parametrize('kind', KINDS)
    @pytest.mark.parametrize('change', ['task', 'activity'])
    async def test_what_changed_before_the_stop_counts(
        self, sweep_env, monkeypatch, kind, change
    ):
        """Idle at the first look, in use once the sweep has the lock."""
        backend = await sweep_env.running(kind)
        sweep_env.clock.advance(LONG_AGO_S)
        looks = 0

        async def _bindings():
            nonlocal looks
            looks += 1
            if looks == 1:
                return set(), False
            if change == 'task':
                return {'store-a'}, True
            backend._proxy.mark_activity()
            return set(), False

        monkeypatch.setattr(idle_sweep, '_live_task_bindings', _bindings)

        assert await sweep_idle_browsers() == 0
        assert not backend.stopped
