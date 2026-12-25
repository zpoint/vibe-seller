"""A browser restart under a live task keeps that task's downloads.

The idle sweeper stops a store's browser when no task holds it, and a
WAITING task deliberately does not. Its next ``browser-use`` call (the
user answered; a follow-up on a finished task; crash recovery) starts
the browser again, and the start archives the download dir. It used to
archive everything, moving a file the task had just downloaded — or an
upload it had built there and parked for the user's approval — into
``_prev/``. Measured live: two files a task downloaded were moved out at
the restart after its browser was swept.

These cases run the real ``BrowserManager`` start/stop path, the real
idle sweeper and the real archive against real tasks (created through
the API, run by FakeAgent). Only the browser itself is fake; its start
prepares the directory exactly as every real backend does.

The archive's own purpose stays pinned too: a NEW run must not see a
previous run's same-named file, and nothing is ever deleted.
"""

import asyncio
from datetime import datetime
import os
from pathlib import Path

import pytest

from app.browser import aux_browser, downloads
from app.browser.base import BrowserSessionInfo
from app.browser.downloads import ARCHIVE_NAME, KEEP_SINCE_KEY
from app.browser.idle_sweep import sweep_idle_browsers
from app.browser.manager import BrowserManager
from app.env_options import Options
from app.models.store import Store
from app.models.task import Task
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

REPORT = 'fbn_finance_monthlystoragechargereport.csv'
BULK = 'bulk_bid_update.xlsx'


class _IdleProxy:
    def has_active_clients(self):
        return False

    def idle_seconds(self):
        return 1e9

    def mark_activity(self):
        """Stays idle, so the sweep right after a start still applies."""


class _FakeBackend:
    """A browser whose start prepares the download dir like the real
    backends do (ziniao / chrome / inject / winchrome)."""

    def __init__(self, log):
        self._proxy = _IdleProxy()
        self.log = log

    async def start(self, cfg):
        self.log.append(cfg.get(KEEP_SINCE_KEY))
        sock = cfg.get('proxy_socket')
        if sock is not None:
            sock.close()
        await asyncio.to_thread(
            downloads.prepare_download_dir,
            cfg['store_slug'],
            cfg.get(KEEP_SINCE_KEY),
        )
        return BrowserSessionInfo(cdp_port=1)

    async def stop(self, info=None):
        return None


@pytest.fixture
def env(tmp_path, monkeypatch, override_async_session):
    """A fresh manager with fake browsers, downloads under tmp_path."""
    monkeypatch.setattr(downloads, 'DOWNLOADS_DIR', tmp_path)
    monkeypatch.setenv(Options.BROWSER_IDLE_S.env_var, '300')
    mgr = BrowserManager()
    starts = []
    monkeypatch.setattr(
        mgr,
        '_get_backend',
        lambda sid, kind: mgr._backends.setdefault(sid, _FakeBackend(starts)),
    )
    monkeypatch.setattr(
        'app.browser.manager.write_browser_use_wrapper', lambda *a, **k: None
    )
    monkeypatch.setattr('app.browser.idle_sweep.browser_manager', mgr)

    class Env:
        manager = mgr
        start_log = starts

        @staticmethod
        async def store(store_id):
            async with override_async_session() as db:
                return await db.get(Store, store_id)

        @staticmethod
        async def start(store_id):
            async with override_async_session() as db:
                store = await db.get(Store, store_id)
                await mgr._start_session_locked(store, db)
                return tmp_path / store.slug

        @staticmethod
        async def stop(store_id):
            async with override_async_session() as db:
                store = await db.get(Store, store_id)
                await mgr.stop_session(store, db)

        @staticmethod
        async def set_status(task_id, status):
            async with override_async_session() as db:
                t = await db.get(Task, task_id)
                t.status = status
                await db.commit()

        @staticmethod
        async def created(task_id) -> float:
            async with override_async_session() as db:
                t = await db.get(Task, task_id)
                return datetime.fromisoformat(t.created_at).timestamp()

    return Env


def _write(dl: Path, name: str, body: str, mtime: float) -> Path:
    p = dl / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding='utf-8')
    os.utime(p, (mtime, mtime))
    return p


def _live(dl: Path) -> set[str]:
    return {p.name for p in dl.iterdir() if p.name != ARCHIVE_NAME}


def _archived(dl: Path) -> set[str]:
    return {p.name for p in dl.glob(f'{ARCHIVE_NAME}/*/*')}


async def _store(client, name):
    r = await client.post('/api/stores', json={'name': name})
    assert r.status_code in (200, 201), r.text
    return r.json()['id']


async def _task(client, fake_agent, store_id, title, **scenario):
    fake_agent.default_scenario = FakeAgentScenario(**scenario)
    r = await client.post(
        '/api/tasks', json={'title': title, 'store_id': store_id}
    )
    return r.json()['id']


async def _wait_status(client, task_id, status):
    for _ in range(300):
        if (await client.get(f'/api/tasks/{task_id}')).json()[
            'status'
        ] == status:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f'task never reached {status}')


class TestLiveTaskKeepsItsFiles:
    async def test_waiting_task_swept_then_woken(
        self, admin_client, install_fake_agent, env
    ):
        """Download, park WAITING for the user, browser swept, user
        answers, browser restarts: the download is still there."""
        sid = await _store(admin_client, 'Keep Waiting Store')
        tid = await _task(admin_client, install_fake_agent, sid, 'download')
        await wait_for_task(admin_client, tid)
        dl = await env.start(sid)
        _write(dl, REPORT, 'NOV', await env.created(tid) + 5)
        await env.set_status(tid, 'waiting')

        # Resource reclaim is unchanged: a WAITING task holds nothing.
        assert await sweep_idle_browsers() == 1
        assert sid not in env.manager._active_sessions

        await env.start(sid)  # the woken task's next browser-use call
        assert _live(dl) == {REPORT}
        assert (dl / REPORT).read_text(encoding='utf-8') == 'NOV'
        assert not (dl / ARCHIVE_NAME).exists()

    async def test_upload_built_for_approval_survives(
        self, admin_client, install_fake_agent, env
    ):
        """An ads change: the bulk sheet is built in the download dir
        (the browser uploads from there), the task waits for approval,
        the browser is swept, approval arrives."""
        sid = await _store(admin_client, 'Keep Bulk Store')
        tid = await _task(admin_client, install_fake_agent, sid, 'ads change')
        await wait_for_task(admin_client, tid)
        dl = await env.start(sid)
        _write(dl, BULK, 'rows', await env.created(tid) + 30)
        await env.set_status(tid, 'waiting')
        assert await sweep_idle_browsers() == 1

        await env.start(sid)
        assert (dl / BULK).read_text(encoding='utf-8') == 'rows'

    async def test_followup_on_finished_task(
        self, admin_client, install_fake_agent, env
    ):
        """A finished task, its browser swept, then the user sends a
        follow-up: the resumed run still finds what it downloaded."""
        sid = await _store(admin_client, 'Keep Followup Store')
        tid = await _task(admin_client, install_fake_agent, sid, 'report')
        await wait_for_task(admin_client, tid)
        dl = await env.start(sid)
        _write(dl, REPORT, 'NOV', await env.created(tid) + 5)
        assert await sweep_idle_browsers() == 1  # COMPLETED holds nothing

        gate = asyncio.Event()
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='follow-up done', gate=gate
        )
        r = await admin_client.post(
            f'/api/tasks/{tid}/messages',
            json={'content': 'also total the fees'},
        )
        assert r.status_code == 200, r.text
        await _wait_status(admin_client, tid, 'running')

        await env.start(sid)  # the follow-up's first browser-use call
        assert _live(dl) == {REPORT}
        gate.set()
        await wait_for_task(admin_client, tid)

    async def test_crash_restart_mid_run(
        self, admin_client, install_fake_agent, env
    ):
        """The browser dies under a RUNNING task and is relaunched."""
        sid = await _store(admin_client, 'Keep Crash Store')
        gate = asyncio.Event()
        tid = await _task(
            admin_client, install_fake_agent, sid, 'long run', gate=gate
        )
        await _wait_status(admin_client, tid, 'running')
        dl = await env.start(sid)
        _write(dl, REPORT, 'NOV', await env.created(tid) + 5)

        await env.stop(sid)
        await env.start(sid)
        assert _live(dl) == {REPORT}
        gate.set()
        await wait_for_task(admin_client, tid)


class TestArchiveStillGuardsNewRuns:
    async def test_new_run_does_not_see_previous_runs_file(
        self, admin_client, install_fake_agent, env
    ):
        """The archive's purpose: last run's same-named report moves out
        when a new run starts the browser — archived, not deleted."""
        sid = await _store(admin_client, 'Archive New Run Store')
        old = await _task(admin_client, install_fake_agent, sid, 'october')
        await wait_for_task(admin_client, old)
        dl = await env.start(sid)
        report = _write(dl, REPORT, 'OCT', await env.created(old) + 1)
        assert await sweep_idle_browsers() == 1

        gate = asyncio.Event()
        new = await _task(
            admin_client, install_fake_agent, sid, 'november', gate=gate
        )
        await _wait_status(admin_client, new, 'running')
        # The old run downloaded it before the new run existed.
        before = await env.created(new) - 1
        os.utime(report, (before, before))
        await env.start(sid)

        assert _live(dl) == set()
        assert _archived(dl) == {REPORT}
        gate.set()
        await wait_for_task(admin_client, new)

    async def test_only_files_older_than_every_live_task_move(
        self, admin_client, install_fake_agent, env
    ):
        """A WAITING task and a stale file from before it: the stale
        file moves, the waiting task's file stays."""
        sid = await _store(admin_client, 'Archive Mixed Store')
        tid = await _task(admin_client, install_fake_agent, sid, 'waits')
        await wait_for_task(admin_client, tid)
        await env.set_status(tid, 'waiting')
        born = await env.created(tid)
        dl = downloads.DOWNLOADS_DIR / (await env.store(sid)).slug
        _write(dl, 'stale_report.csv', 'old', born - 86400 * 30)
        _write(dl, REPORT, 'mine', born + 5)
        nested = _write(dl / 'reports_11', 'part.csv', 'mine', born + 6)
        os.utime(nested.parent, (born - 86400, born - 86400))

        await env.start(sid)
        assert _live(dl) == {REPORT, 'reports_11'}
        assert _archived(dl) == {'stale_report.csv'}

    async def test_another_stores_live_task_protects_nothing_here(
        self, admin_client, install_fake_agent, env
    ):
        busy = await _store(admin_client, 'Archive Busy Store')
        idle = await _store(admin_client, 'Archive Idle Store')
        tid = await _task(admin_client, install_fake_agent, busy, 'busy')
        await wait_for_task(admin_client, tid)
        await env.set_status(tid, 'waiting')
        dl = downloads.DOWNLOADS_DIR / (await env.store(idle)).slug
        _write(dl, REPORT, 'idle store, old run', await env.created(tid) + 5)

        await env.start(idle)
        assert _archived(dl) == {REPORT}

    @pytest.mark.parametrize(
        ('status', 'kept'),
        [
            ('pending', True),
            ('queued', True),
            ('designing', True),
            ('planned', True),
            ('running', True),
            ('waiting', True),
            ('completed', False),
            ('failed', False),
        ],
    )
    async def test_which_statuses_count_as_live(
        self, admin_client, install_fake_agent, env, status, kept
    ):
        sid = await _store(admin_client, f'Archive Status {status}')
        tid = await _task(admin_client, install_fake_agent, sid, status)
        await wait_for_task(admin_client, tid)
        await env.set_status(tid, status)
        dl = downloads.DOWNLOADS_DIR / (await env.store(sid)).slug
        _write(dl, REPORT, 'x', await env.created(tid) + 5)

        await env.start(sid)
        assert (REPORT in _live(dl)) is kept
        assert (REPORT in _archived(dl)) is not kept


class TestOtherBrowsers:
    async def test_web_browser_keeps_a_waiting_storeless_tasks_file(
        self,
        admin_client,
        install_fake_agent,
        env,
        override_async_session,
        monkeypatch,
    ):
        """The store-less ``web`` browser serves tasks without a store;
        its live tasks are those."""
        monkeypatch.setattr(
            'app.browser.manager.write_web_browser_use_wrapper',
            lambda *a, **k: None,
        )
        install_fake_agent.default_scenario = FakeAgentScenario()
        r = await admin_client.post('/api/tasks', json={'title': 'research'})
        tid = r.json()['id']
        await wait_for_task(admin_client, tid)
        await env.set_status(tid, 'waiting')
        dl = downloads.DOWNLOADS_DIR / '_web'
        _write(dl, 'tracking.pdf', 'mine', await env.created(tid) + 5)
        _write(dl, 'last_month.pdf', 'old', await env.created(tid) - 86400)

        async with override_async_session() as db:
            await env.manager.start_web_session(db)
        assert _live(dl) == {'tracking.pdf'}
        assert _archived(dl) == {'last_month.pdf'}

    async def test_aux_browser_route_keeps_a_waiting_tasks_file(
        self, admin_client, install_fake_agent, env, monkeypatch
    ):
        """The store's aux browser (own dir ``<slug>-aux``), started by
        the wrapper through the route, keeps the store's live files."""
        log = []
        monkeypatch.setattr(
            aux_browser, 'ChromeBackend', lambda: _FakeBackend(log)
        )
        monkeypatch.setattr(aux_browser, '_backends', {})
        monkeypatch.setattr(aux_browser, '_ports', {})
        sid = await _store(admin_client, 'Keep Aux Store')
        tid = await _task(admin_client, install_fake_agent, sid, 'aux')
        await wait_for_task(admin_client, tid)
        await env.set_status(tid, 'waiting')
        dl = downloads.DOWNLOADS_DIR / f'{(await env.store(sid)).slug}-aux'
        _write(dl, 'label.pdf', 'mine', await env.created(tid) + 5)

        r = await admin_client.post(f'/api/stores/{sid}/browser/aux/start')
        assert r.status_code == 200, r.text
        assert log and log[-1] is not None
        assert _live(dl) == {'label.pdf'}
