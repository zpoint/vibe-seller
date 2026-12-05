"""Launches of one task never overlap.

A stopped launch is still unwinding (and deleting what it prepared)
when the user's next message launches the same task again; the two
shared the task's workspace and the second crashed mid-copy, after
which that task never ran again. ``run`` holds a per-task lock until
its launch has spawned or given up.
"""

import asyncio

import pytest

from app.ai.claude_backend_manager import ClaudeCodeBackend

pytestmark = pytest.mark.unit


async def test_a_second_launch_of_a_task_waits_for_the_first(monkeypatch):
    manager = ClaudeCodeBackend()
    events: list[str] = []

    async def launch(task_id, prompt, **kwargs):
        events.append(f'{prompt}:start')
        await asyncio.sleep(0.05)
        events.append(f'{prompt}:end')
        return True

    monkeypatch.setattr(manager, '_launch', launch)
    await asyncio.gather(manager.run('t1', 'a'), manager.run('t1', 'b'))
    assert events == ['a:start', 'a:end', 'b:start', 'b:end']


async def test_different_tasks_launch_side_by_side(monkeypatch):
    manager = ClaudeCodeBackend()
    events: list[str] = []

    async def launch(task_id, prompt, **kwargs):
        events.append(f'{task_id}:start')
        await asyncio.sleep(0.05)
        events.append(f'{task_id}:end')
        return True

    monkeypatch.setattr(manager, '_launch', launch)
    await asyncio.gather(manager.run('t1', 'a'), manager.run('t2', 'b'))
    assert events[:2] == ['t1:start', 't2:start']
