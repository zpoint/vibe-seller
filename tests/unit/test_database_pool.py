"""Slow requests never keep other requests away from the database."""

import asyncio

import pytest

from app import database

pytestmark = pytest.mark.unit

# Well past what a capped pool hands out (5 pooled + 10 overflow).
SLOW_REQUESTS = 40


@pytest.mark.asyncio
async def test_a_query_runs_while_many_sessions_hold_a_connection():
    held = [database.async_session() for _ in range(SLOW_REQUESTS)]

    async def query(session):
        return (await session.connection()).exec_driver_sql('SELECT 1')

    try:
        # A request between its sign-in lookup and its response: the
        # session has a connection and has not given it back.
        async with asyncio.timeout(5):
            for session in held:
                await query(session)
            async with database.async_session() as other:
                assert (await (await query(other))).scalar() == 1
    finally:
        for session in held:
            await session.close()
        await database.engine.dispose()
