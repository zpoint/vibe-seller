"""Windows-specific process management integration tests.

Marked @pytest.mark.windows — only runs on Windows or with
``--windows`` flag.  These tests spawn real processes and
verify cross-platform kill/find logic.
"""

import asyncio
import ctypes
import subprocess
import sys
import uuid

import psutil
import pytest

from app import task_reaper
from app.platform import (
    find_processes_by_pattern,
    is_process_alive,
    kill_process,
)

pytestmark = [pytest.mark.integration, pytest.mark.windows]

# Unique marker so we only find our test processes
_TEST_MARKER = '__vibe_seller_test_windows_proc__'


def _spawn_sleeper() -> subprocess.Popen:
    """Spawn a long-running Python process with a unique marker."""
    return subprocess.Popen(
        [
            sys.executable,
            '-c',
            f'import time; __marker__ = "{_TEST_MARKER}"; time.sleep(300)',
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class TestWindowsKillProcess:
    async def test_kill_running_process(self):
        proc = _spawn_sleeper()
        try:
            assert is_process_alive(proc.pid)
            result = await kill_process(proc.pid, timeout=5.0)
            assert result is True
            # Give OS a moment to reap
            await asyncio.sleep(0.5)
            assert not is_process_alive(proc.pid)
        finally:
            proc.kill()
            proc.wait()

    async def test_kill_already_dead(self):
        proc = _spawn_sleeper()
        proc.kill()
        proc.wait()
        # Should not raise
        result = await kill_process(proc.pid)
        assert result is True


class TestWindowsFindProcesses:
    async def test_find_by_pattern(self):
        proc = _spawn_sleeper()
        try:
            # Give psutil a moment to see the process
            await asyncio.sleep(0.5)
            found = await find_processes_by_pattern(_TEST_MARKER)
            assert proc.pid in found
        finally:
            proc.kill()
            proc.wait()

    async def test_not_found(self):
        found = await find_processes_by_pattern('__nonexistent_pattern_12345__')
        assert len(found) == 0


def _spawn_suspended_proof_child() -> subprocess.Popen:
    """A harmless child which proves that its initial thread ran."""
    return subprocess.Popen(
        [sys.executable, '-c', "print('synthetic-child-ran')"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=task_reaper.win_spawn_creationflags(),
        encoding='utf-8',
    )


def _resume_and_terminate_child(proc: subprocess.Popen) -> None:
    """Clean up ONLY the child PID recorded by this test."""
    try:
        psutil.Process(proc.pid).resume()
    except psutil.NoSuchProcess:
        pass
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


def _close_test_jobs(task_id: str) -> None:
    kernel = ctypes.windll.kernel32
    for job in task_reaper._WIN_JOBS.pop(task_id, []):
        kernel.CloseHandle(job)


def _inject_job_failure(monkeypatch, stage: str) -> None:
    kernel = ctypes.windll.kernel32
    if stage == 'resume':

        def fail_resume(_self):
            raise OSError('synthetic resume failure')

        monkeypatch.setattr(psutil.Process, 'resume', fail_resume)
    else:
        monkeypatch.setattr(kernel, stage, lambda *_args: None)


@pytest.mark.parametrize(
    'stage',
    [
        'CreateJobObjectW',
        'SetInformationJobObject',
        'OpenProcess',
        'AssignProcessToJobObject',
        'resume',
    ],
)
def test_job_launch_failure_is_explicit_and_cleans_up_child(monkeypatch, stage):
    """A CREATE_SUSPENDED child must never be left frozen on failure."""
    proc = _spawn_suspended_proof_child()
    task_id = uuid.uuid4().hex
    try:
        with monkeypatch.context() as faults:
            _inject_job_failure(faults, stage)
            with pytest.raises(RuntimeError, match=stage):
                task_reaper.assign_windows_job(task_id, proc.pid)

        assert proc.wait(timeout=10) != 0
        assert proc.stdout.read() == ''
        assert task_id not in task_reaper._WIN_JOBS
    finally:
        _resume_and_terminate_child(proc)
        _close_test_jobs(task_id)


def test_job_launch_success_resumes_assigned_child():
    """The unmodified job path resumes the same synthetic child."""
    proc = _spawn_suspended_proof_child()
    task_id = uuid.uuid4().hex
    try:
        task_reaper.assign_windows_job(task_id, proc.pid)
        stdout, stderr = proc.communicate(timeout=10)
        assert proc.returncode == 0, stderr
        assert stdout.strip() == 'synthetic-child-ran'
        assert task_reaper._WIN_JOBS.get(task_id)
    finally:
        _resume_and_terminate_child(proc)
        _close_test_jobs(task_id)
