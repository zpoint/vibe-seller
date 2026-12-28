"""Which language the server's own lines are in: the one the person
writes in that chat. Kept in the database, so a report sent after a
restart is still in it."""

from datetime import UTC, datetime
import re

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat_channels.base import ChatAdapter, Inbound
from app.models.chat_channel import ChatLanguage

_CHINESE = re.compile(r'[\u3400-\u9fff]')
#: Not words of the writer's: mentions and one-time codes.
_NOISE = re.compile(r'@\S+|\bVS-\w+', re.IGNORECASE)
_WORD = re.compile(r'[A-Za-z]{2,}')


def _detect(text: str) -> tuple[str, bool]:
    """(language, sure). '' when the text shows none. A lone Latin word
    ("ok", "confirm") is typed by Chinese writers too: not sure."""
    text = _NOISE.sub(' ', text)
    if _CHINESE.search(text):
        return 'zh', True
    words = len(_WORD.findall(text))
    return ('en' if words else ''), words > 1


def read(text: str, fallback: str) -> str:
    """The language of *text* alone, for someone not bound: nothing is
    stored about them."""
    return _detect(text)[0] or fallback


def worded_in(notice: str, language: str) -> str:
    """A server notice saying which language to word it in: it is in
    English itself, and the agent may have no history to go by."""
    name = 'Chinese' if language == 'zh' else 'English'
    return f'{notice}\nThe user writes in {name}: word it in that language.'


def writes_in(language: str) -> str:
    """Which language the user writes in, for a turn about to reply.

    The chat's agent is told what the server already knows, as the
    notice turns are: a short message ("AE", a file) or a page of
    examples in another language is no language to go by."""
    name = 'Chinese' if language == 'zh' else 'English'
    return f'The user writes in {name}: reply in that language.'


async def of(
    sessions: async_sessionmaker[AsyncSession],
    adapter: ChatAdapter,
    chat_id: str,
    sender_id: str,
) -> str:
    """What *sender_id* writes in this chat; else what the chat last saw;
    else the platform's default."""
    async with sessions() as db:
        rows = await db.scalars(
            select(ChatLanguage)
            .where(
                ChatLanguage.platform == adapter.platform,
                ChatLanguage.chat_id == chat_id,
            )
            .order_by(ChatLanguage.seen_at.desc())
        )
        rows = list(rows)
    for row in rows:
        if row.sender_id == sender_id:
            return row.language
    return rows[0].language if rows else adapter.default_language


async def heard(
    sessions: async_sessionmaker[AsyncSession],
    adapter: ChatAdapter,
    message: Inbound,
) -> str:
    """Note what *message* is written in; the language to answer it in."""
    found, sure = _detect(message.text)
    if found:
        row = insert(ChatLanguage).values(
            platform=adapter.platform,
            chat_id=message.chat_id,
            sender_id=message.sender_id,
            language=found,
            seen_at=datetime.now(UTC).isoformat(),
        )
        keys = ['platform', 'chat_id', 'sender_id']
        if sure:
            row = row.on_conflict_do_update(
                index_elements=keys,
                set_={'language': found, 'seen_at': row.excluded.seen_at},
            )
        else:
            row = row.on_conflict_do_nothing(index_elements=keys)
        async with sessions() as db:
            await db.execute(row)
            await db.commit()
    return await of(sessions, adapter, message.chat_id, message.sender_id)
