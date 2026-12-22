"""The boot store sync that fills the ads workspace availability.

The availability is process memory (app/ads_workspace_state.py), so a
restart would hide the entry until the daily run; one ads store sync at
boot fills it — but only where the ads job ticks at all.
"""

import pytest

from app import main
from app.sync import jobs as sync_jobs
from app.sync.scheduler import REASON_BOOT

pytestmark = pytest.mark.unit


class _Scheduler:
    def __init__(self, registered: bool):
        self.calls: list[tuple[str, str]] = []
        self._jobs = {sync_jobs.ADS_AUTH_JOB: object()} if registered else {}

    @property
    def jobs(self):
        return self._jobs

    async def trigger(self, name, reason):
        self.calls.append((name, reason))


async def test_boot_runs_one_ads_store_sync(monkeypatch):
    sched = _Scheduler(registered=True)
    monkeypatch.setattr(main, 'sync_scheduler', sched)
    monkeypatch.setattr(main, 'timers_armed', lambda job: True)
    await main._ads_auth_boot()
    assert sched.calls == [(sync_jobs.ADS_AUTH_JOB, REASON_BOOT)]


async def test_boot_skips_it_where_outside_syncs_are_off(monkeypatch):
    sched = _Scheduler(registered=True)
    monkeypatch.setattr(main, 'sync_scheduler', sched)
    monkeypatch.setattr(main, 'timers_armed', lambda job: False)
    await main._ads_auth_boot()
    assert sched.calls == []


async def test_a_failing_boot_sync_does_not_stop_boot(monkeypatch):
    class _Failing(_Scheduler):
        async def trigger(self, name, reason):
            raise RuntimeError('service down')

    monkeypatch.setattr(main, 'sync_scheduler', _Failing(registered=True))
    monkeypatch.setattr(main, 'timers_armed', lambda job: True)
    await main._ads_auth_boot()
