"""A unit test's database engine never outlives its event loop."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from tests.unit.engine_disposal import disposing_engines

pytestmark = pytest.mark.unit


async def test_an_undisposed_engine_is_closed_with_its_thread(monkeypatch):
    async with disposing_engines(monkeypatch):
        engine = create_async_engine(
            'sqlite+aiosqlite://', poolclass=StaticPool
        )
        async with engine.connect() as conn:
            await conn.execute(text('SELECT 1'))
            raw = await conn.get_raw_connection()
            worker = raw.driver_connection._thread
        assert worker.is_alive()

    worker.join(timeout=5)
    assert not worker.is_alive()
