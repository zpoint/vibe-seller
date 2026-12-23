"""Find and close ONE store's Ziniao browser window.

``stopBrowser`` is a request, not a guarantee: a Ziniao client that hit
an internal error keeps the store's window (its Chrome kernel) open
while answering, and every later ``startBrowser`` for that store then
finds the old window, fails to bring it to the front and answers
``statusCode -10000`` with no message. So closing a store is only done
once this store's own kernel processes are gone, and when they are not,
they are closed here.

A store's window is recognised by its Ziniao ``browserId`` (the plain
numeric store id): its kernel runs with a profile directory named
``chrome_<browserId>`` (``chrome_<browserId>_u_<…>`` in some builds)
under Ziniao's own ``…/ziniaobrowser/userdata``. The id is the store's
own when it is configured by number; otherwise it comes from Ziniao's
``getBrowserList`` (the entry whose ``browserOauth`` is the store's),
which every start already asks for while checking the client is up
(:func:`note_browser_list`). The id — never a store name — is
remembered per store, so a start after a restart, or a client that
stopped answering ``getBrowserList``, still knows it. Nothing else is
ever matched: never the shared client, its gateway or env-kit (no such
profile directory, and the main client is excluded by name), never a
Google Chrome or Playwright profile (not under Ziniao's directory),
never another store (another id).

Every function here blocks — call each through ``asyncio.to_thread`` —
except :func:`confirm_closed`, which does that itself.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
import time

import psutil

from app.browser.ziniao_answers import answer_status
from app.browser.ziniao_processes import (
    ZiniaoProcess,
    clear_singleton_locks,
    in_ziniao_dir,
    is_main,
)
from app.browser.ziniao_utils import is_wsl
from app.config import DATA_DIR

logger = logging.getLogger(__name__)

#: Seconds a store's window gets to exit after ``stopBrowser`` before it
#: is closed here.
STOP_EXIT_WAIT_S = 10.0
#: Seconds between a graceful terminate and a hard kill.
TERM_GRACE_S = 3.0
_POLL_S = 0.25

#: Store (``browserOauth``) → its Ziniao ``browserId``.
MEMO_PATH = DATA_DIR / 'ziniao_store_windows.json'
_memo_lock = threading.Lock()

_WSL_POWERSHELL = (
    '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'
)
_WSL_TASKKILL = '/mnt/c/Windows/System32/taskkill.exe'
_WSL_CWD = '/mnt/c/'
_UDD_FLAG = '--user-data-dir'
_UDD_IN_CMDLINE = re.compile(r'--user-data-dir=(?:"([^"]+)"|(\S+))')

# Outcomes of :func:`close_store_window`.
ABSENT = 'absent'  # no process of this store's window was running
EXITED = 'exited'  # it was running and exited on its own (stopBrowser)
FORCE_CLOSED = 'force_closed'  # it outlived the wait and was closed here
SURVIVED = 'survived'  # it could not be closed


@dataclass
class WindowCloseReport:
    outcome: str
    pids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class _Proc:
    pid: int
    name: str
    exe: str | None
    user_data_dir: str | None


def _norm(path: str) -> str:
    return path.strip().strip('"').replace('\\', '/').rstrip('/').lower()


def _user_data_dir(args: list[str] | tuple[str, ...]) -> str | None:
    for i, arg in enumerate(args):
        if arg.startswith(_UDD_FLAG + '='):
            return arg.split('=', 1)[1].strip('"')
        if arg == _UDD_FLAG and i + 1 < len(args):
            return args[i + 1].strip('"')
    return None


def is_store_profile(user_data_dir: str | None, browser_id: str) -> bool:
    """Is this the profile directory of the store with ``browser_id``?"""
    if not user_data_dir or not browser_id.isdigit():
        return False
    name = _norm(user_data_dir).rsplit('/', 1)[-1]
    want = f'chrome_{browser_id}'
    return in_ziniao_dir(user_data_dir) and (
        name == want or name.startswith(want + '_u_')
    )


def _own_lineage() -> set[int]:
    pids = {os.getpid()}
    try:
        pids.update(p.pid for p in psutil.Process().parents())
    except (psutil.Error, OSError):
        pass
    return pids


def _powershell(script: str, timeout: float = 60) -> str:
    result = subprocess.run(
        [
            _WSL_POWERSHELL,
            '-NoProfile',
            '-NonInteractive',
            '-Command',
            '[Console]::OutputEncoding=[Text.Encoding]::UTF8;' + script,
        ],
        capture_output=True,
        timeout=timeout,
        cwd=_WSL_CWD,
    )
    if result.returncode != 0:
        err = result.stderr.decode('utf-8', errors='replace')[:300]
        raise RuntimeError(
            f'powershell.exe failed (rc={result.returncode}): {err}'
        )
    return result.stdout.decode('utf-8', errors='replace').strip()


def _list_wsl() -> list[_Proc]:
    """Windows processes that carry a profile directory, seen from WSL."""
    raw = _powershell(
        'Get-CimInstance Win32_Process | Where-Object { '
        "$_.CommandLine -match 'user-data-dir' } | "
        'Select-Object ProcessId,Name,ExecutablePath,CommandLine | '
        'ConvertTo-Json -Compress'
    )
    if not raw:
        return []
    rows = json.loads(raw)
    if isinstance(rows, dict):
        rows = [rows]
    found = []
    for r in rows:
        m = _UDD_IN_CMDLINE.search(r.get('CommandLine') or '')
        if r.get('ProcessId') and m:
            found.append(
                _Proc(
                    int(r['ProcessId']),
                    r.get('Name') or '',
                    r.get('ExecutablePath'),
                    m.group(1) or m.group(2),
                )
            )
    return found


def _list_native() -> list[_Proc]:
    """Processes that carry a profile directory (macOS, Windows, Linux)."""
    own = _own_lineage()
    found = []
    for proc in psutil.process_iter(['pid', 'name', 'exe', 'cmdline']):
        info = proc.info
        udd = _user_data_dir(info.get('cmdline') or ())
        if udd and info['pid'] not in own:
            found.append(
                _Proc(info['pid'], info.get('name') or '', info.get('exe'), udd)
            )
    return found


def _window(wsl: bool, browser_id: str) -> list[_Proc]:
    return [
        p
        for p in (_list_wsl() if wsl else _list_native())
        if not is_main(ZiniaoProcess(p.pid, p.name, p.exe))
        and is_store_profile(p.user_data_dir, browser_id)
    ]


def store_window_pids(browser_id: str) -> list[int]:
    """The processes of the window of the store with ``browser_id``."""
    return [p.pid for p in _window(is_wsl(), browser_id)]


def _signal(wsl: bool, pids: list[int], hard: bool) -> None:
    if wsl:
        args = [_WSL_TASKKILL, '/F']
        for pid in pids:
            args += ['/PID', str(pid)]
        subprocess.run(args, capture_output=True, timeout=30, cwd=_WSL_CWD)
        return
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            if hard:
                proc.kill()
            else:
                proc.terminate()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as e:
            logger.warning('Could not close pid %d: %s', pid, e)


def _wait_gone(wsl: bool, browser_id: str, seconds: float) -> list[_Proc]:
    deadline = time.monotonic() + seconds
    while True:
        alive = _window(wsl, browser_id)
        if not alive or time.monotonic() >= deadline:
            return alive
        time.sleep(_POLL_S)


def close_store_window(
    browser_id: str,
    *,
    exit_wait_s: float | None = None,
) -> WindowCloseReport:
    """Make sure this store's window is closed, closing it if need be.

    Waits up to ``exit_wait_s`` for the window to exit on its own (the
    ``stopBrowser`` just sent), then terminates exactly its processes,
    then kills what is left. Clears the Chrome ``Singleton*`` files a
    forced close leaves behind, so the next start binds its port.
    """
    wsl = is_wsl()
    procs = _window(wsl, browser_id)
    if not procs:
        return WindowCloseReport(ABSENT)
    pids = [p.pid for p in procs]
    if exit_wait_s is None:
        exit_wait_s = STOP_EXIT_WAIT_S
    alive = _wait_gone(wsl, browser_id, exit_wait_s)
    if not alive:
        return WindowCloseReport(EXITED, pids)
    for hard in (False, True):
        _signal(wsl, [p.pid for p in alive], hard=hard)
        left = _wait_gone(wsl, browser_id, TERM_GRACE_S)
        if not left:
            if not wsl:
                for d in {p.user_data_dir for p in alive}:
                    clear_singleton_locks(d)
            return WindowCloseReport(FORCE_CLOSED, pids)
        alive = left
    return WindowCloseReport(SURVIVED, [p.pid for p in alive])


def _read_memo() -> dict:
    try:
        data = json.loads(Path(MEMO_PATH).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def note_browser_list(result: dict | None) -> None:
    """Remember each store's ``browserId`` from a ``getBrowserList``.

    Only ``browserOauth`` → ``browserId`` is kept; store names and every
    other field of the answer are never logged or stored.
    """
    if not isinstance(result, dict):
        return
    entries = result.get('browserList') or result.get('data') or []
    if not isinstance(entries, list):
        return
    ids = {
        str(e['browserOauth']): str(e['browserId'])
        for e in entries
        if isinstance(e, dict)
        and e.get('browserOauth')
        and str(e.get('browserId', '')).isdigit()
    }
    if not ids:
        return
    with _memo_lock:
        memo = _read_memo()
        if all(memo.get(k) == v for k, v in ids.items()):
            return
        memo.update(ids)
        try:
            path = Path(MEMO_PATH)
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(memo), encoding='utf-8')
            os.replace(tmp, path)
        except OSError as e:
            logger.warning('Could not record Ziniao store ids: %s', e)


def browser_id_of(store_ref: str) -> str | None:
    """The store's ``browserId``: its own when configured by number, else
    the one last seen in ``getBrowserList``."""
    if store_ref.isdigit():
        return store_ref
    value = _read_memo().get(store_ref)
    return value if isinstance(value, str) and value.isdigit() else None


async def confirm_closed(
    browser_id: str | None, stop_answer: dict | None
) -> str | None:
    """After ``stopBrowser``: make sure the store's window is gone.

    Ziniao's answer alone proves nothing (a wedged client answers and
    leaves the window open), so the window's own processes are checked
    and, past a bounded wait, closed. Logs what really happened and
    returns the outcome, or None when the window cannot be checked (the
    store's ``browserId`` is not known).
    """
    answer = answer_status(stop_answer)
    if stop_answer and str(stop_answer.get('statusCode')) != '0':
        answer += f' ({stop_answer.get("err") or "no message"})'
    if not browser_id:
        logger.info(
            'Ziniao stopBrowser answered %s; window not checked '
            "(the store's browserId is not known)",
            answer,
        )
        return None
    report = await asyncio.to_thread(close_store_window, browser_id)
    if report.outcome in (ABSENT, EXITED):
        logger.info(
            'Ziniao env stopped: stopBrowser answered %s, window '
            'closed (confirmed)',
            answer,
        )
    elif report.outcome == FORCE_CLOSED:
        logger.warning(
            'Ziniao stopBrowser answered %s but the window stayed '
            'open; force-closed its %d process(es)',
            answer,
            len(report.pids),
        )
    else:
        logger.error(
            'Ziniao stopBrowser answered %s and the window could not '
            'be closed (%d process(es) left)',
            answer,
            len(report.pids),
        )
    return report.outcome
