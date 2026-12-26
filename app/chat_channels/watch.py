"""Tasks a chat created or steered: what to report, and its files."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import json
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat_channels import errors, texts
from app.models.chat_channel import ChatBinding, ChatWatch
from app.models.task import Task
from app.models.task_attachment import TaskAttachment
from app.models.task_message import TaskMessage
from app.question_park import pending_question_for
from app.task_states import TaskStatus
from app.turn_files import FILES_ROLE, resolve_task_file, snapshot_file
from app.workspace.manager import VIBE_SELLER_DIR

#: The largest result file pushed into a chat.
MAX_SEND_BYTES = 20 * 1024 * 1024
#: After these the watch is done; a follow-up subscribes again.
ENDED = (TaskStatus.COMPLETED, TaskStatus.FAILED)
_ACTIVE = (
    TaskStatus.PENDING,
    TaskStatus.QUEUED,
    TaskStatus.DESIGNING,
    TaskStatus.RUNNING,
)


#: Two people of one group may steer a task at the same moment.
_subscribing = asyncio.Lock()


async def watch_task(
    db: AsyncSession,
    binding_id: str,
    chat_id: str,
    is_group: bool,
    task_id: str,
    *,
    own: bool = False,
) -> bool:
    """Subscribe one chat to one task (or start its report over).

    One watch per chat and task, so a group is told once however many of
    its members steer it; the latest of them owns it. Only one-off tasks:
    a schedule's runs are looked up when asked about. True when this
    started something: a task new to the chat, or one that had ended and
    runs again. *own*: a scheduled turn's task, whose end goes back to the
    chat's session (``follow.read_back``) and not to the chat.
    """
    async with _subscribing:
        task = await db.get(Task, task_id)
        if task is None or task.schedule_id:
            return False
        here = await db.get(ChatBinding, binding_id)
        if here is None:  # unlinked while the agent's call ran
            return False
        row = await db.scalar(
            select(ChatWatch)
            .join(ChatBinding, ChatBinding.id == ChatWatch.binding_id)
            .where(
                ChatBinding.platform == here.platform,
                ChatWatch.chat_id == chat_id,
                ChatWatch.task_id == task_id,
            )
        )
        started = row is None or is_end(row.last_status)
        if row is None:
            row = ChatWatch(chat_id=chat_id, is_group=is_group, task_id=task_id)
            db.add(row)
        row.binding_id = binding_id
        row.own = own
        row.last_status = ''
        row.reported_at = None
        row.created_at = datetime.now(UTC).isoformat()
        await db.commit()
        return started


async def on_chat_task(manager, conversation, task_id: str) -> None:
    """The chat's session started or steered *task_id*: subscribe the
    chat to it."""
    async with manager.sessions() as db:
        started = await watch_task(
            db,
            conversation.binding_id,
            conversation.chat_id,
            conversation.is_group,
            task_id,
        )
    # The session's own doing: it knows this task is at work.
    conversation.told[task_id] = 'running'
    chat = (conversation.platform, conversation.chat_id)
    if started and (timer := manager._timers.get(chat)):
        timer.restart()
    # A new watch needs its timer now, not at the next event.
    manager._wake()


@dataclass(frozen=True)
class Family:
    """A watched task and its sub-tasks, as the chat sees them."""

    root: Task
    #: Members still being worked on: what progress is reported about.
    active: tuple[Task, ...]
    #: What is worth telling the chat now; '' for nothing.
    key: str
    #: The member ``key`` is about.
    subject: Task


def _awaits_children(task: Task) -> bool:
    try:
        condition = json.loads(task.wait_condition or '{}')
    except ValueError:
        return False
    return condition.get('strategy') == 'children'


async def load_tasks(
    db: AsyncSession, watches
) -> tuple[dict[str, Task], dict[str, list[Task]]]:
    """Every watched task and their sub-tasks, in two queries however
    many are watched: id -> task, parent id -> its sub-tasks."""
    ids = list({w.task_id for w in watches})
    tasks = {
        t.id: t for t in await db.scalars(select(Task).where(Task.id.in_(ids)))
    }
    children: dict[str, list[Task]] = {}
    for child in await db.scalars(
        select(Task).where(Task.parent_task_id.in_(ids))
    ):
        children.setdefault(child.parent_task_id, []).append(child)
    return tasks, children


async def family(
    db: AsyncSession, root: Task, children: list[Task] | None = None
) -> Family:
    """Where *root* stands. A member that needs the user is reported at
    once; otherwise the end is reported when no member runs any more."""
    if children is None:
        children = (
            await db.scalars(select(Task).where(Task.parent_task_id == root.id))
        ).all()
    members = (root, *children)
    for task in members:
        question = pending_question_for(task.id, task)
        if question:
            key = f'question:{question["request_id"]}'
            return Family(root, (), key, task)
        if task.status == TaskStatus.PLANNED:
            return Family(root, (), f'planned:{task.id}', task)
    active = [t for t in members if t.status in _ACTIVE]
    if root.status == TaskStatus.WAITING and _awaits_children(root):
        # Waiting on its own sub-tasks: still working as far as the chat
        # is concerned, also in the moment after the last one ended and
        # before the summary turn is queued.
        active.append(root)
    if active:
        return Family(root, tuple(active), '', root)
    key = root.status if root.status in (*ENDED, TaskStatus.WAITING) else ''
    if root.status in ENDED:
        # Which end: a task run again (from anywhere) ends anew.
        key = f'{key}:{root.completed_at or ""}'
    return Family(root, (), key, root)


def is_end(key: str) -> bool:
    """Whether *key* says the task finished."""
    return key.split(':', 1)[0] in ENDED


def _excerpt(text: str | None, limit: int = 600) -> str:
    text = (text or '').strip()
    return text if len(text) <= limit else f'{text[:limit].rstrip()}…'


def titled(task: Task, body: str) -> str:
    """Every report says which task it is about."""
    return f'【{task.title}】\n{body}'


def _question(questions: list, language: str) -> str:
    """A question card as a chat message: the web page's buttons become
    numbers, per question, and the user is told how to reply."""
    asked = [q for q in questions if isinstance(q, dict)]
    blocks, numbered = [], False
    for index, item in enumerate(asked, 1):
        head = str(item.get('question', '')).strip()
        if len(asked) > 1:
            head = texts.QUESTION_NUMBER.of(
                language, number=index, question=head
            )
        options = [
            str(o.get('label', '') if isinstance(o, dict) else o).strip()
            for o in item.get('options') or []
        ]
        lines = [head]
        lines += texts.numbered(options)
        if options and item.get('multiSelect'):
            lines.append(texts.SEVERAL_ALLOWED.of(language))
        numbered = numbered or bool(options)
        blocks.append('\n'.join(lines))
    if not numbered:
        how = texts.REPLY_FREELY
    elif len(asked) > 1:
        how = texts.REPLY_PER_QUESTION
    else:
        how = texts.REPLY_NUMBER
    return texts.ASKS.of(
        language, question='\n\n'.join(blocks), how=how.of(language)
    )


def urgent_line(found: Family, language: str) -> str | None:
    """What the user must hear now, in plain words from the task's own
    fields: a failure or something waiting for them. None for a result,
    which an agent words first."""
    task = found.subject
    if found.key.startswith('question:'):
        question = pending_question_for(task.id, task) or {}
        return _question(question.get('questions') or [], language)
    if found.key.startswith('planned:'):
        return texts.PLAN_READY.of(language, plan=_excerpt(task.plan))
    if task.status == TaskStatus.FAILED:
        said = errors.sentence(
            errors.category(task.error_category, task.error), language
        )
        if said is None:
            said = (
                _excerpt(errors.safe_detail(task.error), 300)
                or 'Agent exited with error'
            )
        return texts.TASK_FAILED.of(language, error=said)
    if task.status == TaskStatus.WAITING:
        return texts.TASK_WAITING.of(language)
    return None


def plain_result(task: Task, language: str) -> str:
    """The result without a model, when wording it fails."""
    return texts.TASK_DONE.of(language, result=_excerpt(task.result))


def delivered_line(names: list[str]) -> str:
    """What the server really put into the chat for a finished task."""
    if not names:
        return (
            'This task handed over none; if its result names a file, the '
            'user does not have it.'
        )
    listed = ', '.join(names)
    return (
        f'Files already delivered to this chat: {listed}. Nothing else '
        'was sent, whatever the task result says.'
    )


async def given_files(db: AsyncSession, task_id: str) -> list[str]:
    """The files the task was given to work on."""
    return list(
        await db.scalars(
            select(TaskAttachment.file_name)
            .where(TaskAttachment.task_id == task_id)
            .order_by(TaskAttachment.created_at)
        )
    )


def notice(found: Family, names: list[str], given: list[str]) -> str:
    """The turn that makes an agent report a finished task; *names* are
    the files delivered to the chat just before it, *given* the files the
    task worked on."""
    task = found.subject
    basis = f' with {", ".join(given)}' if given else ''
    return (
        f'[Vibe Seller notice] The task "{task.title}" (task_id '
        f'{task.id}) is now {task.status}. Read it with get_task and tell '
        f'the user the answer to what they asked. Its result answers the '
        f'request it was given{basis}; earlier files and figures in this '
        f'chat belong to earlier requests. Keep whatever changes how far a '
        f'figure can be trusted (partial data, estimates, warnings); the '
        f'method itself is of no interest to them. '
        f'{delivered_line(names)}'
    )


@dataclass(frozen=True)
class ResultFile:
    name: str
    #: None when it is too large to send.
    data: bytes | None


async def _files_row(db: AsyncSession, task_id: str, since: str) -> str | None:
    return await db.scalar(
        select(TaskMessage.content)
        .where(
            TaskMessage.task_id == task_id,
            TaskMessage.role == FILES_ROLE,
            TaskMessage.created_at >= since,
        )
        .order_by(TaskMessage.seq.desc())
        .limit(1)
    )


def _read(task_dir: Path, entry: dict) -> ResultFile | None:
    """One handed-over file, only ever from inside *task_dir*."""
    if entry.get('snapshot'):
        name = unquote(str(entry.get('url', '')).rsplit('/', 1)[-1])
        path = snapshot_file(task_dir, str(entry.get('turn', '')), name)
    else:
        path = resolve_task_file(str(entry.get('path', '')), task_dir)[0]
    if path is None:
        return None
    if path.stat().st_size > MAX_SEND_BYTES:
        return ResultFile(path.name, None)
    return ResultFile(path.name, path.read_bytes())


async def result_files(
    db: AsyncSession, task_id: str, since: str
) -> list[ResultFile]:
    """The files handed over since *since* by the task and its
    sub-tasks (each one's latest turn)."""
    children = (
        await db.scalars(select(Task.id).where(Task.parent_task_id == task_id))
    ).all()
    found = []
    for member in (task_id, *children):
        found += await _handed_over(db, member, since)
    return found


async def _handed_over(
    db: AsyncSession, task_id: str, since: str
) -> list[ResultFile]:
    content = await _files_row(db, task_id, since)
    if not content:
        return []
    task_dir = (VIBE_SELLER_DIR / 'tasks' / task_id).resolve()

    def read_all() -> list[ResultFile]:
        found = (_read(task_dir, entry) for entry in json.loads(content))
        return [item for item in found if item]

    return await asyncio.to_thread(read_all)
