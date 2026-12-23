"""Find and close ONE store's Ziniao browser window.

``stopBrowser`` is a request, not a guarantee: a Ziniao client that hit
an internal error keeps the store's window (its Chrome kernel) open
while answering, and every later ``startBrowser`` for that store then
finds the old window, fails to bring it to the front and answers
``statusCode -10000`` with no message. So closing a store is only done
once this store's own kernel processes are gone, and when they are not,
they are closed here.

A store's window is recognised by its own profile directory — the
``--user-data-dir`` its kernel runs with (``…/ziniaobrowser/userdata/
chrome_<browserId>`` on macOS; other builds name it
``chrome_<id>_u_<storeId>``), compared as a whole path, whatever its
shape. That directory is learned from the store's
own successful start (:func:`learn_user_data_dir`) and remembered per
store across restarts (:func:`remember_window` / :func:`recall_window`).
Nothing else is ever matched: never the shared Ziniao client (it has no
such profile directory, and the main client process is excluded by
name), never another store (another directory), never this server.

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
import time

import psutil

from app.browser.ziniao_answers import answer_status
from app.browser.ziniao_processes import (
    ZiniaoProcess,
    clear_singleton_locks,
    in_ziniao_dir,
    is_main,
    is_ziniao_process,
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

#: Store → its window's profile directory, learned at start.
MEMO_PATH = DATA_DIR / 'ziniao_store_windows.json'

_WSL_POWERSHELL = (
    '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe'
)
_WSL_TASKKILL = '/mnt/c/Windows/System32/taskkill.exe'
_WSL_CWD = '/mnt/c/'
_UDD_FLAG = '--user-data-dir'
_PORT_FLAG = '--remote-debugging-port'
_UDD_IN_CMDLINE = re.compile(r'--user-data-dir=(?:"([^"]+)"|(\S+))')
_PORT_IN_CMDLINE = re.compile(r'--remote-debugging-port=(\d+)')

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
    args: tuple[str, ...]


def _norm(path: str) -> str:
    return path.strip().strip('"').replace('\\', '/').rstrip('/').lower()


def _flag_value(args: tuple[str, ...], flag: str) -> str | None:
    for i, arg in enumerate(args):
        if arg.startswith(flag + '='):
            return arg.split('=', 1)[1].strip('"')
        if arg == flag and i + 1 < len(args):
            return args[i + 1].strip('"')
    return None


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


def _cmdline_args(cmdline: str) -> tuple[str, ...]:
    """The two flags this module reads, out of a Windows command line."""
    args: list[str] = []
    m = _UDD_IN_CMDLINE.search(cmdline)
    if m:
        args.append(f'{_UDD_FLAG}={m.group(1) or m.group(2)}')
    m = _PORT_IN_CMDLINE.search(cmdline)
    if m:
        args.append(f'{_PORT_FLAG}={m.group(1)}')
    return tuple(args)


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
    return [
        _Proc(
            pid=int(r['ProcessId']),
            name=r.get('Name') or '',
            exe=r.get('ExecutablePath'),
            args=_cmdline_args(r.get('CommandLine') or ''),
        )
        for r in rows
        if r.get('ProcessId')
    ]


def _list_native() -> list[_Proc]:
    """Processes that carry a profile directory (macOS, Windows, Linux)."""
    own = _own_lineage()
    found = []
    for proc in psutil.process_iter(['pid', 'name', 'exe', 'cmdline']):
        info = proc.info
        args = tuple(info.get('cmdline') or ())
        if info['pid'] in own or not any(a.startswith(_UDD_FLAG) for a in args):
            continue
        found.append(
            _Proc(info['pid'], info.get('name') or '', info.get('exe'), args)
        )
    return found


def _list(wsl: bool) -> list[_Proc]:
    return _list_wsl() if wsl else _list_native()


def _pids(wsl: bool, user_data_dir: str) -> list[int]:
    want = _norm(user_data_dir)
    return [
        p.pid
        for p in _list(wsl)
        if not _client(p)
        and _norm(_flag_value(p.args, _UDD_FLAG) or '') == want
    ]


def _client(p: _Proc) -> bool:
    """The shared Ziniao client itself — never one store's window."""
    return is_main(ZiniaoProcess(p.pid, p.name, p.exe))


def store_window_pids(user_data_dir: str) -> list[int]:
    """The processes running with exactly this profile directory."""
    return _pids(is_wsl(), user_data_dir)


def learn_user_data_dir(
    debugging_port: int, reported: str | None = None
) -> str | None:
    """The profile directory of the store kernel serving this port.

    The process that runs with ``--remote-debugging-port=<port>`` is the
    store's window. It counts only when it is a Ziniao kernel (its
    executable or its profile lives in a directory Ziniao owns) or runs
    with the very directory Ziniao reported for the start
    (``reported``), so a browser of the user's own (Google Chrome, a
    Playwright Chromium) on the same port is never taken for a store.
    """
    for p in _list(is_wsl()):
        if _flag_value(p.args, _PORT_FLAG) != str(debugging_port):
            continue
        udd = _flag_value(p.args, _UDD_FLAG)
        if not udd or _client(p):
            continue
        if (
            is_ziniao_process(p.name, p.exe)
            or in_ziniao_dir(udd)
            or (reported and _norm(reported) == _norm(udd))
        ):
            return udd
    return None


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


def _wait_gone(wsl: bool, user_data_dir: str, seconds: float) -> list[int]:
    deadline = time.monotonic() + seconds
    while True:
        alive = _pids(wsl, user_data_dir)
        if not alive or time.monotonic() >= deadline:
            return alive
        time.sleep(_POLL_S)


def close_store_window(
    user_data_dir: str,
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
    pids = _pids(wsl, user_data_dir)
    if not pids:
        return WindowCloseReport(ABSENT)
    if exit_wait_s is None:
        exit_wait_s = STOP_EXIT_WAIT_S
    alive = _wait_gone(wsl, user_data_dir, exit_wait_s)
    if not alive:
        return WindowCloseReport(EXITED, pids)
    for hard in (False, True):
        _signal(wsl, alive, hard=hard)
        alive = _wait_gone(wsl, user_data_dir, TERM_GRACE_S)
        if not alive:
            if not wsl:
                clear_singleton_locks(user_data_dir)
            return WindowCloseReport(FORCE_CLOSED, pids)
    return WindowCloseReport(SURVIVED, alive)


def _read_memo() -> dict:
    try:
        data = json.loads(Path(MEMO_PATH).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_window(store_key: str, user_data_dir: str) -> None:
    """Record this store's profile directory (best-effort)."""
    memo = _read_memo()
    if memo.get(store_key) == user_data_dir:
        return
    memo[store_key] = user_data_dir
    try:
        path = Path(MEMO_PATH)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(memo, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
    except OSError as e:
        logger.warning('Could not record a Ziniao store window: %s', e)


def recall_window(store_key: str) -> str | None:
    """The profile directory this store's window ran with last time."""
    value = _read_memo().get(store_key)
    return value if isinstance(value, str) and value else None


async def confirm_closed(
    window_dir: str | None, stop_answer: dict | None
) -> str | None:
    """After ``stopBrowser``: make sure the store's window is gone.

    Ziniao's answer alone proves nothing (a wedged client answers and
    leaves the window open), so the window's own processes are checked
    and, past a bounded wait, closed. Logs what really happened and
    returns the outcome, or None when the window cannot be checked (its
    profile directory is not known yet).
    """
    answer = answer_status(stop_answer)
    if stop_answer and str(stop_answer.get('statusCode')) != '0':
        answer += f' ({stop_answer.get("err") or "no message"})'
    if not window_dir:
        logger.info(
            'Ziniao stopBrowser answered %s; window not checked '
            '(its profile directory is not known yet)',
            answer,
        )
        return None
    report = await asyncio.to_thread(close_store_window, window_dir)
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
