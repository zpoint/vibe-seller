"""A task parked before reason codes gets its code at boot
(app/wait_reason_migration.py), so its card reads in the user's
language; an agent's own reason is left as written."""

import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.database import init_db
from app.models.base import Base
from app.models.task import Task
from app.models.user import User
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit

PARKED = (
    'The agent asked a question and paused after waiting 10 min for an '
    'answer. Answering resumes the task.'
)


async def _db(monkeypatch):
    for k in ('ADMIN_EMAIL', 'ADMIN_PASSWORD', 'VIBE_AUTH_REQUIRED'):
        monkeypatch.delenv(k, raising=False)
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr('app.database.engine', engine)
    monkeypatch.setattr('app.database.async_session', maker)
    return maker


async def test_a_task_parked_before_the_upgrade_gets_its_code(monkeypatch):
    maker = await _db(monkeypatch)
    await init_db()
    conds = {
        'parked': {'reason': PARKED, 'waited_s': 600.0},
        'asked': {'reason': 'Agent asked a question; awaiting operator input'},
        'steps': {
            'reason': 'Agent exited with incomplete steps — waiting for '
            'user input'
        },
        'text': {
            'reason': 'Agent exited with text-only output (no tool use) — '
            'likely asked a question in prose; awaiting operator input'
        },
        'agent': {'reason': '等供应商确认交期'},
        'new': {'reason': PARKED, 'reason_code': 'question_parked'},
    }
    async with maker() as db:
        admin = (await db.execute(select(User))).scalars().first()
        for name, cond in conds.items():
            db.add(
                Task(
                    id=name,
                    created_by=admin.id,
                    title=name,
                    status=TaskStatus.WAITING,
                    wait_condition=json.dumps({
                        'check_strategy': 'manual',
                        **cond,
                    }),
                )
            )
        await db.commit()

    await init_db()  # the upgrade's boot

    async with maker() as db:
        got = {
            t.id: json.loads(t.wait_condition)
            for t in (await db.execute(select(Task))).scalars()
        }
    assert {k: v.get('reason_code') for k, v in got.items()} == {
        'parked': 'question_parked',
        'asked': 'question',
        'steps': 'incomplete_steps',
        'text': 'text_only',
        'agent': None,
        'new': 'question_parked',
    }
    # Nothing else in the condition moves.
    assert got['parked']['waited_s'] == 600.0
    assert got['agent']['reason'] == '等供应商确认交期'
