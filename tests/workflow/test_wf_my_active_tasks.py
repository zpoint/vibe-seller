"""``GET /api/tasks/mine/active``: how many of the signed-in user's own
tasks are in progress — the frontend offers a survey only to someone
browsing with none running."""

import uuid

import pytest

from app.models.task import Task
from app.task_states import TaskStatus

pytestmark = pytest.mark.workflow


async def test_counts_only_my_tasks_in_progress(
    admin_client, override_async_session, admin_user
):
    r = await admin_client.get('/api/tasks/mine/active')
    assert r.status_code == 200, r.text
    assert r.json() == {'count': 0}
    async with override_async_session() as db:
        for status, owner in (
            (TaskStatus.RUNNING, admin_user.id),
            (TaskStatus.QUEUED, admin_user.id),
            (TaskStatus.COMPLETED, admin_user.id),
            (TaskStatus.WAITING, admin_user.id),
            (TaskStatus.RUNNING, 'someone-else'),
        ):
            db.add(
                Task(
                    id=str(uuid.uuid4()),
                    title='t',
                    created_by=owner,
                    status=status,
                )
            )
        await db.commit()
    r = await admin_client.get('/api/tasks/mine/active')
    assert r.json() == {'count': 2}
