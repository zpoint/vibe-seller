"""Which ads path a task is told it is on — in the ads service's words.

Skill routing decides what a store task CAN load; the prompt says which
path it is ON. The case that needs it: an all-stores fanout whose plan
was written once, by a planner with no store, and is handed verbatim to
every store — the API ones and the console ones alike. So the planner
sees each store's served label and the served note for every store, and
each store task hears its own served note after the plan, as the last
word.

The words are the service's (``app/ads_served.py``): nothing is said
when it serves none, so an installation that never used the ads service
gets exactly the prompt it had before.
"""

import os

os.environ.setdefault('SECRET_KEY', 'test-secret-key-for-testing-only')

import sys

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app import ads_served
from app.models.base import Base
from app.models.store import Store
from app.models.task import Task
from app.task_runner import TaskHeader, build_system_extra

pytestmark = pytest.mark.unit

CONSOLE_PLAN = '1. Open the seller ad console\n2. Read spend and sales'


@pytest_asyncio.fixture
async def db(monkeypatch):
    """An in-memory database every ``async_session`` binding points at."""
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
    for name, module in list(sys.modules.items()):
        if name.startswith('app.') and getattr(module, 'async_session', None):
            monkeypatch.setattr(f'{name}.async_session', maker)
    yield maker
    await engine.dispose()


#: What the service serves (placeholder words: the real ones are its).
API_NOTE = 'Ads (served): this store reads its ads over the API.'
CONSOLE_NOTE = 'Ads (served): this store reads its ads in its console.'
API_LABEL = 'ads (served): API'
CONSOLE_LABEL = 'ads (served): console'
OVERVIEW = 'Ads across stores (served): each store does its own.'


def _store(store_id: str, name: str, authorized: bool) -> Store:
    return Store(
        id=store_id,
        name=name,
        slug=name,
        browser_backend='chrome',
        browser_config='{"headless": true}',
        platforms='["amazon"]',
        countries='["SA"]',
        ads_authorized=authorized,
    )


@pytest.fixture
def api_store():
    return _store('store-api', 'shop-api', True)


@pytest.fixture
def console_store():
    return _store('store-console', 'shop-console', False)


async def _seed(db, *stores):
    async with db() as session:
        session.add_all(stores)
        await session.commit()


async def _serve(db, api_store, console_store):
    """The store answer of a service that words every store's path."""
    async with db() as session:
        for store, note, label in (
            (api_store, API_NOTE, API_LABEL),
            (console_store, CONSOLE_NOTE, CONSOLE_LABEL),
        ):
            row = await session.get(Store, store.id)
            for each in (row, store):  # the row, and the one a task holds
                ads_served.record(
                    each, [{'ads_mode_note': note, 'ads_label': label}]
                )
        await ads_served.record_installation(
            session, {'acting_store': True, 'ads_overview_note': OVERVIEW}
        )
        await session.commit()


def _fanout_child(store: Store) -> Task:
    """A fanout child: the schedule's shared plan, on one store."""
    return Task(
        id=f'task-{store.id}',
        title='Ad spend, every store',
        store_id=store.id,
        created_by='user-1',
        status='planned',
        plan_mode=True,
        plan=CONSOLE_PLAN,
    )


def _planner() -> Task:
    return Task(
        id='task-plan',
        title='Plan: ad spend, every store',
        store_id=None,
        created_by='user-1',
        status='pending',
        plan_mode=True,
        is_plan_only=True,
    )


async def _prompt(task: Task, store: Store | None) -> str:
    header = TaskHeader.EXECUTE if store else TaskHeader.DESIGN
    bundle = await build_system_extra(task, store, header=header)
    return bundle.system_extra


class TestNothingServed:
    @pytest.mark.asyncio
    async def test_a_store_task_hears_nothing_about_ads(
        self, db, console_store
    ):
        await _seed(db, console_store)
        body = await _prompt(_fanout_child(console_store), console_store)
        assert 'Ads' not in body.split(CONSOLE_PLAN)[1]

    @pytest.mark.asyncio
    async def test_the_planner_sees_no_ads_labels(self, db, console_store):
        await _seed(db, console_store)
        body = await _prompt(_planner(), None)
        assert 'ads' not in body.split('Available stores:')[1].split('\n')[1]
        assert OVERVIEW not in body

    @pytest.mark.asyncio
    async def test_a_store_task_hears_only_the_neutral_table_scope(
        self, db, console_store
    ):
        await _seed(db, console_store)
        body = await _prompt(_fanout_child(console_store), console_store)
        flat = ' '.join(body.split())
        assert (
            'The `CHANGE_LOG.tsv` here holds only the rows earlier '
            'tasks synced.'
        ) in flat
        assert "service's change history" not in flat
        assert 'write applied through the ads service' not in flat


class TestServed:
    @pytest.mark.asyncio
    async def test_the_planner_sees_each_stores_served_label(
        self, db, api_store, console_store
    ):
        await _seed(db, api_store, console_store)
        await _serve(db, api_store, console_store)
        body = await _prompt(_planner(), None)
        assert '"shop-api" (id: store-api)' in body
        api_line = next(ln for ln in body.splitlines() if '"shop-api"' in ln)
        console_line = next(
            ln for ln in body.splitlines() if '"shop-console"' in ln
        )
        assert api_line.endswith(f'— {API_LABEL}')
        assert console_line.endswith(f'— {CONSOLE_LABEL}')
        assert OVERVIEW in body

    @pytest.mark.asyncio
    async def test_a_store_is_told_its_served_path_over_the_plan(
        self, db, api_store, console_store
    ):
        """The shared plan still reaches the store; the served note is
        what answers it, so it comes after the plan — the last word.
        Placed before it, glm-4.7 followed the plan's console steps on
        an API store."""
        await _seed(db, api_store, console_store)
        await _serve(db, api_store, console_store)
        body = await _prompt(_fanout_child(api_store), api_store)
        assert API_NOTE in body
        assert CONSOLE_NOTE not in body
        assert body.rindex(API_NOTE) > body.index(CONSOLE_PLAN)

    @pytest.mark.asyncio
    async def test_each_store_hears_only_its_own(
        self, db, api_store, console_store
    ):
        await _seed(db, api_store, console_store)
        await _serve(db, api_store, console_store)
        body = await _prompt(_fanout_child(console_store), console_store)
        assert CONSOLE_NOTE in body
        assert API_NOTE not in body
        assert OVERVIEW not in body

    @pytest.mark.asyncio
    async def test_the_line_follows_what_the_service_last_said(
        self, db, api_store, console_store
    ):
        """A later answer with no note takes the line away again."""
        await _seed(db, api_store, console_store)
        await _serve(db, api_store, console_store)
        ads_served.record(api_store, [{}])
        body = await _prompt(_fanout_child(api_store), api_store)
        assert API_NOTE not in body
