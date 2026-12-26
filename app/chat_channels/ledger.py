"""The chat's task list, kept by the server and shown to its agent.

The chat agent only dispatches: it does not have to remember what it
started. Each watched task is a row (``ChatWatch``), kept until the task
has ended and the chat was told, and for a day after; every user turn
gets the list rendered fresh, so a restarted or compacted session knows
exactly what the old one did.
"""

from datetime import UTC, datetime, timedelta
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat_channels.watch import Family, family, is_end
from app.models.chat_channel import ChatBinding, ChatWatch
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.task_states import TaskStatus

OPEN_LIMIT = 20
ENDED_LIMIT = 5
#: How long a task that ended and was reported stays tracked.
_KEEP_ENDED = timedelta(days=7)


def _line(text: str, limit: int) -> str:
    first = (text or '').strip().split('\n', 1)[0]
    return first if len(first) <= limit else f'{first[:limit].rstrip()}…'


def _said_of(tool_use: str) -> str:
    """What a tool call says it is doing; '' when it says nothing.

    A bare tool name is not a step, and neither is the input of one of
    our own tools (recording the result, keeping notes): the chat would
    repeat it to the user as what the task is at.
    """
    try:
        call = json.loads(tool_use)
        if call.get('tool', '').startswith('mcp__'):
            return ''
        return str((call.get('input') or {}).get('description') or '')
    except (ValueError, AttributeError):
        return ''


async def latest_step(db: AsyncSession, task: Task, limit: int = 80) -> str:
    """One line on what *task* is doing, from what it recorded."""
    try:
        todos = json.loads(task.todos or '[]')
    except ValueError:
        todos = []
    for todo in todos if isinstance(todos, list) else []:
        if isinstance(todo, dict) and todo.get('status') == 'in_progress':
            return _line(todo.get('activeForm') or todo.get('content'), limit)
    row = (
        await db.execute(
            select(TaskMessage.role, TaskMessage.content)
            .where(
                TaskMessage.task_id == task.id,
                TaskMessage.role.in_(('assistant', 'tool_use')),
            )
            .order_by(TaskMessage.seq.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return ''
    role, content = row
    if role == 'assistant':
        return _line(content, limit)
    return _line(_said_of(content), limit)


def _state(found: Family) -> str:
    if found.key.startswith('question:'):
        return "waiting for the user's answer"
    if found.key.startswith('planned:'):
        return 'plan waiting for approval'
    if found.active:
        return 'queued' if found.root.status == 'queued' else 'running'
    return str(found.root.status)


def _age(created_at: str) -> str:
    try:
        made = datetime.fromisoformat(created_at)
    except ValueError:
        return ''
    if made.tzinfo is None:
        made = made.replace(tzinfo=UTC)
    minutes = int((datetime.now(UTC) - made).total_seconds() // 60)
    ago = f'{minutes} min' if minutes < 60 else f'{minutes // 60} h'
    return f'started {made.astimezone():%m-%d %H:%M}, {ago} ago'


async def _entry(
    db: AsyncSession, task: Task, found: Family, *, ids: bool = True
) -> str:
    store = await db.get(Store, task.store_id) if task.store_id else None
    parts = [
        f'"{_line(task.title, 60)}"',
        store.name if store else 'all stores',
        _state(found),
        _age(task.created_at),
    ]
    if found.active:
        step = await latest_step(db, found.active[0])
        if step:
            parts.append(f'now: {step}')
    elif task.status == TaskStatus.FAILED and task.error:
        parts.append(f'error: {_line(task.error, 80)}')
    line = f'- {" | ".join(parts)}'
    return f'{line} (task_id {task.id})' if ids else line


async def prune(db: AsyncSession) -> None:
    """Forget tasks that ended, and were reported, long ago."""
    cutoff = (datetime.now(UTC) - _KEEP_ENDED).isoformat()
    old = (
        await db.scalars(
            select(ChatWatch).where(ChatWatch.reported_at < cutoff)
        )
    ).all()
    for row in old:
        if is_end(row.last_status):
            await db.delete(row)
    await db.commit()


#: Head of the list in a user's turn.
_FOR_A_MESSAGE = (
    '[Vibe Seller notice] Tasks of this chat as they stand (background; not '
    'all tasks on this server):'
)
#: The same list when the session knows every entry's state already: said
#: so, a list is not read as news to pass on.
_NOTHING_NEW = (
    '[Vibe Seller notice] Tasks of this chat, already known to the user, '
    'unchanged since your last reply (not all tasks on this server):'
)
#: Heads the known entries under the changed ones.
_KNOWN = 'Already known to the user, unchanged since your last reply:'
#: Head of the list in a turn that words a task report. That turn cannot
#: list tasks, and each of them is reported by the server itself.
FOR_A_REPORT = (
    '[Vibe Seller notice] For reference, the tasks of this chat as they '
    'stand. Report only the task named above: Vibe Seller reports each of '
    'the others when it ends, so there is nothing to look up, check or '
    'say about them now, whatever an earlier reply promised. This turn '
    'has no other tool than the ones that read a task.'
)


def for_turn(sessions, conversation):
    """``render`` for a message of *conversation*, once it is known what
    the session holds."""

    async def task_list(told: dict[str, str]) -> str:
        async with sessions() as db:
            return await render(
                db,
                conversation.binding_id,
                conversation.chat_id,
                is_group=conversation.is_group,
                told=told,
            )

    return task_list


async def watches_of(
    db: AsyncSession, binding_id: str, chat_id: str, *, is_group: bool
) -> list[ChatWatch]:
    """The watches one chat sees, newest first.

    A group sees the tasks asked for in that group, whoever asked. A
    private chat sees all of that person's tasks with this bot.
    """
    mine = (
        ChatWatch.chat_id == chat_id
        if is_group
        else ChatWatch.binding_id == binding_id
    )
    # A scheduled check's own tasks are not the user's list.
    rows = (
        await db.scalars(
            select(ChatWatch)
            .where(mine, ChatWatch.own.is_not(True))
            .order_by(ChatWatch.created_at.desc())
        )
    ).all()
    if is_group:
        here = await db.get(ChatBinding, binding_id)
        bound = set(
            await db.scalars(
                select(ChatBinding.id).where(
                    ChatBinding.platform == here.platform
                )
            )
        )
        rows = [r for r in rows if r.is_group and r.binding_id in bound]
    return list(rows)


async def titles(
    db: AsyncSession, binding_id: str, chat_id: str, *, is_group: bool
) -> list[tuple[str, str]]:
    """``(task_id, title)`` of the tasks one chat follows, newest first."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for watch in await watches_of(db, binding_id, chat_id, is_group=is_group):
        if watch.task_id in seen:
            continue
        seen.add(watch.task_id)
        task = await db.get(Task, watch.task_id)
        if task:
            found.append((task.id, task.title))
    return found


async def render(
    db: AsyncSession,
    binding_id: str,
    chat_id: str,
    *,
    is_group: bool,
    head: str = _FOR_A_MESSAGE,
    told: dict[str, str] | None = None,
    ids: bool = True,
) -> str:
    """The list for one chat; '' when it has no task.

    *told* is the state of each task the chat's session already knows:
    those unchanged are marked as such, and the rest are noted in it.
    With ``ids=False`` the entries carry no task id: a report's
    reference listing names the other tasks so the reply does not
    contradict them, and the one task id the turn is to read is the one
    in the notice.

    A group sees the tasks asked for in that group, whoever asked. A
    private chat sees all of that person's tasks with this bot.
    """
    rows = await watches_of(db, binding_id, chat_id, is_group=is_group)
    listed, ended, seen = [], [], set()
    for watch in rows:
        if watch.task_id in seen:
            continue
        seen.add(watch.task_id)
        done = is_end(watch.last_status)
        (ended if done else listed).append(watch)
    lines, known = [], []
    for watch in (*listed[:OPEN_LIMIT], *ended[:ENDED_LIMIT]):
        task = await db.get(Task, watch.task_id)
        if not task:
            continue
        found = await family(db, task)
        into = lines
        if told is not None:
            state = _state(found)
            if told.get(task.id) == state:
                into = known
            told[task.id] = state
        into.append(await _entry(db, task, found, ids=ids))
    if not lines:
        return '\n'.join([_NOTHING_NEW, *known]) if known else ''
    if known:
        lines += [_KNOWN, *known]
    return '\n'.join([head, *lines])
