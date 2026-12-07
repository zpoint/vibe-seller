"""Remove the tables and columns earlier versions stored and this one
does not.

``create_all`` only ever adds, so a database written by an older version
keeps every table and column a later version stopped using. Some of them
are harmful, not just dead: a retired NOT NULL column with no default
(``skip_reflection``) fails every insert that does not name it. Each boot
drops what is listed here, so any older database ends up with exactly
the current schema. Idempotent: a missing table or column is skipped.

The one piece of dropped data that is still worth something is carried
over first: the per-link email watermark the first releases kept on
``store_email_links`` seeds the mailbox's own ``sync_state`` (see
:func:`seed_email_sync_state`) before those columns go. The retired
``data/screenshots/`` folder goes too (:func:`remove_screenshots_dir`).
"""

import json
import logging
from pathlib import Path
import shutil

from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import CreateTable

from app.email.db import get_sync_state, init_email_db, update_sync_state
from app.models.base import Base

logger = logging.getLogger(__name__)

# Tables nothing reads or writes any more.
DROPPED_TABLES = ('task_steps', 'screenshots', 'task_logs')

# (table, column) pairs no longer on the model.
DROPPED_COLUMNS: tuple[tuple[str, str], ...] = (
    ('tasks', 'template_id'),
    ('tasks', 'assigned_to'),
    ('tasks', 'input_data'),
    ('tasks', 'skip_reflection'),
    ('schedules', 'skip_reflection'),
    ('browser_sessions', 'proxy_pid'),
    ('browser_sessions', 'current_url'),
    ('store_email_links', 'watermark_date'),
    ('store_email_links', 'last_polled_at'),
    ('store_email_links', 'seen_message_ids'),
)

_LEGACY_LINK_COLUMNS = ('watermark_date', 'seen_message_ids')


def _columns(conn, table: str) -> set[str]:
    return {
        row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info({table})')
    }


def read_legacy_email_watermarks(conn) -> dict[str, dict]:
    """Per email account: the oldest link watermark and every seen id.

    Empty once the link columns are gone. Only accounts that still
    exist and have a watermark are returned — the same rule the
    per-sync seeding it replaces applied.
    """
    if not set(_LEGACY_LINK_COLUMNS) <= _columns(conn, 'store_email_links'):
        return {}
    rows = conn.exec_driver_sql(
        'SELECT l.email_account_id, l.watermark_date, l.seen_message_ids '
        'FROM store_email_links l '
        'JOIN email_accounts a ON a.id = l.email_account_id'
    ).fetchall()
    out: dict[str, dict] = {}
    for account_id, watermark, seen_raw in rows:
        entry = out.setdefault(account_id, {'watermark': None, 'seen': set()})
        if watermark and (
            entry['watermark'] is None or watermark < entry['watermark']
        ):
            entry['watermark'] = watermark
        if seen_raw:
            try:
                entry['seen'].update(json.loads(seen_raw))
            except (json.JSONDecodeError, TypeError):
                pass
    return {
        account_id: {'watermark': e['watermark'], 'seen': sorted(e['seen'])}
        for account_id, e in out.items()
        if e['watermark']
    }


def seed_email_sync_state(legacy: dict[str, dict]) -> int:
    """Seed each mailbox's INBOX ``sync_state`` from its old watermark.

    Only a mailbox whose own ``sync_state`` has no INBOX row yet is
    seeded — one that already synced keeps its state. Synchronous file
    I/O on the per-account databases: call it off the event loop.
    Returns how many mailboxes were seeded.
    """
    seeded = 0
    for account_id, entry in legacy.items():
        # One broken mailbox DB (corrupt, locked) must not stop the boot:
        # it could not be seeded anyway, and its sync starts fresh.
        try:
            init_email_db(account_id)
            if get_sync_state(account_id, 'INBOX'):
                continue
            update_sync_state(
                account_id,
                'INBOX',
                watermark_date=entry['watermark'],
                seen_message_ids=entry['seen'],
            )
        except Exception:
            logger.exception(
                'Could not seed email sync state for mailbox %s', account_id
            )
            continue
        seeded += 1
    if seeded:
        logger.info('Seeded email sync state for %d mailbox(es)', seeded)
    return seeded


def remove_screenshots_dir(home: Path) -> None:
    """Delete the retired ``data/screenshots/`` folder, if it is there.

    Nothing has written or served it since the screenshot table went.
    Synchronous file I/O: call it off the event loop. A folder that
    cannot be removed is logged and left; it never stops the boot.
    """
    folder = home / 'data' / 'screenshots'
    if not folder.exists():
        return
    try:
        shutil.rmtree(folder)
        logger.info('Removed the retired screenshots folder')
    except OSError:
        logger.exception('Could not remove %s', folder)


def drop_legacy_schema(conn) -> None:
    """Drop every listed table and column that is still present.

    Call only after :func:`seed_email_sync_state` has run for this
    database — it reads columns this drops.
    """
    for table in DROPPED_TABLES:
        conn.exec_driver_sql(f'DROP TABLE IF EXISTS {table}')
    by_table: dict[str, list[str]] = {}
    for table, column in DROPPED_COLUMNS:
        by_table.setdefault(table, []).append(column)
    for table, columns in by_table.items():
        present = [c for c in columns if c in _columns(conn, table)]
        if present:
            _drop_columns(conn, table, present)
    # A review schedule whose prompt changed while no planner could
    # start was parked as ``stale``; ``none`` is the same state (no
    # approved plan, it cannot fire, re-plan) under the current name.
    conn.exec_driver_sql(
        "UPDATE schedules SET plan_status = 'none' WHERE plan_status = 'stale'"
    )


def _drop_columns(conn, table: str, columns: list[str]) -> None:
    """``ALTER TABLE DROP COLUMN`` each one, rebuilding if SQLite refuses.

    SQLite refuses to drop an indexed column, so an index naming one is
    dropped first (the current model declares none on these columns).
    It also refuses for UNIQUE / PRIMARY KEY / foreign-key / CHECK uses
    and on SQLite before 3.35; then the table is rebuilt from the model.
    """
    for name in _indexes_on(conn, table, set(columns)):
        conn.exec_driver_sql(f'DROP INDEX IF EXISTS "{name}"')
    try:
        for column in columns:
            conn.exec_driver_sql(f'ALTER TABLE {table} DROP COLUMN {column}')
    except OperationalError as exc:
        logger.info(
            'DROP COLUMN refused on %s (%s); rebuilding the table',
            table,
            exc.orig,
        )
        _rebuild_from_model(conn, table)


def _indexes_on(conn, table: str, columns: set[str]) -> list[str]:
    """Explicit (non-automatic) indexes of *table* that use any column."""
    names = []
    for row in conn.exec_driver_sql(f'PRAGMA index_list({table})'):
        name, origin = row[1], row[3]
        if origin != 'c':  # 'u' / 'pk': part of a constraint, not ours
            continue
        used = {
            info[2]
            for info in conn.exec_driver_sql(f'PRAGMA index_info("{name}")')
        }
        if used & columns:
            names.append(name)
    return names


def _rebuild_from_model(conn, table: str) -> None:
    """Recreate *table* as the model declares it, keeping every row.

    The standard SQLite rebuild: create the new shape under a temporary
    name, copy the columns both shapes share, swap the tables, then
    recreate the model's indexes. Foreign keys are not enforced on these
    connections, so rows in other tables that reference this one are
    untouched (their REFERENCES clause names the table, which keeps its
    name).
    """
    model = Base.metadata.tables[table]
    tmp = f'_rebuild_{table}'
    ddl = str(CreateTable(model).compile(dialect=conn.dialect)).strip()
    prefix = f'CREATE TABLE {table} '
    assert ddl.startswith(prefix), ddl[:80]
    conn.exec_driver_sql(f'DROP TABLE IF EXISTS {tmp}')
    conn.exec_driver_sql(f'CREATE TABLE {tmp} ' + ddl[len(prefix) :])
    kept = [c.name for c in model.columns if c.name in _columns(conn, table)]
    cols = ', '.join(kept)
    conn.exec_driver_sql(
        f'INSERT INTO {tmp} ({cols}) SELECT {cols} FROM {table}'
    )
    conn.exec_driver_sql(f'DROP TABLE {table}')
    conn.exec_driver_sql(f'ALTER TABLE {tmp} RENAME TO {table}')
    for index in model.indexes:
        index.create(conn, checkfirst=True)
