"""The database the chat workflow tests run on.

Each session of the chat workflow engine gets its own connection, so
the chat manager's turns and the test's own session never share one
sqlite transaction.
"""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.task import Task

pytestmark = pytest.mark.workflow


async def test_the_tests_insert_survives_a_chat_sessions_rollback(
    async_engine,
):
    """A manager session finishing rolls its connection back; on the one
    shared in-memory connection that undid the test's flushed INSERT,
    the commit stored nothing and the next UPDATE raised StaleDataError."""
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    async with maker() as test_side:
        test_side.add(
            Task(id='t-iso', title='sales', created_by='u-1', status='running')
        )
        await test_side.flush()
        async with maker() as manager_side:
            await manager_side.rollback()
        await test_side.commit()
    async with maker() as check:
        assert await check.get(Task, 't-iso') is not None
