"""Sync a task's ad tables into its store's tables.

Backs the ``vibe_seller_sync_ad_tables`` MCP tool (in-task stdio MCP,
``app/mcp_server.py``). The agent calls it after writing this run's
``TARGETS.tsv`` / ``SEARCH_TERMS.tsv`` and after each change it
records in ``EXECUTION_LOG.tsv``; the blocking work runs in
``app.ads_store_tables.sync_task`` off the event loop. Split out of
``app/routers/tasks.py`` to keep that file under the repo's
800-line-per-file cap.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app import ads_store_tables
from app.auth import get_current_user
from app.database import get_db
from app.models.store import Store
from app.models.task import Task
from app.models.user import User

router = APIRouter(prefix='/api/tasks', tags=['tasks'])


@router.post('/{task_id}/ad-tables/sync')
async def sync_ad_tables(
    task_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: Annotated[User, Depends(get_current_user)],
):
    """Merge this task's ad tables into its store's three tables.

    A task without a store is a no-op. The summary (counts plus any
    problem text) is what the MCP tool shows the agent, so it can see
    a file it wrote that could not be used.
    """
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    slug = None
    if task.store_id is not None:
        store = await db.get(Store, task.store_id)
        slug = store.slug if store else None
    result = await asyncio.to_thread(ads_store_tables.sync_task, task_id, slug)
    return {'task_id': task_id, 'store': slug, **result.as_dict()}
