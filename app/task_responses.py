"""Task rows to API responses, with the display names filled in.

The web UI and both MCP servers read tasks from the same routes, so the
creator name and the store name (``store``: a task response names the
store it is on, so a caller sees which store it got) are filled in one
place: ``GET /api/tasks``, ``GET /api/tasks/{id}``, ``POST /api/tasks``
and a schedule's fires all agree.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Task
from app.models.user import User
from app.schemas.task import TaskResponse
from app.store_refs import store_names_for


async def resolve_creator_names(
    tasks: list[Task],
    db: AsyncSession,
) -> dict[str, str]:
    """Build {user_id: username} map for task creators."""
    user_ids = {t.created_by for t in tasks if t.created_by}
    if not user_ids:
        return {}
    result = await db.execute(
        select(User.id, User.username).where(User.id.in_(user_ids))
    )
    return {uid: uname for uid, uname in result.all()}


def tasks_with_creator(
    tasks: list[Task],
    names: dict[str, str],
    store_names: dict[str, str] | None = None,
) -> list[TaskResponse]:
    """Convert Task ORM objects to responses with creator and store names."""
    store_names = store_names or {}
    out = []
    for t in tasks:
        resp = TaskResponse.model_validate(t)
        resp.created_by_name = names.get(t.created_by, 'admin')
        resp.store = store_names.get(t.store_id) if t.store_id else None
        out.append(resp)
    return out


async def task_responses(
    tasks: list[Task],
    db: AsyncSession,
) -> list[TaskResponse]:
    """Task responses with their creator and store names filled in."""
    names = await resolve_creator_names(tasks, db)
    store_names = await store_names_for(
        db, {t.store_id for t in tasks if t.store_id}
    )
    return tasks_with_creator(tasks, names, store_names)
