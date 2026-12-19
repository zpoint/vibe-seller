"""Workflow-tier parked-work journeys: API → real AgentSession → DB.

The parked-work contract lives in the real AgentSession stream path, so
these tests drive the real session against the workflow test database
and assert through the public messages/task API — rather than through a
FakeAgent whose fake session never touches the tracker.

(a) the CLI's terminal task record (task_updated — the only notice the
    stuck install emitted) releases the entry and settles the held
    result as a COMPLETED task with no error;
(b) the parked bound releases an unverifiable entry and settles the
    held result the same way;
(c) a genuinely running background job still parks, heartbeats appear
    in the transcript, and the task completes once the work ends;
    a user follow-up during the park still reaches the session.
"""

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.claude_backend import AgentSession
import app.ai.claude_backend_turns as turns
from app.env_options import Options
from app.models.task import Task
from app.task_finalize import finalize_terminal_state
from app.task_states import TaskStatus
from tests.workflow.conftest import wait_for_task

pytestmark = pytest.mark.workflow


def _tool_result(text: str) -> dict:
    return {
        'type': 'user',
        'message': {
            'role': 'user',
            'content': [
                {
                    'type': 'tool_result',
                    'content': text,
                    'tool_use_id': 'call_bg',
                }
            ],
        },
    }


def _launch(text: str = 'Command running in background with ID: bg-1'):
    return _tool_result(text)


def _result(text: str) -> dict:
    return {
        'type': 'result',
        'subtype': 'success',
        'is_error': False,
        'result': text,
    }


def _task_updated(status: str, task_id: str = 'bg-1') -> dict:
    return {
        'type': 'system',
        'subtype': 'task_updated',
        'task_id': task_id,
        'patch': {'status': status},
    }


def _snapshot(tasks=()) -> dict:
    return {
        'type': 'system',
        'subtype': 'background_tasks_changed',
        'tasks': [{'task_id': t} for t in tasks],
        'waiting_task_ids': [],
    }


async def _running_task(admin_client, db_maker) -> str:
    r = await admin_client.post(
        '/api/tasks',
        json={
            'title': 'parked work',
            'description': 'background work',
            'defer_start': True,
        },
    )
    assert r.status_code == 200, r.text
    task_id = r.json()['id']
    async with db_maker() as db:
        task = await db.get(Task, task_id)
        task.status = TaskStatus.RUNNING
        await db.commit()
    return task_id


async def _messages(admin_client, task_id: str) -> list[dict]:
    r = await admin_client.get(f'/api/tasks/{task_id}/messages')
    assert r.status_code == 200
    return r.json()


def _events(msgs, name: str) -> list[dict]:
    out = []
    for m in msgs:
        if m.get('role') != 'agent_event':
            continue
        try:
            doc = json.loads(m.get('content') or '')
        except ValueError:
            continue
        if doc.get('event') == name:
            out.append(doc)
    return out


async def _finalize(monkeypatch, db_maker, session: AgentSession, task_id):
    # Mirror the process-exit result save before the terminal write.
    monkeypatch.setattr('app.ai.claude_backend_persist.async_session', db_maker)
    if session._result_text:
        await session._save_result(session._result_text)
    monkeypatch.setattr(
        'app.task_finalize.agent_manager',
        SimpleNamespace(get_session=lambda _tid: session),
    )
    await finalize_terminal_state(task_id, session)


@pytest.fixture(autouse=True)
def _park_env(monkeypatch):
    monkeypatch.setenv(Options.PARKED_WORK_MAX_S.env_var, '60')
    monkeypatch.setenv(Options.TURN_LINGER_S.env_var, '60')
    monkeypatch.setenv(Options.TURN_HARD_IDLE_S.env_var, '600')
    monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)


class TestTaskUpdatedRelease:
    async def test_parked_turn_settles_completed_after_task_updated(
        self, admin_client, override_async_session, monkeypatch
    ):
        task_id = await _running_task(admin_client, override_async_session)
        s = AgentSession(task_id=task_id, prompt='p', mode='execute')
        s._executing = True
        s.send_user_message = AsyncMock(return_value=True)
        s._track_async_agents(_launch())
        await s._handle_result_event(_result('the sync finished'))
        assert s._parked_with_open_work is True

        msgs = await _messages(admin_client, task_id)
        parked = _events(msgs, 'open_work_parked')
        assert parked
        assert not [m for m in msgs if m.get('role') == 'result']

        s._track_async_agents(_task_updated('completed'))
        assert s._async_agents == {}
        s._work_released_at -= 2
        s._last_activity_at = time.monotonic() - 61
        await s._maybe_close_idle_turn()

        msgs = await _messages(admin_client, task_id)
        results = [m for m in msgs if m.get('role') == 'result']
        assert [m['content'] for m in results] == ['the sync finished']
        assert s._last_result_is_error is False

        await _finalize(monkeypatch, override_async_session, s, task_id)
        got = await wait_for_task(admin_client, task_id)
        assert got['status'] == TaskStatus.COMPLETED
        assert got['error'] is None
        assert 'the sync finished' in (got.get('result') or '')


class TestParkedBound:
    async def test_bound_releases_unverified_work_and_completes(
        self, admin_client, override_async_session, monkeypatch
    ):
        monkeypatch.setenv(Options.PARKED_WORK_MAX_S.env_var, '10')
        task_id = await _running_task(admin_client, override_async_session)
        s = AgentSession(task_id=task_id, prompt='p', mode='execute')
        s._executing = True
        s.send_user_message = AsyncMock(return_value=True)
        s._track_async_agents(_launch())
        await s._handle_result_event(_result('job finished, nothing running'))
        assert s._parked_with_open_work is True

        s._parked_since = time.monotonic() - 11
        s._last_activity_at = time.monotonic()
        await s._maybe_close_idle_turn()

        msgs = await _messages(admin_client, task_id)
        released = _events(msgs, 'open_work_released')
        assert released and released[0]['reason'] == 'park_bound'
        results = [m for m in msgs if m.get('role') == 'result']
        assert [m['content'] for m in results] == [
            'job finished, nothing running'
        ]
        assert s._is_error_result is False

        await _finalize(monkeypatch, override_async_session, s, task_id)
        got = await wait_for_task(admin_client, task_id)
        assert got['status'] == TaskStatus.COMPLETED
        assert got['error'] is None
        assert 'job finished, nothing running' in (got.get('result') or '')


class TestRealBackgroundJobStillParks:
    async def test_running_job_parks_heartbeats_then_completes(
        self, admin_client, override_async_session, monkeypatch
    ):
        task_id = await _running_task(admin_client, override_async_session)
        s = AgentSession(task_id=task_id, prompt='p', mode='execute')
        s._executing = True
        s.send_user_message = AsyncMock(return_value=True)
        s._track_async_agents(_launch())
        s._track_async_agents(_snapshot(['bg-1']))
        await s._handle_result_event(_result('waiting on the job'))
        assert s._parked_with_open_work is True

        s._last_activity_at = time.monotonic() - 2
        await s._maybe_close_idle_turn()
        assert s._async_agents == {'bg-1': 'shell bg-1'}
        assert s.send_user_message.await_count == 1

        msgs = await _messages(admin_client, task_id)
        assert _events(msgs, 'open_work_parked')
        assert _events(msgs, 'parked_heartbeat')
        assert not [m for m in msgs if m.get('role') == 'result']
        r = await admin_client.get(f'/api/tasks/{task_id}')
        assert r.json()['status'] == TaskStatus.RUNNING

        s._track_async_agents(_task_updated('completed'))
        s._work_released_at -= 2
        s._last_activity_at = time.monotonic() - 61
        await s._maybe_close_idle_turn()
        msgs = await _messages(admin_client, task_id)
        results = [m for m in msgs if m.get('role') == 'result']
        assert [m['content'] for m in results] == ['waiting on the job']

        await _finalize(monkeypatch, override_async_session, s, task_id)
        got = await wait_for_task(admin_client, task_id)
        assert got['status'] == TaskStatus.COMPLETED
        assert got['error'] is None
        assert 'waiting on the job' in (got.get('result') or '')
