"""A column the model stopped mapping must not break inserts after upgrade.

A fresh install of the release that added ``tasks.children_unreported``
got it from ``create_all`` as ``BOOLEAN NOT NULL`` with no default. Once
the model dropped the column, every task INSERT on such an install failed
with ``NOT NULL constraint failed`` — no task could be created after the
upgrade. The boot migration drops retired columns.
"""

import sqlite3

import pytest
from sqlalchemy import create_engine as sqlalchemy_create_engine
from sqlalchemy.orm import Session

import app.database as _database  # noqa: F401 — also registers all models
from app.models.base import Base
from app.models.task import Task

pytestmark = pytest.mark.unit

_ensure_added_columns = _database._ensure_added_columns  # noqa: SLF001


class _ConnShim:
    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def exec_driver_sql(self, sql, params=()):
        return self._connection.execute(sql, params)


def _legacy_db(path) -> None:
    """Today's schema plus ``children_unreported BOOLEAN NOT NULL`` and no
    default — the table a fresh install of that release created."""
    engine = sqlalchemy_create_engine(f'sqlite:///{path}')
    Base.metadata.create_all(engine)
    engine.dispose()
    con = sqlite3.connect(path)
    (create_sql,) = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks'"
    ).fetchone()
    legacy_sql = create_sql.replace(
        'PRIMARY KEY (id)',
        'children_unreported BOOLEAN NOT NULL, \n\tPRIMARY KEY (id)',
        1,
    )
    assert legacy_sql != create_sql
    con.execute('PRAGMA foreign_keys=OFF')
    con.execute('DROP TABLE tasks')
    con.execute(legacy_sql)
    con.commit()
    con.close()


def _columns(path, table: str) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {
            row[1]
            for row in con.execute(f'PRAGMA table_info({table})').fetchall()
        }
    finally:
        con.close()


def test_a_task_can_be_created_after_upgrading_a_legacy_table(tmp_path):
    db = tmp_path / 'legacy.db'
    _legacy_db(db)
    assert 'children_unreported' in _columns(db, 'tasks')

    con = sqlite3.connect(db)
    _ensure_added_columns(_ConnShim(con))
    _ensure_added_columns(_ConnShim(con))  # idempotent
    con.commit()
    con.close()

    engine = sqlalchemy_create_engine(f'sqlite:///{db}')
    try:
        with Session(engine) as session:
            session.add(
                Task(
                    id='t1',
                    created_by='u1',
                    title='after upgrade',
                    status='pending',
                )
            )
            session.commit()
    finally:
        engine.dispose()
    assert 'children_unreported' not in _columns(db, 'tasks')


def test_every_retired_column_is_unmapped():
    """A retired column the model still maps would be dropped under it."""
    for table, column in _database.RETIRED_COLUMNS:
        assert column not in Base.metadata.tables[table].columns
