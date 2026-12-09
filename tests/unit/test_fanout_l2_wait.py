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


class TestSubmitL2TidyAfterStores:
    """The global tidy half of a retraction pair starts only once the
    night's store runs are over: its tidy reads every store's notes,
    and a store that still owes its pass would have its stale notes
    promoted into knowledge/ after the global pass already cleared the
    debt."""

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
        submitted: list[str] = []

        async def fake_submit(task_id, store_id):
            submitted.append(task_id)

        monkeypatch.setattr(
            fanout,
            'task_queue_scheduler',
            type('Q', (), {'submit': staticmethod(fake_submit)})(),
        )
        yield maker, submitted
        await engine.dispose()

    async def test_submits_once_the_batch_is_quiet(self, tidy_db, monkeypatch):
        maker, submitted = tidy_db
        async with maker() as db:
            db.add(
                Task(
                    id='s1',
                    title='t',
                    created_by='u',
                    store_id='st',
                    batch_id='b',
                    status=TaskStatus.COMPLETED,
                )
            )
            db.add(
                Task(
                    id='s2',
                    title='t',
                    created_by='u',
                    store_id='st',
                    batch_id='b',
                    status=TaskStatus.RUNNING,
                )
            )
            await db.commit()
        state = {'polls': 0}

        async def fake_sleep(_s):
            state['polls'] += 1
            if state['polls'] == 1:
                async with maker() as db:
                    t = await db.get(Task, 's2')
                    t.status = TaskStatus.COMPLETED
                    await db.commit()

        monkeypatch.setattr(fanout.asyncio, 'sleep', fake_sleep)
        await fanout._submit_l2_tidy_after_stores('tidy', 'b')
        assert submitted == ['tidy']

    async def test_a_batch_that_never_quiets_is_not_waited_forever(
        self, tidy_db, monkeypatch
    ):
        maker, submitted = tidy_db
        async with maker() as db:
            db.add(
                Task(
                    id='s1',
                    title='t',
                    created_by='u',
                    store_id='st',
                    batch_id='b',
                    status=TaskStatus.WAITING,
                )
            )
            await db.commit()

        async def fake_sleep(_s):
            pass

        monkeypatch.setattr(fanout.asyncio, 'sleep', fake_sleep)
        monkeypatch.setattr(fanout, 'L2_TIDY_WAIT_S', 0)
        await fanout._submit_l2_tidy_after_stores('tidy', 'b')
        assert submitted == ['tidy']

    async def test_an_empty_batch_starts_right_away(self, tidy_db, monkeypatch):
        maker, submitted = tidy_db

        async def fake_sleep(_s):
            raise AssertionError('nothing to wait for')

        monkeypatch.setattr(fanout.asyncio, 'sleep', fake_sleep)
        await fanout._submit_l2_tidy_after_stores('tidy', 'b')
        assert submitted == ['tidy']
