"""Idle-browser sweeper — terminate browsers no task is using.

A store's browser (Ziniao env or Chrome), its aux browser, and the
store-less ``web`` browser all start lazily but, before this module,
were NEVER stopped: ``stop_session``'s only caller was store deletion,
so every launched browser lived until reboot, accumulating one tab per
agent navigation (the thousand-tab window).

Sweep rule, per browser, both conditions required:

- **no ACTIVE task is bound to it** — active means
  PENDING/QUEUED/DESIGNING/PLANNED/RUNNING; WAITING deliberately does
  NOT hold a browser (a parked task can wait hours and the wrapper
  lazily restarts the browser via ``browser/start`` on wake), and
- **its CDP mux has been idle ≥ ``VIBE_BROWSER_IDLE_S``** (default
  5 min; 0 disables the sweeper) with no connected clients — the mux
  timestamp also captures target events from a HUMAN using the window,
  so a browser being browsed by hand is not yanked away.

Both are decided under the lock that starts take, together with the
stop, and handing a browser to a caller counts as activity. So a sweep
that overlaps a start can never stop the browser the start returned,
also when its caller is not a task.

Termination reuses the existing per-store-safe paths
(``browser_manager.stop_session`` — which now really stops a Ziniao
env via stopBrowser — and ``aux_browser.stop_aux``), so the shared
Ziniao client is never touched (docs/ziniao-concurrency.md).

Registered as a 1-minute cron job (scheduler/cron.py); the idle window
does the real pacing. Lives in its own module (not daemon_reaper)
because it needs ``browser_manager``, which itself imports the daemon
reaper — same sweep-with-guards shape, one import direction.
"""

from __future__ import annotations

from functools import partial
import logging

from sqlalchemy import select

from app.browser import aux_browser
from app.browser.base import BrowserSessionInfo
from app.browser.launch_guards import StopIf
from app.browser.manager import WEB_BROWSER_SLUG, browser_manager
from app.database import async_session
from app.env_options import Options
from app.models.store import Store
from app.models.task import Task
from app.task_states import TaskStatus

logger = logging.getLogger(__name__)

# Statuses that hold a browser open. Compare daemon_reaper's
# _ACTIVE_STATUSES: WAITING keeps a *daemon's task* alive there, but a
# WAITING task must not pin a browser for hours — browsers restart
# lazily on wake.
_HOLD_STATUSES = {
    TaskStatus.PENDING,
    TaskStatus.QUEUED,
    TaskStatus.DESIGNING,
    TaskStatus.PLANNED,
    TaskStatus.RUNNING,
}


async def _live_task_bindings() -> tuple[set[str], bool]:
    """(store_ids with a live task, any store-less live task?)."""
    async with async_session() as db:
        rows = await db.execute(
            select(Task.store_id).where(
                Task.status.in_([s.value for s in _HOLD_STATUSES])
            )
        )
        store_ids = set()
        nostore = False
        for (sid,) in rows.all():
            if sid:
                store_ids.add(sid)
            else:
                nostore = True
        return store_ids, nostore


def _proxy_busy(backend, idle_s: float) -> bool:
    """True when the backend's mux says the browser is in use.

    No proxy reads as not-busy. That is also what a start in progress
    looks like, so the answer only counts under the lock starts take.
    """
    proxy = getattr(backend, '_proxy', None)
    if proxy is None:
        return False
    return proxy.has_active_clients() or proxy.idle_seconds() < idle_s


async def _still_idle(backends: dict, key: str, idle_s: float) -> bool:
    """Is the browser registered as *key* idle, as of now?

    The whole sweep rule on fresh state. The stop paths ask it under
    the lock that starts take, so no start is in progress and a backend
    without a proxy really is a dead one. The backend is read after the
    last await: nothing can change between this answer and the stop.
    """
    hold_store_ids, nostore_active = await _live_task_bindings()
    if nostore_active if key == WEB_BROWSER_SLUG else key in hold_store_ids:
        return False
    backend = backends.get(key)
    return backend is not None and not _proxy_busy(backend, idle_s)


async def _stop_web(*, only_if: StopIf | None = None) -> bool:
    """Stop the store-less ``web`` browser (manager lock held); the
    wrapper lazily restarts it via ``browser/web/start`` on next use.
    ``only_if`` as in ``BrowserManager.stop_session``."""
    async with browser_manager._lock.hold('_stop_web'):
        if only_if is not None and not await only_if():
            return False
        info = browser_manager._active_sessions.pop(WEB_BROWSER_SLUG, None)
        backend = browser_manager._backends.pop(WEB_BROWSER_SLUG, None)
        if backend is not None:
            await backend.stop(info or BrowserSessionInfo())
        return True


async def _sweep_main(key: str, idle_s: float) -> bool:
    """Stop one manager-owned browser if it is idle."""
    if browser_manager._lock.holder is not None:
        # A start (or stop) is in progress. Do not queue behind it: the
        # next pass is a minute away.
        return False
    only_if = partial(_still_idle, browser_manager._backends, key, idle_s)
    # Asked here too, so a busy browser never costs the global lock.
    if not await only_if():
        return False
    if key == WEB_BROWSER_SLUG:
        if not await _stop_web(only_if=only_if):
            return False
        logger.info('Idle sweep: stopped web browser')
        return True
    async with async_session() as db:
        store = await db.get(Store, key)
        if store is None or not await browser_manager.stop_session(
            store, db, only_if=only_if
        ):
            return False
        logger.info('Idle sweep: stopped browser for store %s', store.name)
        return True


async def _sweep_aux(store_id: str, idle_s: float) -> bool:
    """Stop one aux browser if it is idle. Aux has its own lock."""
    if aux_browser._lock.locked():
        return False
    only_if = partial(_still_idle, aux_browser._backends, store_id, idle_s)
    if not await only_if():
        return False
    if not await aux_browser.stop_aux(store_id, only_if=only_if):
        return False
    logger.info('Idle sweep: stopped aux browser for store %s', store_id)
    return True


async def sweep_idle_browsers() -> int:
    """Stop every browser with no live task and an idle mux. Returns
    the number of browsers stopped."""
    idle_s = Options.BROWSER_IDLE_S.get_float()
    if idle_s <= 0:
        return 0

    # Store main browsers (Ziniao / Chrome / winchrome) and ``web``:
    # iterate the UNION of live sessions and registered backends. A
    # store whose active-session record was lost (an earlier stop that
    # failed midway) still has a backend — and its CDPMuxProxy still
    # LISTENS on the proxy port. That leaked listener kept holding the
    # port long after the browser was gone (observed live on a swept
    # store), and an occupied proxy port is exactly what the
    # cross-server allocator has to work around. The union makes the
    # sweep (and stop_session's total teardown) reap it.
    main_keys = set(browser_manager._active_sessions) | set(
        browser_manager._backends
    )
    targets = [(_sweep_main, key) for key in sorted(main_keys)]
    targets += [(_sweep_aux, key) for key in list(aux_browser._backends)]

    stopped = 0
    for sweep_one, key in targets:
        try:
            stopped += await sweep_one(key, idle_s)
        except Exception:
            logger.warning(
                'Idle sweep: %s failed for %s',
                sweep_one.__name__,
                key,
                exc_info=True,
            )
    return stopped
