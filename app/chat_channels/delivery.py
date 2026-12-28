"""Moving things in and out of a chat, so that nothing is lost quietly."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import logging

from app.chat_channels import confirm, texts
from app.chat_channels.base import (
    SEND_PERMISSION_DENIED,
    Attachment,
    Card,
    ChatAdapter,
    Inbound,
    SendRefused,
)
from app.chat_channels.conversation import (
    PENDING_FILES,
    Conversation,
    FileTooLarge,
)
from app.chat_channels.stopping import stopping
from app.chat_channels.watch import ResultFile
from app.models.chat_channel import ChatWatch
from app.uploads import ATTACHMENT_MAX_UPLOAD_BYTES

logger = logging.getLogger(__name__)

#: Waits before an answer whose send failed is tried again.
SEND_RETRY_SECONDS = (1, 5, 15, 30, 60, 120, 300)


def _note(adapter: ChatAdapter, code: str | None) -> None:
    if adapter.on_send is not None:
        adapter.on_send(code)


async def tracked(adapter: ChatAdapter, send):
    """Await one outbound send, telling the manager whether the platform
    refused it (a :class:`SendRefused` code) or it succeeded (``None``)."""
    try:
        result = await send
    except SendRefused as error:
        _note(adapter, error.code)
        raise
    _note(adapter, None)
    return result


def note_send(channel, code: str | None) -> None:
    """A send was refused (*code*) or succeeded (``None``): a connected
    row shows the refused send and clears it once a later send gets
    through."""
    if channel.state != 'connected':
        return
    if code:
        channel.error = code
    elif channel.error == SEND_PERMISSION_DENIED:
        channel.error = None


async def take_files(
    adapter: ChatAdapter,
    conversation: Conversation,
    attachments: tuple[Attachment, ...],
    language: str,
) -> tuple[list[str], list[str]]:
    """Download a message's files into *conversation*: the names kept,
    and what to tell the user about the others."""
    names, problems, dropped = [], [], []
    for attachment in attachments:
        try:
            name, data = await adapter.download_named(attachment)
        except Exception as error:
            logger.warning('%s file not received: %s', adapter.platform, error)
            problems.append(
                texts.FILE_FAILED.of(language, name=attachment.name)
            )
            continue
        try:
            dropped += conversation.add_file(name, data)
        except FileTooLarge:
            limit = ATTACHMENT_MAX_UPLOAD_BYTES // 1024**2
            problems.append(
                texts.FILE_TOO_LARGE.of(language, name=name, limit=limit)
            )
            continue
        names.append(name)
    if dropped:
        problems.append(
            texts.FILES_DROPPED.of(
                language, limit=PENDING_FILES, names=', '.join(dropped)
            )
        )
        names = [n for n in names if n not in dropped]
    return names, problems


async def post(
    adapter: ChatAdapter, chat_id: str, is_group: bool, text: str
) -> None:
    """Every message the server puts into a chat goes through this module:
    a confirmation asked before it has lapsed."""
    await tracked(adapter, adapter.send(chat_id, is_group, text))
    confirm.said(adapter.platform, chat_id)


async def post_card(
    adapter: ChatAdapter, chat_id: str, is_group: bool, card: Card
) -> bool:
    try:
        shown = await adapter.send_question(chat_id, is_group, card)
    except SendRefused as error:
        _note(adapter, error.code)
        raise
    if shown:
        _note(adapter, None)
        confirm.said(adapter.platform, chat_id)
    return shown


async def try_reply(
    adapter: ChatAdapter, message: Inbound, text: str, *, final: bool
) -> bool:
    try:
        await tracked(adapter, adapter.reply(message, text, final=final))
        confirm.said(adapter.platform, message.chat_id)
    except Exception as error:
        logger.warning('%s reply failed: %s', adapter.platform, error)
        return False
    return True


async def send_until_sent(
    current: Callable[[], ChatAdapter], message: Inbound, text: str
) -> bool:
    """Send *text* to *message*'s chat, again until the bot is back;
    *current* gives the adapter connected now."""
    for delay in (0, *SEND_RETRY_SECONDS):
        if stopping():
            return False
        await asyncio.sleep(delay)
        adapter = current()
        try:
            await post(adapter, message.chat_id, message.is_group, text)
            return True
        except Exception as error:
            logger.warning('%s answer not sent: %s', adapter.platform, error)
    logger.error('chat answer given up')
    return False


@dataclass
class Undelivered:
    """A task report not yet through: what need not be redone."""

    #: Positions of the result files already dealt with, and the names of
    #: those in the chat.
    done: set[int] = field(default_factory=set)
    names: list[str] = field(default_factory=list)
    answer: str | None = None
    outcome: str = 'ok'
    attempts: int = 0
    not_before: float = 0


async def send_results(
    adapter: ChatAdapter,
    watch: ChatWatch,
    files: list[ResultFile],
    draft: Undelivered,
    language: str,
    sent: Callable[[], Awaitable[None]],
) -> None:
    """Send the task's result files that are not in the chat yet; *sent*
    notes each as it goes."""
    for index, item in enumerate(files):
        if index in draft.done:
            continue
        if item.data is not None:
            try:
                await tracked(
                    adapter,
                    adapter.send_file(
                        watch.chat_id, watch.is_group, item.name, item.data
                    ),
                )
                confirm.said(adapter.platform, watch.chat_id)
                draft.done.add(index)
                draft.names.append(item.name)
                await sent()
                continue
            except Exception as error:
                logger.warning('%s file not sent: %s', adapter.platform, error)
        text = texts.FILE_NOT_SENT.of(language, name=item.name)
        await post(adapter, watch.chat_id, watch.is_group, text)
        draft.done.add(index)
        await sent()
