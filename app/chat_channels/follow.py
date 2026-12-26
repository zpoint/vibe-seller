"""What a chat's own scheduled jobs need from the server.

The CLI fires them; the server forwards what such a turn says to the
chat, reads its tasks back into the session when they end, and keeps a
process for as long as the person may use it. A job that cannot run, or
will not run again, is said in the chat.
"""

import asyncio
from functools import partial
import logging

from sqlalchemy import select

from app.ai.profiles import DEFAULT_PROFILE_ID
from app.chat_channels import delivery, errors, language, resume, texts
from app.chat_channels.agent import SILENT, new_session
from app.chat_channels.bindings import find_binding, is_deactivated
from app.chat_channels.conversation import Conversation
from app.chat_channels.registry import ADAPTERS
from app.chat_channels.stopping import stopping
from app.chat_channels.watch import Family, result_files, watch_task
from app.models.chat_channel import ChatBinding, ChatSession, ChatWatch
from app.models.user import User

logger = logging.getLogger(__name__)

#: How much of a job's prompt names it to the user.
_JOB_NAME_CHARS = 80


def attach(manager, conversation: Conversation) -> None:
    """Wire a chat's jobs to where they are sent and stored."""

    async def on_wake(text: str) -> None:
        # Spawned: a send is retried for minutes, and this is called
        # from the loop that reads the session.
        manager._spawn(post(manager, conversation, text))

    async def on_own_task(task_id: str) -> None:
        async with manager.sessions() as db:
            await watch_task(
                db,
                conversation.binding_id,
                conversation.chat_id,
                conversation.is_group,
                task_id,
                own=True,
            )
        manager._wake()

    conversation.on_wake = on_wake
    conversation.on_own_task = on_own_task
    conversation.on_wake_failed = partial(failed, manager, conversation)
    conversation.on_jobs_dropped = partial(dropped, manager, conversation)
    conversation.jobs.save = partial(save_jobs, manager, conversation)


async def post(manager, conversation: Conversation, text: str) -> None:
    """Put what a scheduled turn, or the server about one, said into its
    chat."""
    if conversation.closed or text.strip() in ('', SILENT):
        return
    for delay in (0, *delivery.SEND_RETRY_SECONDS):
        await asyncio.sleep(delay)
        if stopping() or conversation.closed:
            return
        async with manager.sessions() as db:
            if await is_deactivated(
                db, conversation.platform, conversation.sender_id
            ):
                return
        channel = manager._channels.get(conversation.platform)
        if channel is None:
            continue
        try:
            await delivery.post(
                channel.adapter,
                conversation.chat_id,
                conversation.is_group,
                text,
            )
            return
        except Exception as error:
            logger.warning('scheduled message not sent: %s', error)
    logger.error('scheduled message given up')


async def _reads(manager, conversation: Conversation) -> str:
    """The language of the server's own lines in this chat."""
    channel = manager._channels.get(conversation.platform)
    return await language.of(
        manager.sessions,
        channel.adapter if channel else ADAPTERS[conversation.platform],
        conversation.chat_id,
        conversation.sender_id,
    )


async def _tell(
    manager, conversation: Conversation, line: str, facts: str = ''
) -> None:
    """Send a server line, and have the session know it (with *facts*)."""
    await resume.note(
        manager.sessions,
        conversation,
        resume.at_now('\n'.join(filter(None, [line, facts]))),
    )
    manager._spawn(post(manager, conversation, line))


async def failed(
    manager, conversation: Conversation, category: str, error: str
) -> None:
    """Say that a scheduled turn did not run; the same kind of failure
    only now and then."""
    logger.warning(
        'chat %s: scheduled turn failed (%s)', conversation.key, category
    )
    if not conversation.jobs or not conversation.jobs.tell(category):
        return
    if conversation.jobs.save:
        await conversation.jobs.save()
    reads = await _reads(manager, conversation)
    reason = (
        errors.sentence(category, reads)
        or errors.safe_detail(error)
        or errors.AI_ERRORS['unknown'].of(reads)
    )
    await _tell(
        manager, conversation, texts.JOB_FAILED.of(reads, reason=reason)
    )


async def dropped(
    manager, conversation: Conversation, jobs: dict, reason: texts.Line
) -> None:
    """Say which follow-ups ended, and why."""
    logger.warning('chat %s: scheduled jobs dropped', conversation.key)
    reads = await _reads(manager, conversation)
    names = '\n'.join(
        f'- {errors.safe_detail(job["prompt"], _JOB_NAME_CHARS)}'
        for job in jobs.values()
    )
    prompts = '\n'.join(
        f'Prompt of a stopped job: {job["prompt"]}' for job in jobs.values()
    )
    line = texts.JOBS_STOPPED.of(reads, reason=reason.of(reads), jobs=names)
    await _tell(manager, conversation, line, prompts)


async def save_jobs(manager, conversation: Conversation) -> None:
    ids = (conversation.binding_id, conversation.chat_id)
    async with conversation.row_lock, manager.sessions() as db:
        row = await db.get(ChatSession, ids)
        if row is None:
            row = ChatSession(binding_id=ids[0], chat_id=ids[1], turns=0)
            row.is_group = conversation.is_group
            db.add(row)
        row.jobs = conversation.jobs.dumps()
        await db.commit()


async def _profile(manager, user_id: str) -> str:
    async with manager.sessions() as db:
        user = await db.get(User, user_id)
    return (user and user.default_profile_id) or DEFAULT_PROFILE_ID


async def sweep(manager) -> None:
    """No process outlives the person's right to use it: a deactivated or
    unlinked account's jobs stop firing. Nor the settings its jobs run
    under."""
    for conversation in list(manager._conversations.values()):
        if conversation.closed or not conversation.session:
            continue
        async with manager.sessions() as db:
            binding = await find_binding(
                db, conversation.platform, conversation.sender_id
            )
            live = binding and binding.id == conversation.binding_id
            gone = not live and not await db.get(
                ChatBinding, conversation.binding_id
            )
        if gone:
            await manager.forget(conversation.binding_id)
        elif not live:
            # Deactivated: the jobs stay stored for when they are back.
            await conversation.close()
        elif conversation.jobs and not conversation.lock.locked():
            key = await resume.launch_key(
                await _profile(manager, conversation.user_id)
            )
            if key != conversation.launch:
                await conversation.close()
                await conversation.drop_jobs(texts.JOBS_SETTINGS)


async def retire(manager, platform: str) -> None:
    """The bot's credentials changed: no chat resumes what the old ones
    started."""
    for conversation in list(manager._conversations.values()):
        if conversation.platform == platform and conversation.jobs:
            await conversation.close()
            await conversation.drop_jobs(texts.JOBS_SETTINGS)


async def adopt(manager, db, platform: str) -> None:
    """Load into memory every chat of *platform* whose stored row has
    jobs, so that dropping the rows can still tell each chat."""
    rows = (
        await db.execute(
            select(ChatSession, ChatBinding)
            .join(ChatBinding, ChatBinding.id == ChatSession.binding_id)
            .where(
                ChatBinding.platform == platform,
                ChatSession.jobs.is_not(None),
            )
        )
    ).all()
    for row, binding in rows:
        conversation = manager._conversation(binding, row.chat_id, row.is_group)
        if not conversation.jobs:
            conversation.jobs.load(row.jobs)


async def rearm(manager) -> None:
    """Give every chat with a job, and no process, its session back."""
    async with manager.sessions() as db:
        rows = (
            await db.execute(
                select(ChatSession, ChatBinding)
                .join(ChatBinding, ChatBinding.id == ChatSession.binding_id)
                .where(ChatSession.jobs.is_not(None))
            )
        ).all()
    for row, binding in rows:
        conversation = manager._conversation(binding, row.chat_id, row.is_group)
        if stopping() or conversation.closed or conversation.lock.locked():
            continue
        session = conversation.session
        if session and session.running:
            continue
        async with conversation.lock:
            try:
                await _start(manager, conversation, row, binding)
            except Exception as error:
                logger.exception('chat session not resumed for its jobs')
                await failed(manager, conversation, 'unknown', str(error))


async def _start(
    manager, conversation: Conversation, row: ChatSession, binding: ChatBinding
) -> None:
    died = conversation.session
    await conversation.close()
    async with manager.sessions() as db:
        live = await find_binding(db, binding.platform, binding.external_id)
    if not live or live.id != binding.id:
        return
    profile_id = await _profile(manager, binding.user_id)
    conversation.jobs.load(row.jobs)
    conversation.jobs.prune()
    conversation.launch = await resume.launch_key(profile_id)
    # A session that ended without a word cannot be resumed; one stored
    # under another profile or model is not either.
    if died and died.resumed_only:
        await conversation.drop_jobs(texts.JOBS_LOST)
    elif row.launch_key != conversation.launch:
        await conversation.drop_jobs(texts.JOBS_SETTINGS)
    if not conversation.jobs:
        await save_jobs(manager, conversation)
        return

    session = new_session(
        conversation.key,
        token=conversation.token,
        profile_id=profile_id,
        history=[],
        on_task=_nothing,
        is_group=conversation.is_group,
        resume=row.session_id,
        jobs=conversation.jobs,
        on_wake=conversation.on_wake,
        on_own_task=conversation.on_own_task,
        on_wake_failed=conversation.on_wake_failed,
    )
    conversation.session = session
    await session.listen()
    logger.info('chat session %s resumed for its jobs', conversation.key)


async def _nothing(_task_id: str) -> None:
    pass


async def _no_list(_told: dict) -> str:
    return ''


def _ended(found: Family) -> str:
    task = found.subject
    return (
        f'[Vibe Seller notice] The task "{task.title}" (task_id {task.id}), '
        'which your scheduled check started or steered, is now '
        f'{task.status}. The user did not send this and has not seen the '
        'task: read it with get_task. The chat posts what this turn says '
        f'as it is; an answer of exactly {SILENT} posts nothing, which is '
        'right when there is nothing the user has not already heard — '
        'including when the chat already showed a question or progress of '
        'another task. When the news is what the user was waiting for, '
        'call CronDelete and say the news.'
    )


async def read_back(
    manager,
    conversation: Conversation,
    watch: ChatWatch,
    found: Family,
    reads: str,
) -> bool:
    """A task of a scheduled check ended: the chat's own session reads it
    now, not at the next run, and says what is news. False when it has
    to be tried again."""
    done = await _read_back(manager, conversation, watch, found, reads)
    if done:
        async with manager.sessions() as db:
            row = await db.get(ChatWatch, watch.id)
            if row and row.created_at == watch.created_at:
                await db.delete(row)
                await db.commit()
    return done


async def _read_back(
    manager,
    conversation: Conversation,
    watch: ChatWatch,
    found: Family,
    reads: str,
) -> bool:
    async with conversation.lock:
        if conversation.closed or stopping():
            return False
        turn = await resume.ask(
            manager.sessions,
            conversation,
            language.worded_in(_ended(found), reads),
            profile_id=await _profile(manager, conversation.user_id),
            on_task=_nothing,
            task_list=_no_list,
        )
    if turn.category:
        await failed(manager, conversation, turn.category, turn.detail)
        return True
    if turn.text.strip() in ('', SILENT):
        return True
    await post(manager, conversation, turn.text)
    channel = manager._channels.get(conversation.platform)
    async with manager.sessions() as db:
        files = await result_files(db, watch.task_id, watch.created_at)
    if channel and files:

        async def sent() -> None:
            pass

        await delivery.send_results(
            channel.adapter,
            watch,
            files,
            delivery.Undelivered(),
            reads,
            sent,
        )
    return True
