"""A system schedule always runs (the knowledge catalogs every task reads
depend on it): a boot turns one an older version let the user pause back
on, and pausing one is refused (tests/workflow/test_wf_catalog_sync.py).
"""

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.database import init_db
from app.models.base import Base
from app.models.schedule import Schedule
from app.models.schedule_constants import SYSTEM_CATALOG_SYNC_ID

pytestmark = pytest.mark.unit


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


async def test_a_paused_system_schedule_runs_again_after_the_upgrade(
    monkeypatch,
):
    maker = await _db(monkeypatch)
    await init_db()  # the install's first boot seeds it, active
    async with maker() as db:  # a user paused it under the old version
        sched = await db.get(Schedule, SYSTEM_CATALOG_SYNC_ID)
        assert sched.is_active is True
        sched.is_active = False
        db.add(
            Schedule(
                title='Mine',
                description='x',
                schedule_type='days',
                schedule_time='09:00',
                is_active=False,
                created_by=sched.created_by,
            )
        )
        await db.commit()

    await init_db()  # the upgrade's boot

    async with maker() as db:
        assert (await db.get(Schedule, SYSTEM_CATALOG_SYNC_ID)).is_active
        # A user's own paused schedule stays paused.
        mine = [
            s
            for s in (await db.execute(Schedule.__table__.select())).all()
            if s.title == 'Mine'
        ]
        assert [s.is_active for s in mine] == [False]
