"""A task's in-task MCP registration carries the facts its tools are gated on.

The launching server reads the task, its schedule and its store from the
database and writes ``--task-context`` into the task's ``.mcp.json``; the
stdio process then offers only the tools that can work there
(``app/mcp_tool_gates.py``). Each case seeds one launch shape and reads
back what the agent would be shown.
"""

import json

import pytest
from sqlalchemy import update

from app import mcp_server
from app.ai.claude_backend import AgentSession
from app.mcp_tool_gates import TaskContext
from app.models.schedule import Schedule
from app.models.schedule_constants import PhaseMode
from app.models.store import Store
from app.models.task import Task

pytestmark = pytest.mark.workflow


async def _registered_context(task_id: str, tmp_path, monkeypatch):
    """The --task-context the launch writes for *task_id* (None if absent)."""
    monkeypatch.setattr('app.ai.claude_backend_mcp.read_mcp_config', lambda: {})
    monkeypatch.setattr(
        'app.ai.claude_backend_mcp.atomic_write_json',
        lambda path, data: path.write_text(json.dumps(data), encoding='utf-8'),
    )
    session = AgentSession.__new__(AgentSession)
    session.task_id = task_id
    await session._register_vibe_seller_mcp(tmp_path)
    cfg = json.loads((tmp_path / '.mcp.json').read_text(encoding='utf-8'))
    args = cfg['mcpServers']['vibe-seller']['args']
    if '--task-context' not in args:
        return None
    return TaskContext.from_arg(args[args.index('--task-context') + 1])


async def _store(admin_client, db_maker, name: str, *, ads: bool) -> str:
    r = await admin_client.post('/api/stores', json={'name': name})
    assert r.status_code == 200, r.text
    sid = r.json()['id']
    async with db_maker() as db:
        await db.execute(
            update(Store).where(Store.id == sid).values(ads_authorized=ads)
        )
        await db.commit()
    return sid


async def _schedule(db_maker, owner: str, *, store_id, phase_mode) -> str:
    async with db_maker() as db:
        sched = Schedule(
            title='Nightly sweep',
            schedule_type='days',
            schedule_time='03:00',
            interval_value=1,
            timezone='UTC',
            store_id=store_id,
            phase_mode=phase_mode,
            created_by=owner,
        )
        db.add(sched)
        await db.commit()
        return sched.id


async def _task(db_maker, owner: str, **fields) -> str:
    async with db_maker() as db:
        task = Task(title='work', created_by=owner, **fields)
        db.add(task)
        await db.commit()
        return task.id


def _visible(ctx: TaskContext, monkeypatch) -> set[str]:
    monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
    monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', ctx)
    monkeypatch.setattr('app.vision.is_fake', lambda: True)
    return {t['name'] for t in mcp_server._visible_tools()}


async def test_an_ad_hoc_task_on_an_unbound_store(
    admin_client, admin_user, override_async_session, tmp_path, monkeypatch
):
    sid = await _store(admin_client, override_async_session, 'acme', ads=False)
    tid = await _task(override_async_session, admin_user.id, store_id=sid)
    ctx = await _registered_context(tid, tmp_path, monkeypatch)
    assert ctx == TaskContext(store=True)
    names = _visible(ctx, monkeypatch)
    assert 'vibe_seller_declare_ad_task' in names
    assert 'vibe_seller_ads_call' not in names
    assert 'vibe_seller_get_schedule_state' not in names


async def test_a_scheduled_run_on_an_authorized_store(
    admin_client, admin_user, override_async_session, tmp_path, monkeypatch
):
    sid = await _store(
        admin_client, override_async_session, 'acme-api', ads=True
    )
    sched = await _schedule(
        override_async_session,
        admin_user.id,
        store_id=sid,
        phase_mode=PhaseMode.SINGLE,
    )
    tid = await _task(
        override_async_session, admin_user.id, store_id=sid, schedule_id=sched
    )
    ctx = await _registered_context(tid, tmp_path, monkeypatch)
    assert ctx == TaskContext(scheduled=True, store=True, ads_api=True)
    names = _visible(ctx, monkeypatch)
    assert {
        'vibe_seller_ads_call',
        'vibe_seller_get_new_emails',
        'vibe_seller_set_schedule_state',
    } <= names
    assert 'vibe_seller_register_finalize' not in names


async def test_the_planner_of_an_all_stores_fanout_schedule(
    admin_user, override_async_session, tmp_path, monkeypatch
):
    sched = await _schedule(
        override_async_session,
        admin_user.id,
        store_id=None,
        phase_mode=PhaseMode.FANOUT,
    )
    tid = await _task(override_async_session, admin_user.id, schedule_id=sched)
    ctx = await _registered_context(tid, tmp_path, monkeypatch)
    assert ctx == TaskContext(scheduled=True, fanout=True)
    names = _visible(ctx, monkeypatch)
    assert 'vibe_seller_register_finalize' in names
    assert 'vibe_seller_declare_ad_task' not in names
    assert 'vibe_seller_get_new_emails' not in names


async def test_a_task_that_cannot_be_read_hides_nothing(
    override_async_session, tmp_path, monkeypatch
):
    ctx = await _registered_context('no-such-task', tmp_path, monkeypatch)
    assert ctx is None
