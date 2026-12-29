"""Schedule drafts: a chat turns into a schedule the user saves.

A user who has walked an agent through some work ("export the sales
report, then total it by SKU and send it to the group") can ask for it
to become a schedule. The agent never creates the schedule: it calls
``vibe_seller_draft_schedule`` (``POST /api/tasks/{id}/schedule-draft``)
with what the conversation established — a self-contained prompt for a
run that has none of this chat — and the files every run needs, named in
its workspace (a list the user uploaded, a template it built). The files
are staged like a form upload (app/schedule_attachments.py). The draft
is stored as the task's ``schedule_draft`` message and pushed over SSE;
the UI opens the ordinary create-schedule form prefilled from it, files
included, and the USER picks when it runs and saves it.

A draft is in exactly one state, the one its card shows:

* ``open`` — waiting for the user;
* ``saved`` — became ``schedule_id`` (``POST /api/schedules`` with
  ``draft`` claims it in the same commit as the insert, so a draft
  becomes at most one schedule; a second save is a 409);
* ``dismissed`` — the user closed the form without saving; the card can
  reopen it, and saving from there still works;
* ``superseded`` — the agent drafted again in this task; only the
  newest draft can be saved.

The agent is not blocked while the user decides. What the user did with
a draft (saved or dismissed) reaches the agent at the start of its next
turn (:func:`take_draft_outcomes`), exactly once.

The store a draft targets is a fact of the task: a store task drafts for
its own store only, and asking it for anything wider is refused with a
code the agent relays to the user.
"""

import asyncio
from dataclasses import dataclass
import json
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend_utils import get_next_seq
from app.auth import get_current_user
from app.database import get_db
from app.events.bus import event_bus
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.schedule_attachments import MAX_FILES, stage_path
from app.schedule_timing import (
    schedule_day_error,
    schedule_time_error,
    schedule_type_error,
)
from app.schemas.schedule import ScheduleDraftRef
from app.store_refs import StoreRefError, as_http_error, resolve_store_ref
from app.turn_files import resolve_task_file
from app.workspace.manager import VIBE_SELLER_DIR

router = APIRouter(prefix='/api/tasks', tags=['schedule-drafts'])

DRAFT_ROLE = 'schedule_draft'
TITLE_MAX_CHARS = 120

OPEN = 'open'
SAVED = 'saved'
DISMISSED = 'dismissed'
SUPERSEDED = 'superseded'

NEXT_STEP = (
    'The user now sees a schedule form prefilled with this draft. They '
    'choose when it runs and press Create themselves. End your turn '
    'with one short line telling them that; do not create the schedule '
    'any other way. If they save or close it, you are told at the start '
    'of your next turn.'
)

SCOPE_OUTSIDE_STORE = 'schedule_scope_outside_store'


def _stage_files(task_id: str, paths: list[str]) -> list[dict]:
    """Stage the files the agent named in its workspace, or 400 naming
    the one that cannot be attached (blocking: run in a thread)."""
    if len(paths) > MAX_FILES:
        raise _bad(f'A schedule can have at most {MAX_FILES} attachments.')
    root = (VIBE_SELLER_DIR / 'tasks' / task_id).resolve()
    found = []
    for raw in paths:
        target, reason = resolve_task_file(raw, root)
        if target is None:
            raise _bad(f'files: {raw!r} cannot be attached: {reason}.')
        found.append(target)
    return [stage_path(t).public() for t in found]


class ScheduleDraftCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    title: str
    prompt: str
    # Where the runs work: one store, one run across all stores, or the
    # same steps once for every store. Stated, never inferred.
    scope: Literal['store', 'all_stores', 'each_store']
    store_id: str | None = None
    # Workspace paths of files every run needs.
    files: list[str] = []
    # Timing the USER stated; anything left out is picked in the form.
    schedule_type: str | None = None
    interval_value: int | None = None
    schedule_time: str | None = None
    schedule_day: int | None = None
    timezone: str | None = None


def _bad(detail: str | dict) -> HTTPException:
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


async def _store_name(db: AsyncSession, store_id: str) -> str:
    store = await db.get(Store, store_id)
    if not store:
        raise HTTPException(status_code=404, detail='Store not found')
    return store.name


async def _resolve_target(
    db: AsyncSession, task: Task, data: ScheduleDraftCreate
) -> tuple[str | None, str | None, bool]:
    """(store_id, store_name, per_store) the draft is for."""
    if task.store_id:
        named_own = True
        if data.store_id:
            try:
                named_own = (
                    await resolve_store_ref(db, data.store_id)
                ).id == task.store_id
            except StoreRefError as exc:
                raise as_http_error(exc) from exc
        if data.scope != 'store' or not named_own:
            name = await _store_name(db, task.store_id)
            raise _bad({
                'code': SCOPE_OUTSIDE_STORE,
                'message': (
                    f'This conversation belongs to the store {name}, '
                    'so a schedule drafted here runs on that store '
                    'only. Nothing was drafted. Tell the user: a '
                    'schedule for all stores or for another store '
                    'is made from All Stores (or that store); here '
                    f'you can draft one for {name}.'
                ),
            })
        return task.store_id, await _store_name(db, task.store_id), False
    if data.scope == 'store':
        if not data.store_id:
            raise _bad('scope "store" needs store_id: the store it runs on.')
        try:
            store = await resolve_store_ref(db, data.store_id)
        except StoreRefError as exc:
            raise as_http_error(exc) from exc
        return store.id, store.name, False
    if data.store_id:
        raise _bad(f'scope "{data.scope}" takes no store_id.')
    return None, None, data.scope == 'each_store'


async def _drafts(db: AsyncSession, task_id: str) -> list[TaskMessage]:
    rows = await db.execute(
        select(TaskMessage)
        .where(TaskMessage.task_id == task_id, TaskMessage.role == DRAFT_ROLE)
        .order_by(TaskMessage.seq)
    )
    return list(rows.scalars())


def _load(msg: TaskMessage) -> dict:
    draft = json.loads(msg.content)
    draft.setdefault('status', SAVED if draft.get('schedule_id') else OPEN)
    draft.setdefault('outcome_told', True)
    return draft


async def _emit(task_id: str, draft: dict) -> None:
    await event_bus.emit(
        'schedule_draft_updated', {'task_id': task_id, **draft}
    )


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
    store_id, store_name, per_store = await _resolve_target(db, task, data)
    files = await asyncio.to_thread(_stage_files, task_id, data.files)

    # Only the newest draft can be saved: an older one still waiting
    # would let the user save the version the chat already replaced.
    # A draft the user saved while this turn was still running: the
    # agent has not heard yet, and this new one would be a second form
    # and a second schedule. Tell it now (and only once).
    replaced, saved_unheard = [], []
    for msg in await _drafts(db, task_id):
        old = _load(msg)
        if old['status'] in (OPEN, DISMISSED):
            old['status'] = SUPERSEDED
            msg.content = json.dumps(old, ensure_ascii=False)
            replaced.append(old)
        elif old['status'] == SAVED and not old['outcome_told']:
            old['outcome_told'] = True
            msg.content = json.dumps(old, ensure_ascii=False)
            saved_unheard.append(old)

    draft = {
        'draft_id': str(uuid.uuid4()),
        'title': title,
        'prompt': prompt,
        'files': files,
        'store_id': store_id,
        'store_name': store_name,
        'store_locked': bool(task.store_id),
        'per_store': per_store,
        'schedule_type': data.schedule_type,
        'interval_value': data.interval_value,
        'schedule_time': data.schedule_time,
        'schedule_day': data.schedule_day,
        'timezone': data.timezone,
        'status': OPEN,
        'schedule_id': None,
        'outcome_told': True,  # nothing to tell until the user acts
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
    for old in replaced:
        await _emit(task_id, old)
    await event_bus.emit('schedule_draft', {'task_id': task_id, **draft})
    return {
        'draft_id': draft['draft_id'],
        'status': 'shown_to_user',
        'next': NEXT_STEP
        + ''.join(
            f' Note: the user already saved your earlier draft "{d["title"]}"'
            ' as a schedule. This new form would make a SECOND schedule; '
            'tell them so — to change the saved one they edit it on its '
            'schedule page and close this form.'
            for d in saved_unheard
        ),
    }


async def _find(db: AsyncSession, task_id: str, draft_id: str) -> TaskMessage:
    for msg in await _drafts(db, task_id):
        if _load(msg).get('draft_id') == draft_id:
            return msg
    raise HTTPException(status_code=404, detail='Schedule draft not found')


def _already_saved(draft: dict) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            'code': 'schedule_draft_saved',
            'message': 'This draft is already saved as a schedule.',
            'schedule_id': draft['schedule_id'],
        },
    )


def _superseded() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            'code': 'schedule_draft_superseded',
            'message': (
                'A newer draft in this conversation replaced this one; '
                'save that one instead.'
            ),
        },
    )


@router.post('/{task_id}/schedule-draft/{draft_id}/dismiss')
async def dismiss_schedule_draft(
    task_id: str,
    draft_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """The user closed the form without saving."""
    msg = await _find(db, task_id, draft_id)
    draft = _load(msg)
    if draft['status'] == SAVED:
        raise _already_saved(draft)
    if draft['status'] == OPEN:
        draft['status'] = DISMISSED
        draft['outcome_told'] = False
        msg.content = json.dumps(draft, ensure_ascii=False)
        await db.commit()
        await _emit(task_id, draft)
    return draft


@dataclass
class DraftClaim:
    msg: TaskMessage
    saved: dict  # the draft as it reads once saved


async def open_draft_for_save(
    db: AsyncSession, ref: ScheduleDraftRef | None, store_id: str | None
) -> DraftClaim | None:
    """The draft ``ref`` names, checked savable as ``store_id``."""
    if ref is None:
        return None
    msg = await _find(db, ref.task_id, ref.draft_id)
    draft = _load(msg)
    if draft['status'] == SAVED:
        raise _already_saved(draft)
    if draft['status'] == SUPERSEDED:
        raise _superseded()
    if draft.get('store_locked') and store_id != draft['store_id']:
        raise _bad({
            'code': SCOPE_OUTSIDE_STORE,
            'message': (
                f'This draft comes from a task of {draft["store_name"]}'
                '; it is saved for that store only.'
            ),
        })
    return DraftClaim(msg=msg, saved=draft)


async def claim_draft(
    db: AsyncSession, claim: DraftClaim | None, schedule: Schedule
) -> None:
    """Mark the draft saved, in the caller's transaction, or 409.

    One draft, one schedule. A compare-and-set on the draft's status:
    of two saves racing on one draft, the second matches no row, and
    its schedule insert is rolled back with it.
    """
    if claim is None:
        return
    await db.flush()  # the schedule's id
    schedule_id = schedule.id
    # Read before a rollback expires the row.
    task_id, msg_id = claim.msg.task_id, claim.msg.id
    # The card shows what was saved, not what was drafted: the form
    # may have moved it to another store or to one task per store.
    store = (
        await db.get(Store, schedule.store_id) if schedule.store_id else None
    )
    claim.saved.update(
        status=SAVED,
        schedule_id=schedule_id,
        outcome_told=False,
        store_id=schedule.store_id,
        store_name=store.name if store else None,
        per_store=not store and schedule.phase_mode == 'fanout',
    )
    after = json.dumps(claim.saved, ensure_ascii=False)
    result = await db.execute(
        update(TaskMessage)
        .where(
            TaskMessage.id == msg_id,
            func.coalesce(
                func.json_extract(TaskMessage.content, '$.status'), OPEN
            ).in_((OPEN, DISMISSED)),
        )
        .values(content=after)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        await db.rollback()
        current = _load(await _find(db, task_id, claim.saved['draft_id']))
        if current['status'] == SUPERSEDED:
            raise _superseded()
        raise _already_saved(current)


async def source_task_title(db: AsyncSession, schedule: Schedule) -> str | None:
    """The title of the task a schedule was saved from; None when it
    has none or that task is deleted."""
    if not schedule.source_task_id:
        return None
    return await db.scalar(
        select(Task.title).where(Task.id == schedule.source_task_id)
    )


async def announce_draft(claim: DraftClaim | None) -> None:
    """Push a saved draft's state to the UI (after its commit)."""
    if claim is not None:
        await _emit(claim.msg.task_id, claim.saved)


def _outcome_line(draft: dict) -> str:
    title = draft['title']
    if draft['status'] == SAVED:
        return (
            f'The user saved your schedule draft "{title}" as a schedule '
            '(they may have changed its timing, store or wording in the '
            'form). It is done; do not draft it again unless they ask.'
        )
    return (
        f'The user closed the schedule form for your draft "{title}" '
        'without saving it, so no schedule exists. Do not create it any '
        'other way; the card in the chat can reopen it if they want.'
    )


async def take_draft_outcomes(db: AsyncSession, task_id: str) -> str | None:
    """What the user did with drafts since the agent last heard, once.

    Marks those drafts told; the caller commits with the message that
    carries the note to the agent.
    """
    lines = []
    for msg in await _drafts(db, task_id):
        draft = _load(msg)
        if draft['outcome_told'] or draft['status'] not in (
            SAVED,
            DISMISSED,
        ):
            continue
        lines.append(_outcome_line(draft))
        draft['outcome_told'] = True
        msg.content = json.dumps(draft, ensure_ascii=False)
    if not lines:
        return None
    return '[App note, not from the user]\n' + '\n'.join(lines)
