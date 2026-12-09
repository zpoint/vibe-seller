"""Workflow: the ads-notes retraction pass and its same-night tidy.

A scope that owes the retraction pass gets TWO runs, in order: the
pass (its own prompt, the guard around it), then — once the pass has
ended, however it ended — the scope's normal catalog tidy with exactly
main's guidance. Never one run: a run told to tidy at the same time as
the pass could not keep the byte-identical promise.
"""

import asyncio
import json
import uuid

import pytest
import pytest_asyncio

from app import ads_notes_contract, ads_skill
from app.knowledge_contract import store_scope
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    SYSTEM_CATALOG_SYNC_ID,
    PhaseMode,
    StalenessCheck,
)
from app.models.store import Store
from app.models.task import Task
from app.prompts import CATALOG_DESC_L3, CATALOG_TIDY_PROMPT_L3
from app.task_runner_auto import auto_run_task
from app.task_states import TaskStatus
from tests.workflow.conftest import real_sleep, wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow


@pytest_asyncio.fixture
async def catalog_schedule(override_async_session, admin_user):
    """The system catalog-sync all-stores schedule."""
    async with override_async_session() as db:
        sched = Schedule(
            id=SYSTEM_CATALOG_SYNC_ID,
            title='Update Knowledge Catalogs',
            schedule_type='days',
            schedule_time='03:00',
            interval_value=1,
            is_active=True,
            is_system=True,
            phase_mode=PhaseMode.TWO_PHASE,
            staleness_check=StalenessCheck.CATALOG,
            created_by=admin_user.id,
        )
        db.add(sched)
        await db.commit()
        await db.refresh(sched)
        return sched


RETRACTIONS = {
    'retractions': [
        {
            'date': '2026-12-08',
            'calls': ['GET /facts/funnel', 'POST /facts/funnel'],
            'fixed': 'The funnel is there.',
            'retracts': 'The funnel is unavailable.',
        }
    ]
}


@pytest.fixture
def ads_skill_tree(monkeypatch, tmp_path):
    """An installed ads skill with a retraction list, and a tier root
    the guard can snapshot without touching any real home."""
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    root.mkdir(parents=True)
    (root / 'SKILL.md').write_text('# skill', encoding='utf-8')
    (root / 'retractions.json').write_text(
        json.dumps(RETRACTIONS), encoding='utf-8'
    )
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)
    monkeypatch.setattr('app.ads_notes_contract.VIBE_SELLER_DIR', tmp_path)
    return root


async def _store(admin_client, override_async_session) -> Store:
    made = await admin_client.post('/api/stores', json={'name': 'Pair'})
    assert made.status_code == 200
    store_id = made.json()['id']
    slug = made.json()['slug']
    async with override_async_session() as db:
        store = await db.get(Store, store_id)
        store.ads_authorized = True
        await db.commit()
    return store_id, slug


async def _catalog_task(
    override_async_session, store_id, admin_user, task_id=None
) -> str:
    task_id = task_id or str(uuid.uuid4())
    async with override_async_session() as db:
        db.add(
            Task(
                id=task_id,
                store_id=store_id,
                schedule_id=SYSTEM_CATALOG_SYNC_ID,
                created_by=admin_user.id,
                title='Update Knowledge Catalogs',
                description=CATALOG_DESC_L3.replace('<slug>', 'pair'),
                status=TaskStatus.PENDING,
            )
        )
        await db.commit()
    return task_id


async def _dispatch(override_async_session, task_id, store_id):
    async with override_async_session() as db:
        store = await db.get(Store, store_id)
    asyncio.create_task(auto_run_task(task_id, store))
    await real_sleep(0.15)


class TestTheRetractionPair:
    async def test_an_owed_scope_runs_the_pass_then_mains_tidy(
        self,
        admin_client,
        admin_user,
        install_fake_agent,
        override_async_session,
        mock_knowledge_sync,
        catalog_schedule,
        ads_skill_tree,
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='Catalog regenerated', skip_plan=True
        )
        store_id, slug = await _store(admin_client, override_async_session)
        scope = store_scope(store_id)
        async with override_async_session() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await db.commit()
        pass_id = await _catalog_task(
            override_async_session, store_id, admin_user
        )
        await _dispatch(override_async_session, pass_id, store_id)
        row = await wait_for_task(admin_client, pass_id, timeout=30)
        assert row['status'] == 'completed'

        # The pass ran with the retract prompt, and cleared the debt.
        assert (
            'retraction list below' in install_fake_agent.calls[-1].system_extra
        )
        async with override_async_session() as db:
            assert not await ads_notes_contract.owed(db, scope)
            tidy_id = await ads_notes_contract.tidy_task_id(db, scope)
        assert tidy_id is not None
        async with override_async_session() as db:
            tidy = await db.get(Task, tidy_id)
        assert tidy is not None and tidy.status == TaskStatus.PENDING

        # The tidy half: main's guidance, byte for byte.
        await _dispatch(override_async_session, tidy_id, store_id)
        row = await wait_for_task(admin_client, tidy_id, timeout=30)
        assert row['status'] == 'completed'
        assert (
            'retraction list below'
            not in install_fake_agent.calls[-1].system_extra
        )
        assert (
            CATALOG_TIDY_PROMPT_L3.replace('<slug>', slug)
            in install_fake_agent.calls[-1].system_extra
        )
        # The reservation is spent.
        async with override_async_session() as db:
            assert await ads_notes_contract.tidy_task_id(db, scope) is None

    async def test_a_failed_pass_still_runs_the_tidy_and_keeps_the_debt(
        self,
        admin_client,
        admin_user,
        install_fake_agent,
        override_async_session,
        mock_knowledge_sync,
        catalog_schedule,
        ads_skill_tree,
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='nope',
            skip_plan=True,
            should_fail=True,
            fail_at_phase='execute',
        )
        store_id, slug = await _store(admin_client, override_async_session)
        scope = store_scope(store_id)
        async with override_async_session() as db:
            await ads_notes_contract.version_installed(db, 'v9')
            await db.commit()
        pass_id = await _catalog_task(
            override_async_session, store_id, admin_user
        )
        await _dispatch(override_async_session, pass_id, store_id)
        row = await wait_for_task(admin_client, pass_id, timeout=30)
        assert row['status'] == 'failed'

        # The debt is kept …
        async with override_async_session() as db:
            assert await ads_notes_contract.owed(db, scope)
            tidy_id = await ads_notes_contract.tidy_task_id(db, scope)
        assert tidy_id is not None
        # … and the tidy still runs, with main's guidance.
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='Catalog regenerated', skip_plan=True
        )
        await _dispatch(override_async_session, tidy_id, store_id)
        row = await wait_for_task(admin_client, tidy_id, timeout=30)
        assert row['status'] == 'completed'
        assert (
            'retraction list below'
            not in install_fake_agent.calls[-1].system_extra
        )
        # The debt outlives the tidy: tomorrow's pass retries it.
        async with override_async_session() as db:
            assert await ads_notes_contract.owed(db, scope)

    async def test_an_unowed_scope_gets_one_run_and_no_tidy(
        self,
        admin_client,
        admin_user,
        install_fake_agent,
        override_async_session,
        mock_knowledge_sync,
        catalog_schedule,
        ads_skill_tree,
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='Catalog regenerated', skip_plan=True
        )
        store_id, slug = await _store(admin_client, override_async_session)
        scope = store_scope(store_id)
        # Nothing owed: the catalog is current, so the task skips.
        task_id = await _catalog_task(
            override_async_session, store_id, admin_user
        )
        await _dispatch(override_async_session, task_id, store_id)
        row = await wait_for_task(admin_client, task_id, timeout=30)
        assert row['status'] == 'completed'
        async with override_async_session() as db:
            assert await ads_notes_contract.tidy_task_id(db, scope) is None
