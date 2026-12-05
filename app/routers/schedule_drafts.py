"""Schedule drafts: a chat turns into a schedule the user saves.

A user who has walked an agent through some work ("export the sales
report, then total it by SKU and send it to the group") can ask for it
to become a schedule. The agent never creates the schedule: it calls
``vibe_seller_draft_schedule`` (``POST /api/tasks/{id}/schedule-draft``)
with what the conversation established — a short self-contained prompt
for a run that has none of this chat, and a README-style ``context`` of
what was learned (pages, filters, formulas, recipients). The draft is
stored as the task's ``schedule_draft`` message and pushed over SSE;
the UI opens the ordinary create-schedule form prefilled from it, and
the USER picks when it runs and saves it. ``POST /api/schedules`` with
``draft`` then records which schedule the draft became, so the card in
the conversation shows it.

The store a draft targets is a fact of the task, not the agent's
choice: a store task drafts for its own store.
"""

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.events.bus import event_bus
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.routers.tasks_conversation import get_next_seq
from app.schedule_timing import (
    schedule_day_error,
    schedule_time_error,
    schedule_type_error,
)
from app.schemas.schedule import ScheduleDraftRef

router = APIRouter(prefix='/api/tasks', tags=['schedule-drafts'])

DRAFT_ROLE = 'schedule_draft'
# A README, not a data dump: every run carries it in its system prompt.
CONTEXT_MAX_CHARS = 30_000
TITLE_MAX_CHARS = 120

NEXT_STEP = (
    'The user now sees a schedule form prefilled with this draft. They '
    'choose when it runs and press Create themselves. End your turn '
    'with one short line telling them that; do not create the schedule '
    'any other way.'
)


def normalize_context(text: str | None) -> str | None:
    """Blank → None; longer than the cap → 400."""
    text = (text or '').strip()
    if not text:
        return None
    if len(text) > CONTEXT_MAX_CHARS:
        raise HTTPException(
            status_code=400,
            detail=(
                f'context is {len(text)} characters; the limit is '
                f'{CONTEXT_MAX_CHARS}. Keep what a later run needs to '
                'repeat the work (pages, steps, rules, recipients), not '
                'the data this run collected.'
            ),
        )
    return text


class ScheduleDraftCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    title: str
    prompt: str
    context: str | None = None
    # Timing the USER stated; anything left out is picked in the form.
    schedule_type: str | None = None
    interval_value: int | None = None
    schedule_time: str | None = None
    schedule_day: int | None = None
    timezone: str | None = None
    # No-store task only: bind the schedule to one store, or run the
    # same steps once per store.
    store_id: str | None = None
    per_store: bool = False


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=detail)


def _check_timing(data: ScheduleDraftCreate) -> None:
    if data.schedule_type is None:
        if data.schedule_day is not None or data.interval_value is not None:
            raise _bad(
                'schedule_day / interval_value need schedule_type. Leave '
                'all timing out if the user has not said when it runs.'
            )
    else:
        for err in (
            schedule_type_error(data.schedule_type),
            schedule_day_error(data.schedule_type, data.schedule_day),
        ):
            if err:
                raise _bad(err)
    if data.schedule_time is not None and (
        err := schedule_time_error(data.schedule_time)
    ):
        raise _bad(err)
    if data.interval_value is not None and data.interval_value < 1:
        raise _bad('interval_value must be 1 or more')


async def _resolve_target(
    db: AsyncSession, task: Task, data: ScheduleDraftCreate
) -> tuple[str | None, str | None, bool]:
    """(store_id, store_name, per_store) the draft is for."""
    store_id = task.store_id or data.store_id
    if task.store_id and data.store_id and data.store_id != task.store_id:
        raise _bad(
            'This task works on one store; a schedule drafted from it is '
            'for that store. Leave store_id out.'
        )
    if data.per_store and store_id:
        raise _bad(
            'per_store is for a schedule over every store; this one is '
            'bound to a single store. Leave per_store out.'
        )
    if not store_id:
        return None, None, data.per_store
    store = await db.get(Store, store_id)
    if not store:
        raise HTTPException(status_code=404, detail='Store not found')
    return store.id, store.name, False


@router.post('/{task_id}/schedule-draft')
async def create_schedule_draft(
    task_id: str,
    data: ScheduleDraftCreate,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Show the user a create-schedule form prefilled from this chat."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')
    if task.parent_task_id or task.is_plan_only:
        raise _bad(
            'Only the task the user is chatting with drafts a schedule. '
            'Report the steps in your result; the parent task drafts it.'
        )
    title = data.title.strip()
    prompt = data.prompt.strip()
    if not title or not prompt:
        raise _bad('title and prompt are required')
    if len(title) > TITLE_MAX_CHARS:
        raise _bad(f'title is longer than {TITLE_MAX_CHARS} characters')
    _check_timing(data)
    context = normalize_context(data.context)
    store_id, store_name, per_store = await _resolve_target(db, task, data)

    draft = {
        'draft_id': str(uuid.uuid4()),
        'title': title,
        'prompt': prompt,
        'context': context,
        'store_id': store_id,
        'store_name': store_name,
        'per_store': per_store,
        'schedule_type': data.schedule_type,
        'interval_value': data.interval_value,
        'schedule_time': data.schedule_time,
        'schedule_day': data.schedule_day,
        'timezone': data.timezone,
        'schedule_id': None,
    }
    db.add(
        TaskMessage(
            task_id=task_id,
            role=DRAFT_ROLE,
            content=json.dumps(draft, ensure_ascii=False),
            seq=await get_next_seq(db, task_id),
        )
    )
    await db.commit()
    await event_bus.emit('schedule_draft', {'task_id': task_id, **draft})
    return {
        'draft_id': draft['draft_id'],
        'status': 'shown_to_user',
        'next': NEXT_STEP,
    }


async def find_draft(db: AsyncSession, ref: ScheduleDraftRef) -> TaskMessage:
    """The task message holding the draft ``ref`` names (404 if none)."""
    rows = await db.execute(
        select(TaskMessage).where(
            TaskMessage.task_id == ref.task_id,
            TaskMessage.role == DRAFT_ROLE,
        )
    )
    for msg in rows.scalars():
        try:
            if json.loads(msg.content).get('draft_id') == ref.draft_id:
                return msg
        except (ValueError, AttributeError):
            continue
    raise HTTPException(status_code=404, detail='Schedule draft not found')


async def mark_draft_saved(
    db: AsyncSession, msg: TaskMessage, schedule: Schedule
) -> None:
    """Record on the draft which schedule it became, and tell the UI."""
    draft = json.loads(msg.content)
    draft['schedule_id'] = schedule.id
    msg.content = json.dumps(draft, ensure_ascii=False)
    await db.commit()
    await event_bus.emit(
        'schedule_draft_saved',
        {
            'task_id': msg.task_id,
            'draft_id': draft['draft_id'],
            'schedule_id': schedule.id,
        },
    )
