"""What a user sets off without the agent in between: a button, and the
confirmation of something that cannot be undone."""

import logging
import time

from fastapi import HTTPException

from app import telemetry_chat
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.chat_channels import confirm, language, resume, texts
from app.chat_channels.base import ChatAdapter, Inbound
from app.chat_channels.bindings import find_binding
from app.chat_channels.cards import (
    CONFIRM_RETRY,
    SentCard,
    click_refusal,
    fitted,
    new_card,
)
from app.chat_channels.conversation import Conversation, Turn
from app.chat_channels.delivery import post, post_card, tracked
from app.chat_channels.watch import watch_task
from app.database import async_session
from app.models.task import Task
from app.models.user import User
from app.routers.tasks_conversation import RetryRequest, retry_task

logger = logging.getLogger(__name__)

#: Typed replies that confirm, where there are no buttons (or instead).
_YES = frozenset({'确认', '确认重跑', 'confirm', 'yes'})


async def offer(manager, adapter: ChatAdapter, conversation) -> None:
    """Ask the user about what the agent's turn requested, if anything."""
    ask = confirm.to_show(conversation.key)
    if ask is None:
        return
    async with async_session() as db:
        task = await db.get(Task, ask.task_id)
    if task is None:
        confirm.take(conversation.key)
        return
    reads = await language.of(
        async_session, adapter, conversation.chat_id, conversation.sender_id
    )
    question = texts.CONFIRM_RETRY_ASK.of(reads, title=task.title)
    choices = [texts.RETRY_YES.of(reads), texts.RETRY_NO.of(reads)]
    card, listed = fitted(
        new_card(task.title, question, choices, reads), adapter
    )
    manager._cards.add(
        SentCard(
            card=card,
            platform=adapter.platform,
            chat_id=conversation.chat_id,
            binding_id=conversation.binding_id,
            task_id=task.id,
            task_title=task.title,
            key=CONFIRM_RETRY,
        )
    )
    shown = False
    try:
        shown = await post_card(
            adapter, conversation.chat_id, conversation.is_group, card
        )
    except Exception as error:
        logger.warning('%s card not sent: %s', adapter.platform, error)
    if not shown or listed:
        await post(
            adapter,
            conversation.chat_id,
            conversation.is_group,
            f'{question}\n{texts.CONFIRM_BY_TEXT.of(reads)}',
        )
    confirm.shown(conversation.key, adapter.platform, conversation.chat_id)


async def typed(manager, adapter, conversation, text: str, reads: str) -> bool:
    """True when *text* answered a pending confirmation. Anything else
    lets the request lapse and goes to the agent."""
    ask = confirm.take(conversation.key)
    if ask is None or text.strip().lower() not in _YES:
        return False
    line = await _retry(manager, conversation, ask.task_id, reads)
    await post(adapter, conversation.chat_id, conversation.is_group, line)
    return True


async def _retry(
    manager, conversation: Conversation, task_id: str, reads: str
) -> str:
    """Run the task again as the bound user; the line to tell them."""
    async with async_session() as db:
        user = await db.get(User, conversation.user_id)
        body = RetryRequest(
            profile_id=user.default_profile_id or DEFAULT_PROFILE_ID
        )
        try:
            await retry_task(task_id, body, db=db, _user=user)
        except HTTPException as refused:
            return texts.RETRY_FAILED.of(reads, error=refused.detail)
        await watch_task(
            db,
            conversation.binding_id,
            conversation.chat_id,
            conversation.is_group,
            task_id,
        )
    line = texts.RETRY_STARTED.of(reads)
    await resume.note(async_session, conversation, resume.at_now(line))
    manager._wake()
    return line


async def clicked(manager, adapter: ChatAdapter, message: Inbound) -> None:
    """A button: checked, then exactly what typing its label does."""
    # A double click must not be checked twice before the first marks
    # the card used.
    click = (message.picked.card_id, message.sender_id)
    if click in manager._clicking:
        return
    manager._clicking.add(click)
    try:
        await _clicked(manager, adapter, message)
    finally:
        manager._clicking.discard(click)


async def _clicked(manager, adapter: ChatAdapter, message: Inbound) -> None:
    sent = manager._cards.get(message.picked.card_id)

    async def say(text: str) -> None:
        await post(adapter, message.chat_id, message.is_group, text)

    reads = await language.of(
        async_session, adapter, message.chat_id, message.sender_id
    )
    async with async_session() as db:
        binding = await find_binding(db, adapter.platform, message.sender_id)
        if binding is None:
            await say(texts.NOT_BOUND.of(reads))
            return
        if (
            sent is not None
            and sent.used
            and sent.binding_id == binding.id
            and sent.chosen == message.picked.choice
        ):
            # The same click again on the option already taken (a
            # double tap, a platform retry whose second event arrives
            # after the first was handled): the card already shows it.
            return
        refusal = await click_refusal(
            db, adapter.platform, message, binding, sent, reads
        )
    if refusal:
        await say(refusal)
        return
    conversation = manager._conversation(
        binding, message.chat_id, message.is_group
    )
    confirming = sent.key == CONFIRM_RETRY
    if not confirming and not manager._slots.enter(conversation.key):
        # The card stays usable: nothing was taken from it.
        await say(texts.CHAT_LIMIT.of(reads))
        return
    sent.used = True
    sent.chosen = message.picked.choice
    # A repeat of this click is dropped above; another option is refused.
    manager._clicking.discard((message.picked.card_id, message.sender_id))
    if not confirming:
        confirm.said(adapter.platform, message.chat_id)
    choice = sent.card.choices[message.picked.choice]
    try:
        await tracked(
            adapter,
            adapter.settle_question(
                message, sent.card, texts.PICKED.of(reads, choice=choice)
            ),
        )
    except Exception as error:
        logger.warning('%s card not updated: %s', adapter.platform, error)
    if confirming:
        ask = confirm.take(conversation.key, sent.task_id)
        if ask is None:
            await say(texts.CARD_EXPIRED.of(reads))
        elif message.picked.choice:
            await say(texts.RETRY_CANCELLED.of(reads))
        else:
            await say(await _retry(manager, conversation, ask.task_id, reads))
        return
    asked = ' '.join(sent.card.text.split())
    await resume.note(
        async_session,
        conversation,
        f'The user clicked "{choice}" on the card asking "{asked}" for the '
        f'task "{sent.task_title}" (task_id {sent.task_id}); the card '
        'already shows the options; pass the choice on with '
        'answer_question, keyed by that question text.',
    )
    manager._heard[(adapter.platform, message.chat_id)] = time.monotonic()
    telemetry_chat.message_received(
        adapter.platform,
        is_group=message.is_group,
        has_file=False,
        user_id=conversation.user_id,
    )
    started = time.monotonic()
    await manager.messages.began(conversation, message.message_id)

    async def clicked_turn() -> Turn:
        async with conversation.lock:
            if conversation.closed:
                return Turn('', 'closed')
            return await manager._ask(conversation, choice, reads)

    try:
        turn = await manager._finished(clicked_turn())
    finally:
        manager._slots.leave(conversation.key)
    if conversation.closed:
        return
    with manager.delivering():
        if await manager._answer(
            adapter,
            message,
            turn.text or texts.FAILED.of(reads),
            in_reply=False,
        ):
            await manager.messages.answered(conversation, message.message_id)
    await offer(manager, adapter, conversation)
    telemetry_chat.reply_sent(
        adapter.platform,
        is_group=message.is_group,
        outcome=turn.outcome,
        seconds=time.monotonic() - started,
        sent_file=False,
    )
