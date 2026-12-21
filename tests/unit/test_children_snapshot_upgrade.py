"""Unit coverage for the children_snapshot ALTER + upgrade backfill."""

import sqlite3

from sqlalchemy import create_engine as sqlalchemy_create_engine
from sqlalchemy.orm import Session

import app.database as _database  # noqa: F401 — also registers all models
from app.models.base import Base
from app.models.task import Task
from app.subtask_results import children_fingerprint

_ensure_added_columns = _database._ensure_added_columns  # noqa: SLF001


class _ConnShim:
    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def exec_driver_sql(self, sql, params=()):
        return self._connection.execute(sql, params)


def _task(id_: str, status: str, **fields) -> Task:
    return Task(id=id_, created_by='u1', title=id_, status=status, **fields)


def test_upgrade_backfills_only_completed_parents(tmp_path):
    """A parent completed before the snapshot column existed was past
    its summary: backfill its sub-tasks' fingerprint so a later
    follow-up does not summarise them again. A parent still waiting on
    or running with its sub-tasks keeps NULL so an owed summary runs.
    """
    db = tmp_path / 'legacy.db'
    engine = sqlalchemy_create_engine(f'sqlite:///{db}')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([
            _task('parent-done', 'completed'),
            _task(
                'kid-done-ok',
                'completed',
                parent_task_id='parent-done',
                result='done',
            ),
            _task(
                'kid-done-fail',
                'failed',
                parent_task_id='parent-done',
                error='broke',
            ),
            _task('parent-wait', 'waiting'),
            _task(
                'kid-wait',
                'completed',
                parent_task_id='parent-wait',
                result='done',
            ),
            _task('parent-run', 'running'),
            _task(
                'kid-run',
                'completed',
                parent_task_id='parent-run',
                result='done',
            ),
            _task('parent-open', 'completed'),
            _task('kid-open', 'running', parent_task_id='parent-open'),
            _task('parent-alone', 'completed'),
        ])
        session.commit()
    engine.dispose()

    con = sqlite3.connect(db)
    con.execute('ALTER TABLE tasks DROP COLUMN children_snapshot')
    con.commit()

    _ensure_added_columns(_ConnShim(con))
    _ensure_added_columns(_ConnShim(con))  # idempotent

    got = dict(
        con.execute('SELECT id, children_snapshot FROM tasks').fetchall()
    )
    expected = children_fingerprint(
        con.execute(
            'SELECT id, status, title, result, error, created_at '
            "FROM tasks WHERE parent_task_id = 'parent-done'"
        ).fetchall()
    )
    assert got['parent-done'] == expected
    assert got['parent-wait'] is None
    assert got['parent-run'] is None
    assert got['parent-open'] is None
    assert got['parent-alone'] is None
    con.close()
