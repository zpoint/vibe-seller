"""A write in progress never locks readers out of the app database."""

import sqlite3

import pytest

from app import database
from app.config import DB_PATH

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_reads_succeed_while_a_write_holds_the_database():
    async with database.engine.begin() as conn:
        await conn.exec_driver_sql('CREATE TABLE IF NOT EXISTS wal_probe (x)')
    await database.enable_wal()
    writer = sqlite3.connect(str(DB_PATH), isolation_level=None)
    try:
        writer.execute('BEGIN EXCLUSIVE')
        writer.execute('INSERT INTO wal_probe VALUES (1)')
        async with database.engine.connect() as conn:
            rows = await conn.exec_driver_sql('SELECT count(*) FROM wal_probe')
            assert rows.scalar() == 0
    finally:
        writer.close()
        async with database.engine.begin() as conn:
            await conn.exec_driver_sql('DROP TABLE wal_probe')
