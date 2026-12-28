"""The chat after long silence: task reports across a bot outage and
across days, watches and the task list after a week, and the chat's own
binding token."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.chat_channels import ledger, watch
from app.chat_channels.manager import chat_manager
from app.models.api_token import ApiToken
from app.models.chat_channel import ChatBinding, ChatWatch
from tests.workflow import test_wf_chat_channels as base

pytestmark = pytest.mark.workflow

_message, _drain, _sweep = base._message, base._drain, base._sweep
chat, events = base.chat, base.events


async def _watch(db, binding, task_id):
    await watch.watch_task(db, binding.id, 'u1', False, task_id)


async def test_a_task_ending_while_the_bot_is_down_is_reported_when_it_returns(
    chat, async_db_session, test_user
):
    """The task finished hours after the chat last spoke and while the
    bot was disconnected: nothing is lost, and it is reported as soon as
    the bot is connected again."""
    task = await base._task(async_db_session, test_user.id)
    binding = await async_db_session.scalar(select(ChatBinding))
    async with base.manager_module.async_session() as db:
        await _watch(db, binding, task.id)
    [row] = (await async_db_session.scalars(select(ChatWatch))).all()
    row.created_at = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    await async_db_session.commit()

    channel = chat_manager._channels['fake']
    channel.state = 'retrying'
    task.status = 'completed'
    task.result = 'ACME total 1234'
    task.completed_at = datetime.now(UTC).isoformat()
    await async_db_session.commit()
    chat.sent.clear()
    await _sweep()
    assert chat.texts() == []
    await async_db_session.refresh(row)
    assert row.last_status == '', 'not booked as told while the bot is away'

    channel.state = 'connected'
    await _sweep()
    assert chat.texts()[-1].startswith('【sales】')
    await async_db_session.refresh(row)
    assert row.last_status.startswith('completed:')
    assert row.reported_at
    notice = base.ScriptedSession.prompts[-1]
    assert 'The task "sales"' in notice and task.id in notice


async def test_watches_and_the_task_list_after_a_week(
    chat, async_db_session, test_user
):
    """A week later: an open task is still in the list; an ended task's
    watch is pruned only after it was reported and is a week old; an
    ended task never reported yet is still reported."""
    binding = await async_db_session.scalar(select(ChatBinding))
    long_ago = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    open_task = await base._task(async_db_session, test_user.id)
    open_task.created_at = long_ago
    done_task = await base._task(async_db_session, test_user.id)
    done_task.status = 'completed'
    done_task.completed_at = long_ago
    late_task = await base._task(async_db_session, test_user.id)
    late_task.status = 'completed'
    late_task.result = 'late result'
    late_task.completed_at = datetime.now(UTC).isoformat()
    await async_db_session.commit()
    async with base.manager_module.async_session() as db:
        await _watch(db, binding, open_task.id)
        await _watch(db, binding, done_task.id)
        await _watch(db, binding, late_task.id)
    rows = {
        r.task_id: r
        for r in (await async_db_session.scalars(select(ChatWatch))).all()
    }
    rows[open_task.id].created_at = long_ago
    rows[done_task.id].last_status = f'completed:{long_ago}'
    rows[done_task.id].reported_at = long_ago
    rows[late_task.id].created_at = long_ago
    await async_db_session.commit()

    chat.sent.clear()
    await _sweep()
    # The week-old reported one is gone; the late one was reported.
    left = (await async_db_session.scalars(select(ChatWatch))).all()
    assert sorted(r.task_id for r in left) == sorted([
        open_task.id,
        late_task.id,
    ])

    async with base.manager_module.async_session() as db:
        rendered = await ledger.render(db, binding.id, 'u1', is_group=False)
    assert open_task.id in rendered
    assert ' h ago' in rendered
    assert done_task.id not in rendered
    assert late_task.id in rendered


async def test_the_chat_binding_token_never_expires(chat, async_db_session):
    binding = await async_db_session.scalar(select(ChatBinding))
    token = await async_db_session.get(ApiToken, binding.token_id)
    assert token is not None
    assert not token.expires_at, 'the chat token has no expiry'
    assert not token.revoked_at
