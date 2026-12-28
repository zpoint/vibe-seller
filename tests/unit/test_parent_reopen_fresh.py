"""reopen_parent_if_child_active acts on the parent's live status."""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import task_children
from app.models.task import Task

pytestmark = pytest.mark.unit


async def test_a_parent_that_completed_since_the_request_loaded_it_reopens(
    tmp_path,
):
    """Creating a child reads its parent first (validate_parent_task).
    With expire_on_commit=False that parent instance stays cached after
    the child's commit; a parent whose run finished in the meantime
    must still be reopened."""
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path}/t.db')
    async with engine.begin() as conn:
        await conn.run_sync(Task.__table__.create)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with maker() as setup:
            setup.add_all([
                Task(
                    id='p1',
                    title='Parent',
                    created_by='u',
                    status='running',
                ),
                Task(
                    id='c1',
                    title='Child 1',
                    created_by='u',
                    status='completed',
                    parent_task_id='p1',
                ),
            ])
            await setup.commit()
        async with maker() as request:
            # The request reads the parent while it is still running.
            parent = await request.get(Task, 'p1')
            assert parent.status == 'running'
            # Its run finishes before the new child is committed.
            async with maker() as other:
                row = await other.get(Task, 'p1')
                row.status = 'completed'
                row.result = 'done'
                await other.commit()
            child = Task(
                id='c2',
                title='Child 2',
                created_by='u',
                status='pending',
                parent_task_id='p1',
            )
            request.add(child)
            await request.commit()
            await task_children.reopen_parent_if_child_active(child, request)
        async with maker() as check:
            assert (await check.get(Task, 'p1')).status == 'waiting'
    finally:
        await engine.dispose()
