"""A chat's Claude Code session, kept so that it can be resumed.

A chat's agent process is stopped when idle; the id of its session is
stored per (binding, chat), so the next message continues the same
conversation, also after a server restart. Only that pair ever reads it.
A chat left alone is compacted once, so that what is resumed stays small.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import logging
import time

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.context_window import main_model
from app.ai.profiles import DEFAULT_PROFILE_ID, ProfileManager
from app.chat_channels import texts
from app.chat_channels.agent import new_session
from app.chat_channels.conversation import Conversation, Turn, moment
from app.chat_channels.stopping import stopping
from app.models.chat_channel import ChatBinding, ChatSession
from app.models.user import User

logger = logging.getLogger(__name__)

#: How many server-sent lines a turn is told, and how long each.
_NOTES = 10
_NOTE_CHARS = 2000
#: How often the quiet chats are looked for.
CHECK_SECONDS = 60
#: A chat quiet this long is compacted, when its context is large enough.
COMPACT_AFTER = timedelta(hours=1)
#: Context (prompt + output tokens of the latest main-agent call) above
#: which a quiet chat is compacted. Smaller windows never reach it: the
#: CLI's own auto-compact (CLAUDE_CODE_AUTO_COMPACT_WINDOW) handles them.
COMPACT_MIN_CONTEXT = 400_000
COMPACT_SECONDS = 180


async def launch_key(profile_id: str) -> str:
    """What a stored session is only good with: the profile and model."""
    env = await asyncio.to_thread(
        ProfileManager.get_env_for_profile, profile_id
    )
    return f'{profile_id}|{main_model(env) or ""}'


async def stored_id(
    db: AsyncSession, conversation: Conversation, key: str
) -> str:
    """The session to resume for *conversation*, or ''."""
    row = await db.get(
        ChatSession, (conversation.binding_id, conversation.chat_id)
    )
    return row.session_id if row and row.launch_key == key else ''


async def remember(
    db: AsyncSession,
    conversation: Conversation,
    key: str,
    session_id: str,
    context_tokens: int | None = None,
) -> None:
    """Store the session a turn just ran in."""
    async with conversation.row_lock:
        await _remember(db, conversation, key, session_id, context_tokens)


async def _remember(
    db: AsyncSession,
    conversation: Conversation,
    key: str,
    session_id: str,
    context_tokens: int | None,
) -> None:
    ids = (conversation.binding_id, conversation.chat_id)
    row = await db.get(ChatSession, ids)
    if row is None:
        row = ChatSession(binding_id=ids[0], chat_id=ids[1], turns=0)
        db.add(row)
    if row.session_id != session_id:
        row.turns = 0
        row.context_tokens = context_tokens
    elif context_tokens is not None:
        row.context_tokens = context_tokens
    row.session_id, row.launch_key = session_id, key
    row.is_group = conversation.is_group
    row.turns += 1
    row.history = json.dumps(conversation.history, ensure_ascii=False)
    row.used_at = datetime.now(UTC).isoformat()
    row.compacted_at = None
    row.jobs = conversation.jobs.dumps()
    await db.commit()


async def forget(db: AsyncSession, binding_ids: list[str]) -> None:
    await db.execute(
        delete(ChatSession).where(ChatSession.binding_id.in_(binding_ids))
    )
    await db.commit()


async def due(db: AsyncSession) -> list[tuple[ChatSession, ChatBinding]]:
    """Chats quiet long enough, with a large enough context, not yet
    compacted."""
    quiet = (datetime.now(UTC) - COMPACT_AFTER).isoformat()
    rows = await db.execute(
        select(ChatSession, ChatBinding)
        .join(ChatBinding, ChatBinding.id == ChatSession.binding_id)
        .where(
            ChatSession.compacted_at.is_(None),
            # A chat with jobs keeps its process, which compacts itself.
            ChatSession.jobs.is_(None),
            ChatSession.context_tokens > COMPACT_MIN_CONTEXT,
            ChatSession.used_at < quiet,
        )
    )
    return [tuple(row) for row in rows]


async def ask(
    sessions,
    conversation: Conversation,
    text: str,
    *,
    profile_id: str,
    task_list,
    **turn,
) -> Turn:
    """One user turn in the chat's own session, stored for next time.
    *sessions* is the database session factory; *task_list* renders the
    turn's task list given what the session already knows."""
    key = await launch_key(profile_id)
    async with sessions() as db:
        previous = await stored_id(db, conversation, key)
        if not conversation.session:
            row = await db.get(
                ChatSession, (conversation.binding_id, conversation.chat_id)
            )
            if row and row.jobs:
                conversation.jobs.load(row.jobs)
    # A session is only good with the profile and model it started
    # under, and its jobs are its own. Before the hand-over: this turn
    # is told what was dropped.
    if conversation.session:
        changed = conversation.jobs and conversation.launch != key
    else:
        changed = not previous
    if changed:
        await conversation.close()
        await conversation.drop_jobs(texts.JOBS_SETTINGS)
    async with sessions() as db:
        await _hand_over(db, conversation)
    if conversation.session is None:
        if not previous:
            conversation.told.clear()  # a new session knows no task
        conversation.launch = key
    answer = await conversation.ask(
        text,
        profile_id=profile_id,
        resume=previous,
        tasks=await task_list(conversation.told),
        **turn,
    )
    session_id = getattr(conversation.session, 'cli_session_id', '')
    if session_id:
        async with sessions() as db:
            await remember(
                db,
                conversation,
                key,
                session_id,
                conversation.last_context_tokens,
            )
    return answer


def _lines(row: ChatSession | None) -> list[str]:
    return json.loads(row.unsent) if row and row.unsent else []


def _history(row: ChatSession | None) -> list[dict]:
    """The stored recent turns, as ``Conversation.history`` holds them."""
    try:
        value = json.loads(row.history) if row and row.history else []
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    return [
        item
        for item in value
        if isinstance(item, dict)
        and item.get('role') in ('user', 'assistant')
        and isinstance(item.get('content'), str)
    ]


def at_now(line: str) -> str:
    """A line just sent into the chat, with when: so "the report sent at
    ..." is a fact to quote."""
    return f'[sent {moment()}] {line}'


async def note(sessions, conversation: Conversation, line: str) -> None:
    """Record something the server sent into the chat without the agent,
    for the next turn (user or notice wording) to know, resumed or new,
    also after a restart."""
    async with conversation.row_lock, sessions() as db:
        ids = (conversation.binding_id, conversation.chat_id)
        row = await db.get(ChatSession, ids)
        if row is None:
            row = ChatSession(binding_id=ids[0], chat_id=ids[1], turns=0)
            row.is_group = conversation.is_group
            db.add(row)
        lines = [*_lines(row), line[:_NOTE_CHARS]][-_NOTES:]
        row.unsent = json.dumps(lines, ensure_ascii=False)
        await db.commit()


async def notice_context(
    sessions, conversation: Conversation
) -> tuple[list[dict], list[str]]:
    """What a notice wording turn is shown besides the notice itself:
    the recent turns and the lines the server already sent into the chat
    that no agent turn was told yet.

    Read from the same stored row the next user turn reads
    (``_hand_over``), without consuming it: the stored lines stay for
    that turn. After a restart the stored history stands in for the
    in-memory one."""
    async with conversation.row_lock, sessions() as db:
        row = await db.get(
            ChatSession, (conversation.binding_id, conversation.chat_id)
        )
        history = conversation.history or _history(row)
        stored = _lines(row)
    return history, [*conversation.notes, *stored]


async def _hand_over(db: AsyncSession, conversation: Conversation) -> None:
    """Move the stored lines to the turn about to run, and give a fresh
    conversation (after a restart) the recent turns it had."""
    async with conversation.row_lock:
        row = await db.get(
            ChatSession, (conversation.binding_id, conversation.chat_id)
        )
        conversation.notes = _lines(row)
        if not conversation.history:
            conversation.history = _history(row)
        if row and row.unsent:
            row.unsent = None
            await db.commit()


class Compactor:
    """Compacts the chats nobody wrote in for a while, one by one."""

    def __init__(self, sessions):
        self._sessions = sessions
        self.busy = False
        self._checked = 0.0

    def due_now(self) -> bool:
        """Whether it is time to look again."""
        if self.busy or time.monotonic() - self._checked < CHECK_SECONDS:
            return False
        self._checked = time.monotonic()
        return True

    async def run(self, conversation_for) -> None:
        """*conversation_for(binding, chat_id, is_group)* gives the chat."""
        self.busy = True
        try:
            async with self._sessions() as db:
                rows = await due(db)
            for row, binding in rows:
                if stopping():
                    break
                await self._one(row, binding, conversation_for)
        finally:
            self.busy = False

    async def _one(self, row, binding, conversation_for) -> None:
        async with self._sessions() as db:
            user = await db.get(User, binding.user_id)
        if not user or not user.is_active:
            return
        profile_id = user.default_profile_id or DEFAULT_PROFILE_ID
        if row.launch_key != await launch_key(profile_id):
            return
        await compact(
            self._sessions,
            conversation_for(binding, row.chat_id, row.is_group),
            row.session_id,
            profile_id,
        )


async def compact(
    sessions, conversation: Conversation, session_id: str, profile_id: str
) -> None:
    """``/compact`` the stored session, once; never during a turn.

    *sessions* is the database session factory. The command is sent by
    the server on the session's own path: what a user types stays text.
    """
    if conversation.lock.locked():
        return
    async with conversation.lock:
        await conversation.close()
        conversation.told.clear()  # the summary may drop a list

        async def nothing(_task_id: str) -> None:
            pass

        session = new_session(
            conversation.key,
            token=conversation.token,
            profile_id=profile_id,
            history=[],
            on_task=nothing,
            is_group=conversation.is_group,
            resume=session_id,
        )
        done = False
        try:
            async with asyncio.timeout(COMPACT_SECONDS):
                done = await session.compact()
        except Exception:
            logger.warning('chat session not compacted', exc_info=True)
        finally:
            await session.stop()
        logger.info(
            'chat session %s compaction: %s',
            conversation.key,
            'done' if done else 'not done',
        )
        async with sessions() as db:
            row = await db.get(
                ChatSession, (conversation.binding_id, conversation.chat_id)
            )
            if row:
                # Tried once either way: the next turn starts it over.
                row.compacted_at = datetime.now(UTC).isoformat()
                await db.commit()
