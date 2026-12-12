"""Workflow: after a catalog run, the catalog indexes exactly the files.

Every task finds knowledge through its tier's CATALOG.md. The tidy now
moves and deletes files, and a weak model may do it in the wrong order
or write an incomplete catalog twice (the write-time rules are told
once). Played here as a bad model through the real file endpoints and
the real ``auto_run_task``; whatever it does, the run must end with no
file left out of the index and no row pointing at a missing file.
"""

import asyncio
import uuid

import pytest
import pytest_asyncio

from app import knowledge_contract
from app.models.app_settings import AppSettings
from app.models.schedule import Schedule
from app.models.schedule_constants import (
    SYSTEM_CATALOG_SYNC_ID,
    PhaseMode,
    StalenessCheck,
)
from app.models.store import Store
from app.models.task import Task
import app.task_runner_auto as _task_runner_auto
from app.task_runner_auto import auto_run_task
from app.task_states import TaskStatus
from app.workspace.catalog_index import drift
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

HEADER = '| File | Relevance | Summary |\n|---|---|---|\n'


@pytest_asyncio.fixture
async def catalog_schedule(override_async_session, admin_user):
    async with override_async_session() as db:
        db.add(
            Schedule(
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
        )
        await db.commit()


@pytest_asyncio.fixture
async def shop(admin_client, mock_workspace, mock_knowledge_sync):
    r = await admin_client.post('/api/stores', json={'name': 'IndexShop'})
    store = r.json()
    slug = store['slug']
    root = mock_workspace.root
    (root / 'knowledge').mkdir(exist_ok=True)
    (root / 'knowledge' / 'CATALOG.md').write_text(HEADER, encoding='utf-8')
    d = root / 'stores' / slug
    d.mkdir(parents=True, exist_ok=True)
    for name in ('notes.md', 'returns.md', 'ads.md'):
        (d / name).write_text(
            f'# {name[:-3]} facts\n\nEnough words to be real.\n',
            encoding='utf-8',
        )
    mock_knowledge_sync.stale_overrides[slug] = (False, True)
    return store


def _row(slug, name):
    return f'| stores/{slug}/{name} |  | {name} facts |\n'


def _full_catalog(root, slug):
    """A catalog a good model would write: every store file, one row."""
    names = sorted(
        p.name
        for p in (root / 'stores' / slug).iterdir()
        if p.suffix == '.md' and p.name != 'CATALOG.md'
    )
    return HEADER + ''.join(_row(slug, n) for n in names)


async def _run(
    override_async_session, store, admin_user, during_run, fake, tid=None
):
    fake.default_scenario = FakeAgentScenario(
        result='Tidied and cataloged', skip_plan=True, during_run=during_run
    )
    tid = tid or str(uuid.uuid4())
    async with override_async_session() as db:
        db.add(
            Task(
                id=tid,
                store_id=store['id'],
                schedule_id=SYSTEM_CATALOG_SYNC_ID,
                created_by=admin_user.id,
                title='Update Knowledge Catalogs',
                status=TaskStatus.PENDING,
            )
        )
        await db.commit()
        row = await db.get(Store, store['id'])
    asyncio.create_task(auto_run_task(tid, row))
    return tid


async def test_a_file_deleted_after_the_catalog_leaves_no_dangling_row(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    slug = shop['slug']

    async def bad_model(tid):
        catalog = _full_catalog(mock_workspace.root, slug)
        r = await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': catalog},
        )
        assert r.status_code == 200, r.text
        # ...then, out of order, cuts a file it had indexed.
        r = await admin_client.delete(
            f'/api/workspace/file?path=stores/{slug}/returns.md&task_id={tid}'
        )
        assert r.status_code == 200, r.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        bad_model,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    assert drift(mock_workspace.root, slug) == ([], [])


async def test_a_file_created_after_the_catalog_is_indexed(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    slug = shop['slug']

    async def bad_model(tid):
        catalog = _full_catalog(mock_workspace.root, slug)
        r = await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': catalog},
        )
        assert r.status_code == 200, r.text
        r = await admin_client.post(
            f'/api/workspace/file/append?path=stores/{slug}/fbn-booking.md'
            f'&task_id={tid}',
            json={'content': '# FBN booking\n\nThe calendar opens at noon.'},
        )
        assert r.status_code == 200, r.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        bad_model,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    assert drift(mock_workspace.root, slug) == ([], [])
    catalog = (mock_workspace.root / 'stores' / slug / 'CATALOG.md').read_text(
        encoding='utf-8'
    )
    assert f'| stores/{slug}/fbn-booking.md |  | FBN booking |' in catalog
    # The model's own rows are kept as it wrote them.
    assert _row(slug, 'ads.md') in catalog


async def test_an_incomplete_catalog_written_twice_is_completed(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    """The completeness rule is told once; a second identical write goes
    through as written — the run must still end with every file indexed."""
    slug = shop['slug']

    async def bad_model(tid):
        catalog = HEADER + _row(slug, 'notes.md')
        url = f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}'
        first = await admin_client.put(url, json={'content': catalog})
        assert first.status_code == 400
        second = await admin_client.put(url, json={'content': catalog})
        assert second.status_code == 200, second.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        bad_model,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    assert drift(mock_workspace.root, slug) == ([], [])


async def test_the_agent_is_told_once_and_fixes_it(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    """The runtime check: a catalog run that finishes with a broken index
    is refused once, naming the rows; the agent rewrites the catalog and
    its next submit goes through."""
    slug = shop['slug']
    seen = {}

    async def model_that_listens(tid):
        url = f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}'
        r = await admin_client.put(
            url, json={'content': _full_catalog(mock_workspace.root, slug)}
        )
        assert r.status_code == 200, r.text
        await admin_client.delete(
            f'/api/workspace/file?path=stores/{slug}/returns.md&task_id={tid}'
        )
        first = await admin_client.post(
            f'/api/tasks/{tid}/result', json={'result': 'Tidied.'}
        )
        seen['first'] = (first.status_code, first.text)
        # Told what is wrong, it rewrites the catalog from the files.
        await admin_client.put(
            url, json={'content': _full_catalog(mock_workspace.root, slug)}
        )
        second = await admin_client.post(
            f'/api/tasks/{tid}/result', json={'result': 'Tidied.'}
        )
        seen['second'] = second.status_code

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        model_that_listens,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    status, text = seen['first']
    assert status == 400
    assert f'stores/{slug}/returns.md' in text
    assert 'no longer exists' in text
    assert seen['second'] == 200
    assert drift(mock_workspace.root, slug) == ([], [])


async def test_a_run_that_fails_halfway_still_leaves_a_whole_index(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    """Observed live: a store run moved notes into new files, then hit the
    provider's quota. Its old catalog came back — without the new files."""
    slug = shop['slug']

    async def model_that_runs_out_of_credit(tid):
        r = await admin_client.post(
            f'/api/workspace/file/append?path=stores/{slug}/fbn-booking.md'
            f'&task_id={tid}',
            json={'content': '# FBN booking\n\nThe calendar opens at noon.'},
        )
        assert r.status_code == 200, r.text
        await admin_client.delete(
            f'/api/workspace/file?path=stores/{slug}/returns.md&task_id={tid}'
        )

    (mock_workspace.root / 'stores' / slug / 'CATALOG.md').write_text(
        _full_catalog(mock_workspace.root, slug), encoding='utf-8'
    )
    install_fake_agent.default_scenario = FakeAgentScenario(
        skip_plan=True,
        error_result='API Error: 429 quota exhausted',
        during_run=model_that_runs_out_of_credit,
    )
    tid = str(uuid.uuid4())
    async with override_async_session() as db:
        db.add(
            Task(
                id=tid,
                store_id=shop['id'],
                schedule_id=SYSTEM_CATALOG_SYNC_ID,
                created_by=admin_user.id,
                title='Update Knowledge Catalogs',
                status=TaskStatus.PENDING,
            )
        )
        await db.commit()
        row = await db.get(Store, shop['id'])
    asyncio.create_task(auto_run_task(tid, row))
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'failed'
    assert drift(mock_workspace.root, slug) == ([], [])


async def test_a_reorg_append_keeps_every_index_whole(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    """Observed live: a reorg store run appends a NEW correction file
    (the one knowledge/ write the exception allows) after the L2
    catalog was written — the shared index and every store's must
    still end whole, so the run's reconcile covers the shared tier and
    the other stores exactly while the reorg exception is open."""
    root = mock_workspace.root
    meta = root / '.claude' / 'skills' / '.sync_meta.json'
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text('{"synced_skills": ["review-collect"]}', encoding='utf-8')
    (root / '.claude' / 'skills' / 'review-collect').mkdir(
        parents=True, exist_ok=True
    )
    other = root / 'stores' / 'other-shop'
    other.mkdir(parents=True)
    (other / 'notes.md').write_text(
        '# Notes\n\nacos_target: 20 and words\n', encoding='utf-8'
    )
    (other / 'CATALOG.md').write_text(
        HEADER + '| stores/other-shop/notes.md |  | Rules |\n', encoding='utf-8'
    )
    # The install owes the reorganisation (floor below the contract).
    async with override_async_session() as db:
        db.add(AppSettings(key=knowledge_contract.FLOOR_KEY, value='1'))
        await db.commit()
    slug = shop['slug']

    async def appends_a_new_correction(tid):
        r = await admin_client.post(
            '/api/workspace/file/append'
            '?path=knowledge/skills/review-collect.md'
            f'&task_id={tid}',
            json={'content': '# Correction\n\nThe page shows 10, not 20.\n'},
        )
        assert r.status_code == 200, r.text
        r = await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': _full_catalog(root, slug)},
        )
        assert r.status_code == 200, r.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        appends_a_new_correction,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    assert drift(root, None) == ([], [])
    assert drift(root, slug) == ([], [])
    assert drift(root, 'other-shop') == ([], [])


async def test_a_store_run_writing_only_its_own_rows_carries_the_l2_rows(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    """A store run can no longer write knowledge/, so the shared rows
    reach a store's catalog through its own write: the model sends only
    its own store's rows and the server assembles the L2 rows in front
    (catalog_validation.assemble_store_catalog). A store whose run has
    not happened yet still shows the gap — a newer L2 catalog makes
    every L3 stale, so the next sync runs it."""
    root = mock_workspace.root
    # L2 gains a file and its row after other-shop cataloged itself.
    (root / 'knowledge' / 'amazon-fees.md').write_text(
        '# Amazon fees\n\nFee invoices publish late, with real words.\n',
        encoding='utf-8',
    )
    (root / 'knowledge' / 'CATALOG.md').write_text(
        HEADER + '| knowledge/amazon-fees.md | amazon | Fee notes |\n',
        encoding='utf-8',
    )
    other = root / 'stores' / 'other-shop'
    other.mkdir(parents=True)
    (other / 'notes.md').write_text(
        '# Notes\n\nacos_target: 20 and words\n', encoding='utf-8'
    )
    (other / 'CATALOG.md').write_text(
        HEADER + '| stores/other-shop/notes.md |  | Rules |\n', encoding='utf-8'
    )
    slug = shop['slug']

    async def writes_own_rows_only(tid):
        own = ''.join(
            _row(slug, n)
            for n in sorted(
                p.name
                for p in (root / 'stores' / slug).iterdir()
                if p.suffix == '.md' and p.name != 'CATALOG.md'
            )
        )
        r = await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': HEADER + own},
        )
        assert r.status_code == 200, r.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        writes_own_rows_only,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    assert drift(root, None) == ([], [])
    # The store's own write landed with the L2 rows in front.
    assert drift(root, slug) == ([], [])
    catalog = (root / 'stores' / slug / 'CATALOG.md').read_text(
        encoding='utf-8'
    )
    assert '| knowledge/amazon-fees.md | amazon | Fee notes |' in catalog
    # The store that did not run yet still owes its row: the gap is
    # what makes its next sync run it.
    missing, _ = drift(root, 'other-shop')
    assert 'knowledge/amazon-fees.md' in missing


async def test_a_run_that_edits_after_its_catalog_is_not_redone_next_night(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
):
    """Observed live: a tidy wrote its catalog, then trimmed STORE.md; the
    file was newer than the catalog, so the next night tidied the store
    again for nothing. What a completed run leaves is what it reviewed."""
    slug = shop['slug']
    root = mock_workspace.root

    async def edits_after_catalog(tid):
        await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': _full_catalog(root, slug)},
        )
        await asyncio.sleep(0.05)
        r = await admin_client.post(
            f'/api/workspace/file/edit?path=stores/{slug}/ads.md&task_id={tid}',
            json={
                'old_string': 'Enough words to be real.',
                'new_string': 'Enough words, shortened.',
            },
        )
        assert r.status_code == 200, r.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        edits_after_catalog,
        install_fake_agent,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    d = root / 'stores' / slug
    newest = max(
        p.stat().st_mtime for p in d.iterdir() if p.name != 'CATALOG.md'
    )
    assert (d / 'CATALOG.md').stat().st_mtime >= newest


async def test_the_index_is_whole_before_the_task_says_completed(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
    monkeypatch,
):
    """A completed catalog run must not report COMPLETED while its
    catalog still misses rows: every later task — and every test —
    that reads the index the moment the status flips would see a
    half-reconciled catalog (observed live: the knowledge-cleanup e2e
    polled status, returned, and read a mid-reconcile catalog). The
    reconcile runs BEFORE the terminal transition; the finally block
    keeps covering a FAILED run."""
    real = _task_runner_auto._reconcile_catalog_index
    entered = asyncio.Event()
    release = asyncio.Event()

    async def _gated(task_id, slug, *, reorg=False):
        entered.set()
        await release.wait()
        await real(task_id, slug, reorg=reorg)

    monkeypatch.setattr(_task_runner_auto, '_reconcile_catalog_index', _gated)

    slug = shop['slug']

    async def writes_catalog_then_cuts_a_file(tid):
        r = await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': _full_catalog(mock_workspace.root, slug)},
        )
        assert r.status_code == 200, r.text
        # ...then, out of order, cuts a file it had indexed — the
        # reconcile has real work to do when the gate opens.
        r = await admin_client.delete(
            f'/api/workspace/file?path=stores/{slug}/returns.md&task_id={tid}'
        )
        assert r.status_code == 200, r.text

    tid = await _run(
        override_async_session,
        shop,
        admin_user,
        writes_catalog_then_cuts_a_file,
        install_fake_agent,
    )
    # The run reaches the reconcile and blocks in it: until that
    # finishes, the task must NOT be terminal.
    await asyncio.wait_for(entered.wait(), timeout=10)
    r = await admin_client.get(f'/api/tasks/{tid}')
    r.raise_for_status()
    assert r.json()['status'] == 'running', (
        f'task reported {r.json()["status"]} while its catalog '
        'reconcile was still in flight'
    )
    release.set()
    data = await wait_for_task(admin_client, tid, timeout=10)
    assert data['status'] == 'completed', data
    assert drift(mock_workspace.root, shop['slug']) == ([], [])


async def test_the_catalog_is_marked_before_the_run_reads_completed(
    admin_client,
    install_fake_agent,
    override_async_session,
    mock_workspace,
    catalog_schedule,
    shop,
    admin_user,
    monkeypatch,
):
    """Any reader that sees COMPLETED must see the marked catalog. The
    marking runs JUST BEFORE the COMPLETED status is written (inside
    the terminal-state writer) — observed here at the exact instant
    the status becomes visible (the task_update event), not after a
    sleep: a poller (the UI, the next night's staleness check) reads
    the moment the status flips, and a file the run edited after its
    catalog must not read as newer in that window.
    """
    from app.events import bus as bus_mod  # noqa: PLC0415 — test-local
    from app.task_states import TaskStatus  # noqa: PLC0415

    slug = shop['slug']
    root = mock_workspace.root

    async def edits_after_catalog(tid):
        await admin_client.put(
            f'/api/workspace/file?path=stores/{slug}/CATALOG.md&task_id={tid}',
            json={'content': _full_catalog(root, slug)},
        )
        await asyncio.sleep(0.05)
        r = await admin_client.post(
            f'/api/workspace/file/edit?path=stores/{slug}/ads.md&task_id={tid}',
            json={
                'old_string': 'Enough words to be real.',
                'new_string': 'Enough words, shortened.',
            },
        )
        assert r.status_code == 200, r.text

    observed = {}
    real_emit = bus_mod.event_bus.emit

    async def spy_emit(event, payload):
        if (
            event == 'task_update'
            and payload.get('status') == TaskStatus.COMPLETED
            and observed.get('tid') == payload.get('task_id')
        ):
            d = root / 'stores' / slug
            observed['catalog'] = (d / 'CATALOG.md').stat().st_mtime
            observed['newest'] = max(
                p.stat().st_mtime for p in d.iterdir() if p.name != 'CATALOG.md'
            )
        return await real_emit(event, payload)

    monkeypatch.setattr(bus_mod.event_bus, 'emit', spy_emit)

    tid = str(uuid.uuid4())
    observed['tid'] = tid
    await _run(
        override_async_session,
        shop,
        admin_user,
        edits_after_catalog,
        install_fake_agent,
        tid=tid,
    )
    data = await wait_for_task(admin_client, tid, timeout=15)
    assert data['status'] == 'completed'
    assert observed['catalog'] >= observed['newest'], (
        'the catalog was not marked when COMPLETED became visible'
    )
