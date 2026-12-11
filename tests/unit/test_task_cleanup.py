"""Tests for the daily task cleanup job (app/scheduler/task_cleanup.py)."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import time
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import app.database as _db
from app.models.app_settings import AppSettings
from app.models.base import Base
from app.models.store import Store
from app.models.task import Task
from app.models.user import User
import app.scheduler.run_data_cleanup as _run_data
import app.scheduler.task_cleanup as _cleanup
import app.task_delete as _task_delete
from app.workspace.claude_memory_cleanup import sanitize_path
import app.workspace.task_transcripts as _transcripts

pytestmark = pytest.mark.unit


class _StubAgentManager:
    async def stop(self, task_id: str) -> bool:
        return True


@pytest_asyncio.fixture
async def cleanup_env(tmp_path, monkeypatch):
    """In-memory DB + temp tasks dir + stubbed agent manager."""
    engine = create_async_engine(
        'sqlite+aiosqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    monkeypatch.setattr(_db, 'async_session', maker)
    monkeypatch.setattr(_cleanup, 'async_session', maker)
    monkeypatch.setattr(_task_delete, 'agent_manager', _StubAgentManager())
    monkeypatch.setattr(_task_delete, 'VIBE_SELLER_DIR', tmp_path)
    monkeypatch.setattr(_cleanup, 'VIBE_SELLER_DIR', tmp_path)
    monkeypatch.setattr(_run_data, 'VIBE_SELLER_DIR', tmp_path)
    monkeypatch.setattr(_run_data, 'DOWNLOADS_DIR', tmp_path / 'downloads')
    monkeypatch.setattr(_transcripts, 'VIBE_SELLER_DIR', tmp_path)
    monkeypatch.setattr(
        _transcripts, 'claude_config_dirs', lambda: {tmp_path / 'claude'}
    )
    yield maker, tmp_path


async def _seed_user_and_store(maker) -> tuple[str, str]:
    """Create a parent user + store row so tasks satisfy FK constraints."""
    user_id = str(uuid.uuid4())
    store_id = str(uuid.uuid4())
    async with maker() as db:
        db.add(
            User(
                id=user_id,
                username='u',
                email='u@e.com',
                password_hash='x',
                role='admin',
                is_active=True,
                created_at=datetime.now(UTC).isoformat(),
            )
        )
        db.add(
            Store(
                id=store_id,
                name='S',
                browser_backend='chrome',
                browser_config='{}',
                created_at=datetime.now(UTC).isoformat(),
                updated_at=datetime.now(UTC).isoformat(),
            )
        )
        await db.commit()
    return user_id, store_id


async def _seed_task(
    maker,
    *,
    status: str,
    days_ago: int,
    user_id,
    store_id,
    parent_task_id: str | None = None,
    is_plan_only: bool = False,
) -> str:
    tid = str(uuid.uuid4())
    ts = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    async with maker() as db:
        db.add(
            Task(
                id=tid,
                title=f't-{status}-{days_ago}d',
                store_id=store_id,
                parent_task_id=parent_task_id,
                created_by=user_id,
                status=status,
                is_plan_only=is_plan_only,
                created_at=ts,
                updated_at=ts,
            )
        )
        await db.commit()
    return tid


async def _set_retention(maker, days: int) -> None:
    async with maker() as db:
        existing = await db.get(AppSettings, _cleanup.TASK_RETENTION_KEY)
        if existing:
            existing.value = str(days)
        else:
            db.add(
                AppSettings(key=_cleanup.TASK_RETENTION_KEY, value=str(days))
            )
        await db.commit()


@pytest.mark.asyncio
async def test_deletes_old_terminal_tasks(cleanup_env):
    """Completed/failed tasks older than retention go away."""
    maker, _ = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)

    old_done = await _seed_task(
        maker,
        status='completed',
        days_ago=45,
        user_id=user_id,
        store_id=store_id,
    )
    old_failed = await _seed_task(
        maker, status='failed', days_ago=60, user_id=user_id, store_id=store_id
    )
    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 2
    async with maker() as db:
        remaining = (await db.execute(select(Task.id))).scalars().all()
    assert old_done not in remaining
    assert old_failed not in remaining


@pytest.mark.asyncio
async def test_preserves_recent_and_active_tasks(cleanup_env):
    """Recent terminal tasks and active tasks are untouched."""
    maker, _ = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)

    recent = await _seed_task(
        maker,
        status='completed',
        days_ago=2,
        user_id=user_id,
        store_id=store_id,
    )
    running_old = await _seed_task(
        maker,
        status='running',
        days_ago=120,
        user_id=user_id,
        store_id=store_id,
    )
    pending_old = await _seed_task(
        maker,
        status='pending',
        days_ago=120,
        user_id=user_id,
        store_id=store_id,
    )

    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 0
    async with maker() as db:
        remaining = set((await db.execute(select(Task.id))).scalars().all())
    assert {recent, running_old, pending_old}.issubset(remaining)


@pytest.mark.asyncio
async def test_retention_zero_disables_cleanup(cleanup_env):
    """Setting retention to 0 keeps everything."""
    maker, _ = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 0)

    await _seed_task(
        maker,
        status='completed',
        days_ago=999,
        user_id=user_id,
        store_id=store_id,
    )
    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 0


@pytest.mark.asyncio
async def test_default_retention_when_setting_missing(cleanup_env):
    """No DB row → falls back to 30-day default and trims accordingly."""
    maker, _ = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    # No _set_retention call.

    await _seed_task(
        maker,
        status='completed',
        days_ago=45,
        user_id=user_id,
        store_id=store_id,
    )
    await _seed_task(
        maker,
        status='completed',
        days_ago=10,
        user_id=user_id,
        store_id=store_id,
    )
    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 1


@pytest.mark.asyncio
async def test_skips_is_plan_only(cleanup_env):
    """Frozen plan-only tasks (Schedule plan authors) are kept."""
    maker, _ = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)

    plan_author = await _seed_task(
        maker,
        status='completed',
        days_ago=120,
        user_id=user_id,
        store_id=store_id,
        is_plan_only=True,
    )
    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 0
    async with maker() as db:
        assert await db.get(Task, plan_author) is not None


@pytest.mark.asyncio
async def test_skips_parents_only_cleans_leaves(cleanup_env):
    """Cleanup leaves parent rows intact and only removes leaves."""
    maker, _ = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)

    parent = await _seed_task(
        maker,
        status='completed',
        days_ago=60,
        user_id=user_id,
        store_id=store_id,
    )
    leaf = await _seed_task(
        maker,
        status='completed',
        days_ago=60,
        user_id=user_id,
        store_id=store_id,
        parent_task_id=parent,
    )

    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 1
    async with maker() as db:
        # Parent stays (still referenced); leaf is gone.
        assert await db.get(Task, parent) is not None
        assert await db.get(Task, leaf) is None


@pytest.mark.asyncio
async def test_workspace_dir_cleaned(cleanup_env):
    """Workspace dir on disk is removed alongside the row."""
    maker, tmp_path = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)

    tid = await _seed_task(
        maker,
        status='completed',
        days_ago=45,
        user_id=user_id,
        store_id=store_id,
    )
    task_dir = tmp_path / 'tasks' / tid
    task_dir.mkdir(parents=True)
    (task_dir / 'note.md').write_text('keep-or-not', encoding='utf-8')
    assert task_dir.exists()

    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 1
    assert not task_dir.exists()


# ── the orphan-folder sweep ─────────────────────────────────────────


def _age(path, days: float) -> None:
    when = time.time() - days * 86400
    os.utime(path, (when, when))


def _age_tree(path, days: float) -> None:
    """Age a folder and everything in it, symlinks as links."""
    when = time.time() - days * 86400
    _age(path, days)
    stack = [path]
    while stack:
        d = stack.pop()
        for child in d.iterdir():
            try:
                os.utime(child, (when, when), follow_symlinks=False)
            except (OSError, NotImplementedError):
                pass
            if child.is_dir() and not child.is_symlink():
                stack.append(child)


async def _orphan(tmp_path, name='orphan', days_old=45.0) -> Path:
    d = tmp_path / 'tasks' / name
    d.mkdir(parents=True)
    (d / 'note.md').write_text('left behind', encoding='utf-8')
    _age(d, days_old)
    _age(d / 'note.md', days_old)
    return d


@pytest.mark.asyncio
async def test_an_old_orphan_folder_is_deleted(cleanup_env):
    """A task dir no row owns, older than retention, goes away."""
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    orphan = await _orphan(tmp_path)
    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 0  # no DB rows involved
    assert not orphan.exists()


@pytest.mark.asyncio
async def test_a_recent_orphan_folder_is_kept(cleanup_env):
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    orphan = await _orphan(tmp_path, days_old=2)
    await _cleanup.cleanup_old_tasks()
    assert orphan.exists()


@pytest.mark.asyncio
async def test_an_old_folder_with_one_recent_file_is_kept(cleanup_env):
    """The sweep judges the NEWEST mtime in the tree, not the folder's
    own (a file written later inside a subfolder, with the folder
    re-dated, still keeps it)."""
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    orphan = await _orphan(tmp_path, days_old=45)
    deep = orphan / 'scratch'
    deep.mkdir()
    (deep / 'fresh.log').write_text('written later', encoding='utf-8')
    _age(orphan, 45)  # the folder itself looks old again
    await _cleanup.cleanup_old_tasks()
    assert orphan.exists()


@pytest.mark.asyncio
async def test_a_folder_with_a_task_row_is_untouched(cleanup_env):
    """The orphan rule never applies to a folder the DB owns, however
    old — the DB-driven half decides those."""
    maker, tmp_path = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)
    # A RUNNING task (never DB-deleted) with an old folder.
    tid = await _seed_task(
        maker,
        status='running',
        days_ago=120,
        user_id=user_id,
        store_id=store_id,
    )
    task_dir = tmp_path / 'tasks' / tid
    task_dir.mkdir(parents=True)
    (task_dir / 'note.md').write_text('live', encoding='utf-8')
    _age_tree(task_dir, 120)
    await _cleanup.cleanup_old_tasks()
    assert task_dir.exists()


@pytest.mark.asyncio
async def test_retention_zero_touches_nothing_even_orphans(cleanup_env):
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 0)
    orphan = await _orphan(tmp_path, days_old=999)
    deleted = await _cleanup.cleanup_old_tasks()
    assert deleted == 0
    assert orphan.exists()


@pytest.mark.asyncio
async def test_a_folder_with_shared_links_is_removed_targets_survive(
    cleanup_env,
):
    """remove_task_workspace clears the links first, so the sweep can
    never descend into shared knowledge/stores."""
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    knowledge = tmp_path / 'knowledge'
    stores = tmp_path / 'stores'
    knowledge.mkdir()
    stores.mkdir()
    (knowledge / 'K.md').write_text('shared knowledge', encoding='utf-8')
    (stores / 'S.md').write_text('shared store notes', encoding='utf-8')
    orphan = tmp_path / 'tasks' / 'orphan'
    orphan.mkdir(parents=True)
    (orphan / 'note.md').write_text('left behind', encoding='utf-8')
    (orphan / 'knowledge').symlink_to(knowledge)
    (orphan / 'stores').symlink_to(stores)
    _age_tree(orphan, 45)
    await _cleanup.cleanup_old_tasks()
    assert not orphan.exists()
    assert (knowledge / 'K.md').read_text(
        encoding='utf-8'
    ) == 'shared knowledge'
    assert (stores / 'S.md').read_text(encoding='utf-8') == 'shared store notes'


# ── the boot catch-up ───────────────────────────────────────────────


async def _last_run(maker) -> str | None:
    async with maker() as db:
        row = await db.get(AppSettings, _cleanup.LAST_RUN_KEY)
        return row.value if row else None


@pytest.mark.asyncio
async def test_a_cleanup_run_records_the_last_run_time(cleanup_env):
    """The 03:30 run (any run) updates the record the boot catch-up
    reads."""
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    assert await _last_run(maker) is None
    await _cleanup.cleanup_old_tasks()
    stamp = await _last_run(maker)
    assert stamp
    assert (
        abs((datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds())
        < 60
    )


@pytest.mark.asyncio
async def test_boot_with_no_record_runs_the_cleanup(cleanup_env):
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    orphan = await _orphan(tmp_path)
    assert await _cleanup.catchup_if_stale() is True
    assert not orphan.exists()
    assert await _last_run(maker)


@pytest.mark.asyncio
async def test_boot_with_a_recent_run_does_nothing(cleanup_env):
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    orphan = await _orphan(tmp_path)
    async with maker() as db:
        db.add(
            AppSettings(
                key=_cleanup.LAST_RUN_KEY,
                value=(datetime.now(UTC) - timedelta(hours=2)).isoformat(),
            )
        )
        await db.commit()
    assert await _cleanup.catchup_if_stale() is False
    assert orphan.exists()  # the run was not made up


@pytest.mark.asyncio
async def test_boot_after_a_stale_record_runs_the_cleanup(cleanup_env):
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)
    async with maker() as db:
        db.add(
            AppSettings(
                key=_cleanup.LAST_RUN_KEY,
                value=(datetime.now(UTC) - timedelta(hours=30)).isoformat(),
            )
        )
        await db.commit()
    assert await _cleanup.catchup_if_stale() is True


@pytest.mark.asyncio
async def test_boot_catchup_never_raises(cleanup_env):
    """The background task swallows a failure so boot stays clean."""
    maker, tmp_path = cleanup_env
    await _set_retention(maker, 30)

    async def _boom():
        raise RuntimeError('db went away')

    monkeypatch_fn = _cleanup.cleanup_old_tasks
    _cleanup.cleanup_old_tasks = _boom
    try:
        await _cleanup.boot_catchup(delay_s=0)
    finally:
        _cleanup.cleanup_old_tasks = monkeypatch_fn


def _aged_file(path: Path, age_days: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('x', encoding='utf-8')
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('retention', 'deleted_age', 'kept_age'),
    [
        (30, 31, 29),  # the task setting
        (365, 181, 179),  # capped at 180
        (0, 181, 179),  # tasks kept forever; run data still 180
    ],
)
async def test_run_data_follows_the_task_setting_capped_at_180(
    cleanup_env, retention, deleted_age, kept_age
):
    maker, root = cleanup_env
    await _set_retention(maker, retention)
    store = root / 'store-data' / 'acme'
    gone = _aged_file(store / 'reports' / 'old.csv', deleted_age)
    kept = _aged_file(store / 'reports' / 'recent.csv', kept_age)

    await _cleanup.cleanup_old_tasks()

    assert not gone.exists()
    assert kept.exists()


@pytest.mark.asyncio
async def test_a_deleted_task_takes_its_transcripts_along(cleanup_env):
    maker, root = cleanup_env
    user_id, store_id = await _seed_user_and_store(maker)
    await _set_retention(maker, 30)
    old = await _seed_task(
        maker,
        status='completed',
        days_ago=45,
        user_id=user_id,
        store_id=store_id,
    )
    (root / 'tasks' / old).mkdir(parents=True)
    project = (
        root / 'claude' / 'projects' / sanitize_path(str(root / 'tasks' / old))
    )
    project.mkdir(parents=True)
    (project / 'session.jsonl').write_text('{}', encoding='utf-8')

    assert await _cleanup.cleanup_old_tasks() == 1

    assert not project.exists()


@pytest.mark.asyncio
async def test_transcripts_left_by_deleted_tasks_are_swept(cleanup_env):
    """Before this release a deleted task's transcripts stayed forever."""
    maker, root = cleanup_env
    await _set_retention(maker, 0)
    gone = str(uuid.uuid4())
    project = (
        root / 'claude' / 'projects' / sanitize_path(str(root / 'tasks' / gone))
    )
    project.mkdir(parents=True)
    os.utime(project, (0, 0))

    await _cleanup.cleanup_old_tasks()

    assert not project.exists()
