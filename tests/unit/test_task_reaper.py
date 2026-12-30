"""Task-end reaping: everything an agent started dies with its task.

Incident 97db66d2's leftovers were DETACHED (``nohup``, ``ssh -f``):
they escaped the process-group stop and carried the task's
``VIBE_TASK_ID`` in their environment. These tests pin the invariant
on the env-scan platforms: a detached child of a task is reaped when
the task ends, and another task's child is NOT (each carries its own
id). The Windows job-object path is proved on native Windows.
"""

import asyncio
import logging
import os
import subprocess
import sys
import time

import pytest

from app.task_reaper import reap_task_processes

pytestmark = pytest.mark.unit

_linux_only = pytest.mark.skipif(
    not os.path.isdir('/proc'), reason='procfs env scan (Linux/WSL)'
)


def _alive(pid: int) -> bool:
    """Running (not dead, not a zombie the test parent has not
    reaped — a killed child's /proc entry lingers as Z until
    ``wait()``, and that must read as dead here)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f'/proc/{pid}/stat', encoding='utf-8') as fh:
            return fh.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except (OSError, IndexError):
        return True


def _spawn_detached(env: dict) -> tuple[int, subprocess.Popen]:
    """A child that escapes this process's group, exactly like the
    incident's ``nohup`` / ``ssh -f`` leftovers: ``setsid`` + exec
    (no start_new_session — that would make it a group leader and
    setsid would FORK, handing back a pid that is not the sleeper)."""
    proc = subprocess.Popen(
        ['setsid', 'sh', '-c', 'exec sleep 120'],
        env={**os.environ, **env},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return proc.pid, proc


def _reap(proc: subprocess.Popen) -> None:
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        proc.kill()


def _wait_env_marked(pid: int, task_id: str, timeout: float = 5.0) -> bool:
    """Wait until the child's exec has made its ``VIBE_TASK_ID`` visible
    in ``/proc/<pid>/environ``.

    Between ``fork`` and ``execve`` the entry still shows THIS process's
    environment (the mm is a COW copy of ours), so a scan in that window
    misses a child that is alive and about to carry the mark — under CPU
    load the window is wide (reproduced locally: 106 of 300 immediate
    scans missed it with 8 busy loops running). The precondition these
    tests pin is an env-marked child, not a merely forked one, so both
    the positive test and the negative control wait for the mark before
    they reap: without it the positive test races its own child, and the
    negative control passes vacuously on the same race.

    The mark appears at the FIRST exec (``setsid``), but the child execs
    twice more (``sh``, then ``sleep``), and inside each execve there is
    a moment when ``/proc/<pid>/environ`` reads empty (the new mm is
    installed before its env bounds are set). A reap landing there
    misses the child: measured in a Linux container, that empty read
    occurs in 197 of 200 spawns unloaded (each window <= 0.2 ms) and
    stretches to ~99 ms under CPU load, where the child is preempted
    mid-execve — the loaded-CI shape; the same race #387 fixed between
    fork and exec, one exec later. So wait for the settled leftover the
    tests mean — the final ``sleep`` image, carrying the mark."""
    mark = f'VIBE_TASK_ID={task_id}'.encode()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(f'/proc/{pid}/comm', 'rb') as fh:
                settled = fh.read().strip() == b'sleep'
            with open(f'/proc/{pid}/environ', 'rb') as fh:
                if settled and mark in fh.read().split(b'\0'):
                    return True
        except OSError:
            return False
        time.sleep(0.02)
    return False


def _wait_dead(pid: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _alive(pid)


@_linux_only
def test_a_detached_child_of_the_task_is_reaped():
    task = 'aa11bb22cc33dd44ee5'
    pid, proc = _spawn_detached({'VIBE_TASK_ID': task})
    try:
        assert _alive(pid), 'detached child did not start'
        assert _wait_env_marked(pid, task), 'child env mark never visible'
        killed = asyncio.run(reap_task_processes(task))
        assert killed >= 1
        assert _wait_dead(pid), 'detached child survived its task end'
    finally:
        _reap(proc)


@_linux_only
def test_another_tasks_child_is_not_reaped():
    """The negative control: reaping task A leaves task B's child —
    and an unmarked process — alone."""
    mine = 'bb22cc33dd44ee55ff6'
    other = 'cc33dd44ee55ff66aa7'
    other_pid, other_proc = _spawn_detached({'VIBE_TASK_ID': other})
    plain_pid, plain_proc = _spawn_detached({})
    try:
        assert _alive(other_pid) and _alive(plain_pid)
        assert _wait_env_marked(other_pid, other), (
            'other child env mark never visible'
        )
        asyncio.run(reap_task_processes(mine))
        time.sleep(0.3)
        assert _alive(other_pid), "another task's child was reaped"
        assert _alive(plain_pid), 'an unmarked process was reaped'
    finally:
        _reap(other_proc)
        _reap(plain_proc)


@_linux_only
def test_reaping_is_never_fatal():
    # A bogus task id must not raise — reaping is a backstop.
    assert asyncio.run(reap_task_processes('not-a-real-task-id')) == 0


@pytest.mark.skipif(os.name == 'nt', reason='signals (Unix)')
class TestBrowserSessionsEndWithTheirTask:
    """A task's browser sessions, daemon and files, go when it ends."""

    TASK = 'dd44ee55-0000-4000-8000-000000000000'
    OTHER = 'ee55ff66-0000-4000-8000-000000000000'

    @pytest.fixture
    def runtime(self, tmp_path, monkeypatch):
        monkeypatch.setattr('app.browser.bh_daemons.BH_RUNTIME_DIR', tmp_path)
        monkeypatch.setattr(
            'app.browser.bh_daemons.BH_LEGACY_RUNTIME_DIR', None
        )
        return tmp_path

    @staticmethod
    def _session(runtime, name, pid=None):
        files = [
            runtime / f'bu-{name}{suffix}'
            for suffix in ('.sock', '.owners.json', '.remote', '.spawnlock')
        ]
        for path in files:
            path.write_text('{}', encoding='utf-8')
        if pid is not None:
            files.append(runtime / f'bu-{name}.pid')
            files[-1].write_text(str(pid), encoding='utf-8')
        return files

    def test_the_daemon_dies_and_every_file_goes(self, runtime, caplog):
        daemon = subprocess.Popen([
            sys.executable,
            '-c',
            'import time; time.sleep(300)',
            'browser_harness.daemon',
        ])
        mine = self._session(runtime, f'acme-{self.TASK[:8]}', daemon.pid)
        mine += self._session(runtime, f'acme-{self.TASK[:8]}-w2')
        kept = self._session(runtime, f'acme-{self.OTHER[:8]}')
        kept += self._session(runtime, 'acme-aux')
        try:
            with caplog.at_level(logging.WARNING, logger='app.task_reaper'):
                killed = asyncio.run(reap_task_processes(self.TASK))
            assert daemon.wait(timeout=5) is not None
        finally:
            _reap(daemon)
        assert not caplog.records, caplog.text
        assert killed == 1
        assert [p.name for p in mine if p.exists()] == []
        assert [p.name for p in kept if not p.exists()] == []

    def test_files_go_when_the_daemon_is_already_gone(self, runtime):
        """Stopping the agent stops its daemon first, pid file included."""
        mine = self._session(runtime, f'acme-{self.TASK[:8]}')
        asyncio.run(reap_task_processes(self.TASK))
        assert [p.name for p in mine if p.exists()] == []
