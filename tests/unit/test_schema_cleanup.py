"""Upgrading a database from any older version drops what this one
no longer has — and keeps every row and every kept value.

The old shape is built the way an older release left it: the current
tables plus every retired column (``skip_reflection`` NOT NULL, exactly
as the old ALTER added it), the three retired step/screenshot/log
tables, and an index on a retired column. Then the real boot path
(``upgrade_schema``) runs, twice.
"""

import sqlite3

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from app import schema_cleanup
from app.database import upgrade_schema
from app.email import db as email_db
from app.models.base import Base
from app.models.browser_session import BrowserSession
from app.models.email_account import EmailAccount
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.store_email_link import StoreEmailLink
from app.models.task import Task
from app.models.user import User

pytestmark = pytest.mark.unit

_LEGACY_COLUMNS = (
    ('tasks', 'template_id', 'VARCHAR'),
    ('tasks', 'assigned_to', 'VARCHAR'),
    ('tasks', 'input_data', 'TEXT'),
    ('tasks', 'skip_reflection', 'BOOLEAN NOT NULL DEFAULT 0'),
    ('schedules', 'skip_reflection', 'BOOLEAN NOT NULL DEFAULT 0'),
    ('browser_sessions', 'proxy_pid', 'INTEGER'),
    ('browser_sessions', 'current_url', 'VARCHAR'),
    ('store_email_links', 'watermark_date', 'VARCHAR'),
    ('store_email_links', 'last_polled_at', 'VARCHAR'),
    ('store_email_links', 'seen_message_ids', 'TEXT'),
)

_LEGACY_TABLES = (
    'CREATE TABLE task_steps (id VARCHAR PRIMARY KEY, task_id VARCHAR '
    'NOT NULL REFERENCES tasks(id), step_index INTEGER NOT NULL, '
    'name VARCHAR NOT NULL, action_type VARCHAR NOT NULL, '
    'status VARCHAR NOT NULL, screenshot_id VARCHAR)',
    'CREATE TABLE screenshots (id VARCHAR PRIMARY KEY, task_id VARCHAR '
    'NOT NULL REFERENCES tasks(id), file_path VARCHAR NOT NULL)',
    'CREATE TABLE task_logs (id VARCHAR PRIMARY KEY, task_id VARCHAR '
    'NOT NULL REFERENCES tasks(id), log_type VARCHAR NOT NULL, '
    'content TEXT NOT NULL)',
)


def _old_db(path, *, unique_proxy_pid=False):
    """A database as an older release left it, with data in it."""
    engine = create_engine(f'sqlite:///{path}')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(User(id='u1', username='owner', password_hash='x'))
        db.add(Store(id='s1', name='acme', slug='acme'))
        db.add(
            EmailAccount(
                id='a1',
                email='ops@example.com',
                encrypted_password='x',
                imap_host='imap.example.com',
                created_by='u1',
            )
        )
        db.flush()
        db.add(
            Task(
                id='t1',
                store_id='s1',
                created_by='u1',
                title='old task',
                description='look at sales',
                status='completed',
                result='all good',
            )
        )
        db.add(
            Schedule(
                id='sc1',
                title='weekly',
                description='review',
                schedule_type='days',
                schedule_time='09:00',
                plan_mode=True,
                plan_status='stale',
                plan='an old plan',
                created_by='u1',
            )
        )
        db.add(
            BrowserSession(
                id='b1', store_id='s1', status='idle', proxy_port=9301
            )
        )
        db.add(StoreEmailLink(id='l1', store_id='s1', email_account_id='a1'))
        db.commit()
    engine.dispose()

    con = sqlite3.connect(path)
    for table, column, sqltype in _LEGACY_COLUMNS:
        con.execute(f'ALTER TABLE {table} ADD COLUMN {column} {sqltype}')
    if unique_proxy_pid:
        # A shape SQLite cannot DROP COLUMN from: the table is rebuilt.
        con.executescript("""
            ALTER TABLE browser_sessions RENAME TO _old_sessions;
            CREATE TABLE browser_sessions (id VARCHAR PRIMARY KEY,
                store_id VARCHAR NOT NULL UNIQUE REFERENCES stores(id),
                cdp_port INTEGER, proxy_port INTEGER,
                proxy_pid INTEGER UNIQUE, chrome_pid INTEGER,
                status VARCHAR NOT NULL, current_platform VARCHAR,
                current_country VARCHAR, current_url VARCHAR,
                active_tab_count INTEGER, started_at VARCHAR,
                updated_at VARCHAR);
            INSERT INTO browser_sessions SELECT id, store_id, cdp_port,
                proxy_port, proxy_pid, chrome_pid, status,
                current_platform, current_country, current_url,
                active_tab_count, started_at, updated_at
              FROM _old_sessions;
            DROP TABLE _old_sessions;
        """)
    con.execute('CREATE INDEX ix_tasks_template_id ON tasks(template_id)')
    for ddl in _LEGACY_TABLES:
        con.execute(ddl)
    con.executescript("""
        UPDATE tasks SET template_id = 'tpl', assigned_to = 'u1',
            input_data = '{"a": 1}', skip_reflection = 1;
        UPDATE schedules SET skip_reflection = 1;
        UPDATE browser_sessions SET proxy_pid = 4242,
            current_url = 'https://example.com';
        UPDATE store_email_links SET watermark_date = '2026-01-05T00:00:00',
            last_polled_at = '2026-01-05T01:00:00',
            seen_message_ids = '["<m1@x>"]';
        INSERT INTO task_steps (id, task_id, step_index, name,
            action_type, status)
          VALUES ('st1', 't1', 0, 'open page', 'navigate', 'completed');
        INSERT INTO screenshots (id, task_id, file_path)
          VALUES ('sh1', 't1', '/tmp/x.png');
        INSERT INTO task_logs (id, task_id, log_type, content)
          VALUES ('lg1', 't1', 'info', 'hello');
    """)
    con.commit()
    con.close()


async def _boot(path, root):
    engine = create_async_engine(f'sqlite+aiosqlite:///{path}')
    try:
        await upgrade_schema(engine, root)
    finally:
        await engine.dispose()


def _schema(path) -> dict[str, set[str]]:
    con = sqlite3.connect(path)
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        ]
        return {
            t: {r[1] for r in con.execute(f'PRAGMA table_info({t})')}
            for t in tables
        }
    finally:
        con.close()


def _row(path, sql):
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchone()
    finally:
        con.close()


@pytest.fixture
def email_dir(tmp_path, monkeypatch):
    d = tmp_path / 'email_dbs'
    monkeypatch.setattr(email_db, 'EMAIL_DBS_DIR', d)
    return d


@pytest.mark.parametrize('unique_proxy_pid', [False, True])
async def test_old_database_upgrades_and_keeps_its_data(
    tmp_path, email_dir, unique_proxy_pid
):
    path = tmp_path / 'vibe_seller.db'
    _old_db(path, unique_proxy_pid=unique_proxy_pid)

    await _boot(path, tmp_path)

    schema = _schema(path)
    for table in schema_cleanup.DROPPED_TABLES:
        assert table not in schema
    for table, column in schema_cleanup.DROPPED_COLUMNS:
        assert column not in schema[table], (table, column)
    # The schema is exactly the model's: nothing retired is left behind.
    for table in Base.metadata.sorted_tables:
        assert schema[table.name] == {c.name for c in table.columns}

    assert _row(
        path, 'SELECT title, description, status, result FROM tasks'
    ) == ('old task', 'look at sales', 'completed', 'all good')
    # A legacy 'stale' plan is the current "no approved plan" state.
    assert _row(path, 'SELECT plan_status, plan FROM schedules') == (
        'none',
        'an old plan',
    )
    assert _row(
        path, 'SELECT store_id, status, proxy_port FROM browser_sessions'
    ) == ('s1', 'idle', 9301)
    assert _row(
        path, 'SELECT store_id, email_account_id FROM store_email_links'
    ) == ('s1', 'a1')

    # The old link watermark seeded the mailbox's own sync state.
    state = email_db.get_sync_state('a1', 'INBOX')
    assert state['watermark_date'] == '2026-01-05T00:00:00'
    assert state['seen_message_ids'] == ['<m1@x>']

    # Inserts that do not name a retired NOT NULL column work again.
    engine = create_engine(f'sqlite:///{path}')
    with Session(engine) as db:
        db.add(Task(id='t2', created_by='u1', title='new'))
        db.commit()
    engine.dispose()

    # A second boot changes nothing.
    before = _schema(path)
    await _boot(path, tmp_path)
    assert _schema(path) == before
    assert _row(path, 'SELECT count(*) FROM tasks') == (2,)


async def test_a_mailbox_that_already_synced_keeps_its_state(
    tmp_path, email_dir
):
    path = tmp_path / 'vibe_seller.db'
    _old_db(path)
    email_db.init_email_db('a1')
    email_db.update_sync_state(
        'a1', 'INBOX', watermark_date='2026-02-01T00:00:00'
    )

    await _boot(path, tmp_path)

    state = email_db.get_sync_state('a1', 'INBOX')
    assert state['watermark_date'] == '2026-02-01T00:00:00'


async def test_a_fresh_database_boots_unchanged(tmp_path, email_dir):
    path = tmp_path / 'vibe_seller.db'
    await _boot(path, tmp_path)
    first = _schema(path)
    await _boot(path, tmp_path)
    assert _schema(path) == first
    assert not email_dir.exists() or not any(email_dir.iterdir())


async def test_a_broken_mailbox_db_does_not_stop_the_boot(tmp_path, email_dir):
    """One corrupt mailbox DB is logged and skipped; the others are
    seeded and the retired columns still go."""
    path = tmp_path / 'vibe_seller.db'
    _old_db(path)
    con = sqlite3.connect(path)
    con.executescript("""
        INSERT INTO email_accounts (id, email, encrypted_password,
            imap_host, imap_port, use_ssl, smtp_use_tls, allow_send,
            created_by, created_at, updated_at)
          VALUES ('a2', 'two@example.com', 'x', 'imap.example.com', 993,
            1, 1, 1, 'u1', 'x', 'x');
        INSERT INTO store_email_links (id, store_id, email_account_id,
            watermark_date, created_at)
          VALUES ('l2', 's1', 'a2', '2026-01-07T00:00:00', 'x');
    """)
    con.commit()
    con.close()
    email_dir.mkdir(parents=True, exist_ok=True)
    (email_dir / 'email_a1.db').write_bytes(b'this is not a database' * 64)

    await _boot(path, tmp_path)

    assert email_db.get_sync_state('a2', 'INBOX')['watermark_date'] == (
        '2026-01-07T00:00:00'
    )
    for column in ('watermark_date', 'last_polled_at', 'seen_message_ids'):
        assert column not in _schema(path)['store_email_links']


async def test_the_retired_screenshots_folder_is_removed(tmp_path, email_dir):
    path = tmp_path / 'vibe_seller.db'
    shots = tmp_path / 'data' / 'screenshots'
    shots.mkdir(parents=True)
    (shots / 'step.png').write_bytes(b'png')

    await _boot(path, tmp_path)
    assert not shots.exists()
    # Already gone: the next boot is a no-op.
    await _boot(path, tmp_path)
    assert not shots.exists()
