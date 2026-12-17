"""The e2e case budget: one hard 10-minute deadline per case.

The user's rule: an e2e case past 10 minutes FAILS, loudly, with every
agent log the case produced kept for the stall analysis. This is not a
way to go green — no retry, no skip, no softened assertion — it exists
so a stalled case fails fast and leaves evidence.

The deadline is honoured INSIDE the test's own waits/polls (the shared
poll helpers cap their timeouts through :func:`cap_timeout`), never by
signalling the xdist worker: workers are execnet processes, and killing
one hangs the controller (``xdist-workers-not-pytest-cmdline``). A case
that blocks OUTSIDE the poll helpers is caught by the overrun backstop
the conftest fixture raises once the case ends.

The fixture protocol (:func:`begin` / :func:`end`) is driven by the
autouse ``_case_budget`` fixture in ``tests/e2e/conftest.py``; poll
helpers and task-creation helpers call :func:`register_task` /
:func:`cap_timeout` as the case runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import re
import shutil
import threading
import time

import httpx

#: The hard per-case cap: 600 s — the user's 10-minute e2e budget.
E2E_CASE_BUDGET_S = 600.0

_logger = logging.getLogger('e2e')

_lock = threading.Lock()
_current: Case | None = None


class E2EBudgetExceeded(AssertionError):
    """A case passed the 10-minute e2e budget.

    Subclasses ``AssertionError`` so every poll helper's raise site —
    some raise ``TimeoutError``, some assert — fails the case the same
    loud way, with one recognisable type a report can grep for.
    """


@dataclass
class Case:
    """One running e2e case: its clock and the tasks it created."""

    nodeid: str
    budget_s: float
    started: float = field(default_factory=time.monotonic)
    #: ``(task_id, base_url)`` — the server the task lives on, recorded
    #: at creation/poll time because an owned server may already be
    #: stopped by the time a failing case dumps its evidence.
    tasks: list[tuple[str, str]] = field(default_factory=list)

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def remaining(self) -> float:
        return self.budget_s - self.elapsed()

    def task_ids(self) -> list[str]:
        """Registered task ids, de-duplicated, in first-seen order."""
        seen: dict[str, None] = {}
        for task_id, _base in self.tasks:
            seen.setdefault(task_id, None)
        return list(seen)


def budget_for(item) -> float:
    """The per-case cap for pytest *item*: its ``case_budget`` marker's
    seconds when it declares one (``@pytest.mark.case_budget(1200)``),
    else the default 600 s. Only a case that says so gets another cap."""
    getter = getattr(item, 'get_closest_marker', None)
    if getter is None:
        return E2E_CASE_BUDGET_S
    marker = getter('case_budget')
    if marker is None or not marker.args:
        return E2E_CASE_BUDGET_S
    return float(marker.args[0])


def begin(nodeid: str, budget_s: float = E2E_CASE_BUDGET_S) -> Case:
    """Start the clock on one case (the autouse fixture)."""
    global _current
    case = Case(nodeid=nodeid, budget_s=budget_s)
    with _lock:
        _current = case
    return case


def end() -> Case | None:
    """Close the running case and return it (None when none ran)."""
    global _current
    with _lock:
        case = _current
        _current = None
    return case


def current() -> Case | None:
    with _lock:
        return _current


def register_task(task_id: str, base_url: str | None = None) -> None:
    """Attribute *task_id* to the running case (no case: a no-op).

    Called by the task-creation and poll helpers, in the case's own
    thread. The SSE auto-answer listener never registers: it answers
    questions for EVERY task on the shared server, including other
    workers' — attributing those would be pollution, not evidence.
    """
    with _lock:
        case = _current
        if case is None:
            return
        if base_url is None:
            from tests.e2e import e2e_helpers  # noqa: PLC0415 — no cycle

            base_url = e2e_helpers.BASE_URL
        case.tasks.append((task_id, base_url))


def cap_timeout(timeout: float) -> float:
    """The seconds a poll in the running case may actually wait.

    The caller's own timeout when it is the tighter bound, else the
    case's remaining budget (never negative). No case running: the
    caller's timeout unchanged — the helpers are also used outside the
    e2e tier's fixture protocol.
    """
    with _lock:
        case = _current
    if case is None:
        return timeout
    return max(0.0, min(timeout, case.remaining()))


def wait_deadline(timeout: float) -> float:
    """A wall-clock deadline for a poll loop: the caller's timeout,
    capped by the running case's remaining budget."""
    return time.time() + cap_timeout(timeout)


def exceeded() -> bool:
    """Is a case running AND past its budget?"""
    with _lock:
        case = _current
    return case is not None and case.remaining() <= 0


def budget_failure(
    detail: str = '', case: Case | None = None
) -> E2EBudgetExceeded:
    """The loud per-case failure: the budget phrase, the case id, and
    the task ids it created.

    Pass *case* when the case was already closed (the fixture's
    teardown checks the overrun after ``end()`` cleared ``_current``);
    without one the running case is used. No case either way: the
    generic message with nothing to attribute."""
    if case is None:
        with _lock:
            case = _current
    if case is None:  # outside a case: nothing to attribute
        return E2EBudgetExceeded(
            'exceeded the 10-minute e2e budget (no case running)'
        )
    ids = ', '.join(t[:8] for t in case.task_ids()) or 'none created'
    msg = (
        f'{case.nodeid} exceeded the 10-minute e2e budget '
        f'({case.budget_s:.0f}s); case tasks: [{ids}]'
    )
    if detail:
        msg += f'; {detail}'
    return E2EBudgetExceeded(msg)


# ── Failure dumps: logs/agent-dumps/<case-id>/ ──────────────────────
#
# Where the evidence for a failed case lands. The repo's ``logs/`` is
# where ``start.sh`` puts the server logs the CI artifacts already
# upload, so the dumps travel with them; ``E2E_AGENT_DUMP_DIR`` moves
# the root for tests (the ``E2E_EVIDENCE_DIR`` pattern).


def dump_root() -> Path:
    import os  # noqa: PLC0415 — stdlib, kept local like e2e_helpers

    env = os.environ.get('E2E_AGENT_DUMP_DIR')
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / 'logs' / 'agent-dumps'


def _slug(nodeid: str) -> str:
    """A case id that is one safe directory name."""
    return re.sub(r'[^A-Za-z0-9._-]+', '_', nodeid)


def _login(base_url: str) -> httpx.Client | None:
    """An authenticated client for *base_url*, or None when the server
    is already down (an owned server a failing case stopped itself)."""
    from tests.e2e import e2e_helpers  # noqa: PLC0415 — no cycle

    client = httpx.Client(timeout=30)
    try:
        e2e_helpers.login_client(client, base_url)
    except httpx.HTTPError:
        client.close()
        return None
    return client


def _write_json(path: Path, data) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8'
    )


def _dump_api_rows(
    client: httpx.Client, base_url: str, task_id: str, task_dir: Path
) -> dict:
    """Task row + messages over the API; every miss is recorded, never
    raised — a dump is evidence, and half a dump still is."""
    out: dict = {}
    row_path = task_dir / 'task.json'
    try:
        resp = client.get(f'{base_url}/api/tasks/{task_id}')
        resp.raise_for_status()
        _write_json(row_path, resp.json())
    except httpx.HTTPError as exc:
        row_path.write_text(f'API export failed: {exc}\n', encoding='utf-8')
        out['task_row'] = str(exc)
    msgs_path = task_dir / 'messages.json'
    try:
        resp = client.get(f'{base_url}/api/tasks/{task_id}/messages')
        resp.raise_for_status()
        _write_json(msgs_path, resp.json())
    except httpx.HTTPError as exc:
        msgs_path.write_text(f'API export failed: {exc}\n', encoding='utf-8')
        out['messages'] = str(exc)
    return out


def _dump_server_log_lines(base_url: str, task_id: str, task_dir: Path) -> None:
    """This task's lines from the server log — the AGENT_DEBUG events
    (the agent's turns, tool calls, results) and its lifecycle lines."""
    from tests.e2e import e2e_helpers  # noqa: PLC0415 — no cycle

    try:
        candidates = e2e_helpers.server_log_candidates(base_url)
    except Exception:  # noqa: BLE001 — a dump never raises
        return
    prefix = task_id[:8]
    for log_path in candidates:
        if not log_path.is_file():
            continue
        try:
            text = log_path.read_text(errors='replace', encoding='utf-8')
        except OSError:
            continue
        lines = [ln for ln in text.splitlines() if prefix in ln]
        if lines:
            (task_dir / f'agent_debug_{log_path.stem}.log').write_text(
                '\n'.join(lines) + '\n', encoding='utf-8'
            )


def _dump_transcripts(task_id: str, task_dir: Path) -> list[str]:
    """Copy the task's Claude session transcripts (thinking blocks
    included — they are in the jsonl as Claude Code wrote it).

    Located the way the product cleans them up
    (``app.workspace.task_transcripts``): every Claude config dir an
    agent may have run under, matched by the task-id suffix of the
    project dir name — a UUID, so no other task's dir can match.
    """
    from app.workspace.task_transcripts import (  # noqa: PLC0415 — app
        claude_config_dirs,
    )

    copied: list[str] = []
    out = task_dir / 'transcripts'
    for config in claude_config_dirs():
        projects = config / 'projects'
        if not projects.is_dir():
            continue
        for entry in projects.iterdir():
            if not entry.name.endswith(f'-{task_id}') or not entry.is_dir():
                continue
            for jsonl in sorted(entry.glob('*.jsonl')):
                out.mkdir(parents=True, exist_ok=True)
                target = out / jsonl.name
                shutil.copy2(jsonl, target)
                copied.append(str(target))
    return copied


def export_and_stop(case: Case, outcome: str) -> Path | None:
    """Export every task the case created, then stop the live ones.

    Order is the JOB's: export FIRST (a running agent's transcript is
    still growing — the dump is taken while it is), stop after, through
    the normal stop path (``POST /api/tasks/<id>/agent/stop``), never a
    signal. Best-effort end to end: a dump that cannot reach a server
    (an owned server the failing case already stopped) still ships the
    disk evidence — its log lines and transcripts are on this machine.
    """
    root = dump_root()
    case_dir = root / _slug(case.nodeid)
    try:
        case_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        _logger.exception('cannot create dump dir %s', case_dir)
        return None

    failures: dict[str, dict] = {}
    stops: dict[str, str] = {}
    for task_id, base_url in case.tasks:
        task_dir = case_dir / task_id
        task_dir.mkdir(exist_ok=True)
        client = _login(base_url)
        if client is None:
            (task_dir / 'api-unreachable.txt').write_text(
                f'{base_url} unreachable — disk evidence only\n',
                encoding='utf-8',
            )
        else:
            try:
                failures[task_id] = _dump_api_rows(
                    client, base_url, task_id, task_dir
                )
            finally:
                client.close()
        try:
            _dump_server_log_lines(base_url, task_id, task_dir)
        except Exception:  # noqa: BLE001 — a dump never raises
            _logger.exception('server-log dump failed for %s', task_id[:8])
        try:
            _dump_transcripts(task_id, task_dir)
        except Exception:  # noqa: BLE001 — a dump never raises
            _logger.exception('transcript dump failed for %s', task_id[:8])

    # Stop LAST, through the product's own door, after every export.
    for task_id, base_url in case.tasks:
        client = _login(base_url)
        if client is None:
            stops[task_id[:8]] = 'server unreachable'
            continue
        try:
            resp = client.post(f'{base_url}/api/tasks/{task_id}/agent/stop')
            stops[task_id[:8]] = f'HTTP {resp.status_code}'
        except httpx.HTTPError as exc:
            stops[task_id[:8]] = str(exc)
        finally:
            client.close()

    _write_json(
        case_dir / 'case.json',
        {
            'case': case.nodeid,
            'outcome': outcome,
            'budget_s': case.budget_s,
            'elapsed_s': round(case.elapsed(), 1),
            'exported_at': datetime.now(UTC).isoformat(),
            'tasks': [
                {'id': tid, 'base_url': base}
                for tid, base in dict(case.tasks).items()
            ],
            'api_export_failures': failures,
            'stops': stops,
        },
    )
    _logger.info('dumped case evidence for %s to %s', case.nodeid, case_dir)
    return case_dir
