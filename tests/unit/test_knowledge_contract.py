"""Unit tests for where an install's knowledge stands and what a
catalog run may write.

- ``tier_error``: the global run changes ``knowledge/`` (not the shipped
  ``knowledge/project/``); a store's run changes its own store and only
  appends to ``knowledge/``.
- ``init_db`` records where an install's knowledge stands: a fresh
  install owes nothing; an install that existed before the floor owes
  one reorganisation; a later boot never moves an existing floor.
"""

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app import knowledge_contract as kc
from app.database import init_db
from app.models.app_settings import AppSettings
from app.models.base import Base

pytestmark = pytest.mark.unit


def _err(path, slug, append=False):
    return kc.tier_error(path, slug, append=append)


class TestTier:
    def test_global_run_tidies_shared_knowledge_only(self):
        assert _err('knowledge/notes.md', None) is None
        assert _err('./knowledge/amazon-reports.md', None) is None
        assert _err('knowledge/project/common/a.md', None)
        assert _err('stores/acme-x/notes.md', None)
        assert _err('stores/acme-x/notes.md', None, append=True)

    def test_a_differently_cased_path_is_the_same_tier(self):
        """macOS resolves `Stores/` to `stores/`: the same store's file."""
        assert _err('Stores/ACME/notes.md', 'acme') is None
        assert _err('Stores/other/notes.md', 'acme')

    def test_store_run_tidies_its_own_store_only(self):
        assert _err('stores/acme-x/notes.md', 'acme-x') is None
        assert _err('stores/acme-x/logistics.md', 'acme-x') is None
        assert _err('stores/beta-y/notes.md', 'acme-x')
        assert _err('stores/beta-y/notes.md', 'acme-x', append=True)
        assert _err('../stores/acme-x/notes.md', 'acme-x')
        assert _err('stores/acme-x/../beta-y/notes.md', 'acme-x')
        assert _err('knowledge/../stores/acme-x/notes.md', None)
        assert _err('stores/acme-x/sub/../notes.md', 'acme-x') is None

    def test_store_run_never_writes_the_every_store_rules(self):
        """Observed live: a store run appended another store's rule to
        knowledge/notes.md, making it a rule for every store."""
        err = _err('knowledge/notes.md', 'acme-x', append=True)
        assert err and 'every store' in err
        assert _err('knowledge/notes.md', None) is None  # the global run

    def test_store_run_only_appends_to_shared_knowledge(self):
        """Store runs go in parallel and each sees one store: editing or
        cutting a shared note could drop what another store needs."""
        assert (
            _err('knowledge/amazon-reports.md', 'acme-x', append=True) is None
        )
        assert (
            _err('knowledge/skills/review-collect.md', 'acme-x', append=True)
            is None
        )
        err = _err('knowledge/amazon-reports.md', 'acme-x')
        assert err and 'append' in err.lower()
        assert _err('knowledge/project/common/a.md', 'acme-x', append=True)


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


async def _floor(maker):
    async with maker() as db:
        row = await db.get(AppSettings, kc.FLOOR_KEY)
        return row.value if row else None


class TestFloorAtBoot:
    async def test_a_fresh_install_owes_nothing(self, monkeypatch):
        maker = await _db(monkeypatch)
        await init_db()
        assert await _floor(maker) == str(kc.KNOWLEDGE_CONTRACT)
        async with maker() as db:
            assert not await kc.needs_cleanup(db, kc.L2_SCOPE)
            assert not await kc.needs_cleanup(db, kc.store_scope('s1'))

    async def test_an_install_from_before_owes_one_cleanup(self, monkeypatch):
        maker = await _db(monkeypatch)
        await init_db()  # the old install's first boot (catalog seeded)
        async with maker() as db:  # ...from a release with no floor
            await db.execute(
                delete(AppSettings).where(AppSettings.key == kc.FLOOR_KEY)
            )
            await db.commit()
        await init_db()  # the upgrade's boot
        assert await _floor(maker) == '1'
        async with maker() as db:
            assert await kc.needs_cleanup(db, kc.L2_SCOPE)
            assert await kc.needs_cleanup(db, kc.store_scope('s1'))
            await kc.mark_cleaned(db, kc.store_scope('s1'))
            await db.commit()
            assert not await kc.needs_cleanup(db, kc.store_scope('s1'))
            assert await kc.needs_cleanup(db, kc.store_scope('s2'))

    async def test_a_later_boot_never_moves_the_floor(self, monkeypatch):
        maker = await _db(monkeypatch)
        await init_db()
        async with maker() as db:
            row = await db.get(AppSettings, kc.FLOOR_KEY)
            row.value = '1'
            await db.commit()
        await init_db()
        assert await _floor(maker) == '1'

    async def test_no_floor_recorded_means_nothing_owed(self, monkeypatch):
        maker = await _db(monkeypatch)
        async with maker() as db:
            assert not await kc.needs_cleanup(db, kc.L2_SCOPE)
