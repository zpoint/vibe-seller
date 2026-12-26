"""Upgrading records the approval of plans a schedule had approved.

A database from before ``tasks.plan_approved_at`` holds fires waiting to
run with their schedule's plan, and plans that still wait for a person.
Only the former may come out approved: an approved plan runs.
"""

import sqlite3

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import database as _database
from app.models.base import Base
from app.models.task import Task
from app.models.task_message import TaskMessage

pytestmark = pytest.mark.unit

_ensure_added_columns = _database._ensure_added_columns  # noqa: SLF001


class _ConnShim:
    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def exec_driver_sql(self, sql, params=()):
        return self._connection.execute(sql, params)


def _task(task_id, **fields) -> Task:
    return Task(**{
        'id': task_id,
        'created_by': 'u1',
        'title': task_id,
        'status': 'planned',
        'plan_mode': True,
        'plan': '## plan',
        'schedule_id': 'sched-1',
        'plan_version': 2,
        **fields,
    })


def test_only_plans_a_schedule_approved_come_out_approved(tmp_path):
    db = tmp_path / 'legacy.db'
    engine = create_engine(f'sqlite:///{db}')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([
            _task('fire'),
            # The user asked this fire for changes: a revision.
            _task('revised'),
            TaskMessage(task_id='revised', seq=1, role='user', content='no'),
            # Planned for itself, never copied from a schedule.
            _task('self', plan_version=None),
            _task('adhoc', schedule_id=None, plan_version=None),
            _task('planner', is_plan_only=True),
        ])
        session.commit()
    engine.dispose()
    con = sqlite3.connect(db)
    con.execute('ALTER TABLE tasks DROP COLUMN plan_approved_at')

    def approved():
        rows = con.execute(
            'SELECT id FROM tasks WHERE plan_approved_at IS NOT NULL'
        )
        return {row[0] for row in rows}

    _ensure_added_columns(_ConnShim(con))
    assert approved() == {'fire'}

    # A later boot never approves a plan that has since come to wait.
    con.execute("UPDATE tasks SET plan_approved_at = NULL WHERE id = 'fire'")
    _ensure_added_columns(_ConnShim(con))
    assert approved() == set()
    con.close()
