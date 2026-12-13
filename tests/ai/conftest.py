"""Preconditions the AI-integration suite drives in-process.

``tests/conftest.py`` forces a throwaway runtime home for every
non-e2e run, so the SQLite under it starts empty. These tests drive
the in-process agent machinery — ``AgentSession`` directly and via
``agent_manager`` — without the server whose startup and task
pipeline would normally stand up two things first:

1. the database SCHEMA (``init_db`` at boot), and
2. the TASK ROW for every session they start (the orchestrator
   creates it before launching; ``_persist_session_id`` stops an
   agent whose row is missing).

The first dispatch of the ai-integration workflow (the suite had
never actually run before its CLI was installed) failed every
``test_claude_backend`` case on ``no such table: tasks``; with a
schema but no rows, the sessions were stopped at their init event
instead. Both preconditions belong to the tests, not to product
code: a real boot always has them, so guarding the launch path
would be defensive code for a state production never sees. The
fixtures therefore reproduce exactly what a boot and the task
pipeline do; both are idempotent.
"""

import pytest

from app.ai.claude_backend import AgentSession
from app.database import async_session, init_db
from app.models.task import Task
from app.models.user import User

pytestmark = pytest.mark.ai


@pytest.fixture(autouse=True)
async def _boot_schema():
    """Give the throwaway home the schema a real boot would have."""
    await init_db()


@pytest.fixture(autouse=True)
async def _orchestrator_task_row(_boot_schema, monkeypatch):
    """The task row the orchestrator always creates before a launch.

    Every session this suite starts gets its row on the way into
    ``AgentSession.start`` — the one seam both the direct tests and
    ``agent_manager`` launch through — so the persist path sees the
    same world a real run does.
    """

    async def _ensure_row(session: AgentSession) -> None:
        async with async_session() as db:
            user = await db.get(User, 'ai-test-user')
            if user is None:
                db.add(
                    User(
                        id='ai-test-user',
                        username='ai-test-user',
                        password_hash='x',
                    )
                )
            task = await db.get(Task, session.task_id)
            if task is None:
                db.add(
                    Task(
                        id=session.task_id,
                        created_by='ai-test-user',
                        title='AI integration test',
                    )
                )
            await db.commit()

    original_start = AgentSession.start

    async def _start_with_row(self, *args, **kwargs):
        await _ensure_row(self)
        return await original_start(self, *args, **kwargs)

    monkeypatch.setattr(AgentSession, 'start', _start_with_row)
