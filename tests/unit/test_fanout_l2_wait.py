"""The global catalog run's wait is measured from when it STARTS.

Observed on a production install: the wait was measured from
submission, so a global run queued behind store tasks holding every
agent slot was declared failed at 10 minutes while it still sat in the
queue — and that night no store catalog was rebuilt. A run that really
fails, or never gets a slot within the night, still ends the wait.
"""

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.task import Task
from app.scheduler import fanout
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit


class _Clock:
    """Each poll advances fake time by a fixed step and plays the next
    status of the script."""

    def __init__(self, maker, task_id, script, step):
        self.maker, self.task_id = maker, task_id
        self.script, self.step, self.now = list(script), step, 0.0

    def time(self):
        return self.now

    async def sleep(self, _s):
        self.now += self.step
        status = self.script.pop(0) if self.script else None
        if status is not None:
            async with self.maker() as db:
                t = await db.get(Task, self.task_id)
                t.status = status
                await db.commit()


@pytest.fixture
async def setup(monkeypatch):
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
    async with maker() as db:
        db.add(Task(id='l2', title='catalog', created_by='u', status='queued'))
        await db.commit()
    monkeypatch.setattr(fanout, 'async_session', maker)

    def install(script, step):
        clock = _Clock(maker, 'l2', script, step)
        monkeypatch.setattr(fanout.asyncio, 'sleep', clock.sleep)
        monkeypatch.setattr(fanout, '_now', clock.time)
        return clock

    yield install
    await engine.dispose()


async def test_hours_in_the_queue_are_not_a_failure(setup):
    # 3 hours queued (one poll per 10 minutes), then it runs and completes.
    queued = [None] * 18
    setup(queued + [TaskStatus.RUNNING, None, TaskStatus.COMPLETED], 600)
    assert await fanout._await_l2('l2') == (TaskStatus.COMPLETED, None)


async def test_a_real_failure_ends_the_wait(setup):
    setup([TaskStatus.RUNNING, TaskStatus.FAILED], 5)
    status, _ = await fanout._await_l2('l2')
    assert status == TaskStatus.FAILED


async def test_a_run_past_its_limit_ends_the_wait(setup):
    setup([TaskStatus.RUNNING], 3600)
    status, error = await fanout._await_l2('l2')
    assert status == TaskStatus.RUNNING
    assert 'run limit' in error


async def test_never_getting_a_slot_ends_the_wait_before_tomorrow(setup):
    setup([], 3600)
    status, error = await fanout._await_l2('l2')
    assert status == TaskStatus.QUEUED
    assert 'slot' in error


class TestAwaitL2Tidy:
    """The plain-tidy half of a retraction pair: its row appears as
    the pass's run ends, so the wait polls for it instead of treating
    'missing' as a failure (a crashed pass pipeline must not take the
    night's store runs with it)."""

    @pytest.fixture
    async def tidy_db(self, monkeypatch):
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
        monkeypatch.setattr(fanout, 'async_session', maker)
        yield maker
        await engine.dispose()

    async def test_a_row_that_appears_late_is_waited_for(
        self, tidy_db, monkeypatch
    ):
        state = {'sleeps': 0}

        async def fake_sleep(_s):
            state['sleeps'] += 1
            if state['sleeps'] == 2:
                async with tidy_db() as db:
                    db.add(
                        Task(
                            id='tidy',
                            title='t',
                            created_by='u',
                            status=TaskStatus.RUNNING,
                        )
                    )
                    await db.commit()
            elif state['sleeps'] == 3:
                async with tidy_db() as db:
                    t = await db.get(Task, 'tidy')
                    t.status = TaskStatus.COMPLETED
                    await db.commit()

        monkeypatch.setattr(fanout.asyncio, 'sleep', fake_sleep)
        assert await fanout._await_l2_tidy('tidy') == (
            TaskStatus.COMPLETED,
            None,
        )

    async def test_a_row_that_never_appears_is_not_a_failure(
        self, tidy_db, monkeypatch
    ):
        async def fake_sleep(_s):
            pass

        monkeypatch.setattr(fanout.asyncio, 'sleep', fake_sleep)
        # _L2_TIDY_APPEAR_S // _L2_POLL_S polls, then give up quietly.
        assert await fanout._await_l2_tidy('nope') == (
            TaskStatus.COMPLETED,
            None,
        )
