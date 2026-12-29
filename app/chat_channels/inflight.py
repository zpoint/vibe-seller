"""What a restart must not lose or repeat.

A message being answered is noted on its chat's row and struck off once
the answer is in the chat; what is still noted when the server comes up
again was cut off, so the chat is told to send it again (never replayed:
a half-done turn may already have created a task). The result files a
report has delivered are noted on its watch, so a report cut off half way
goes on where it stopped.
"""

from contextlib import nullcontext
import json
import logging
import uuid

from sqlalchemy import select

from app.chat_channels import delivery, language, texts
from app.chat_channels.base import ChatAdapter
from app.chat_channels.conversation import Conversation
from app.models.chat_channel import ChatBinding, ChatSession, ChatWatch
from app.models.user import User

logger = logging.getLogger(__name__)

#: Message ids kept per chat to drop redeliveries.
_SEEN_LIMIT = 1000


class Messages:
    """The messages of one run of the server."""

    def __init__(self, sessions):
        self._sessions = sessions
        #: Tells this run's messages from those a restart cut off.
        self.run = uuid.uuid4().hex
        self._seen: dict[tuple[str, str], None] = {}

    def duplicate(self, platform: str, message_id: str) -> bool:
        key = (platform, message_id)
        if key in self._seen:
            return True
        self._seen[key] = None
        if len(self._seen) > _SEEN_LIMIT:
            del self._seen[next(iter(self._seen))]
        return False

    async def began(self, conversation: Conversation, message_id: str) -> None:
        await self._change(
            conversation, lambda noted: [*noted, [self.run, message_id]]
        )

    async def answered(
        self, conversation: Conversation, message_id: str
    ) -> None:
        await self._change(
            conversation,
            lambda noted: [n for n in noted if n != [self.run, message_id]],
        )

    async def _change(self, conversation: Conversation, change) -> None:
        ids = (conversation.binding_id, conversation.chat_id)
        async with conversation.row_lock, self._sessions() as db:
            row = await db.get(ChatSession, ids)
            if row is None:
                row = ChatSession(binding_id=ids[0], chat_id=ids[1], turns=0)
                row.is_group = conversation.is_group
                db.add(row)
            noted = change(json.loads(row.pending or '[]'))
            row.pending = json.dumps(noted) if noted else None
            await db.commit()

    async def tell_cut_off(
        self, adapter: ChatAdapter, hold=nullcontext
    ) -> None:
        """Tell each chat of *adapter*'s platform whose message an
        earlier run never answered. One that cannot be told now is told
        at the next connection. *hold* wraps the send and its record
        (``ChatManager.delivering``), so a shutdown never cuts them."""
        query = (
            select(ChatSession, ChatBinding, User)
            .join(ChatBinding, ChatBinding.id == ChatSession.binding_id)
            .join(User, User.id == ChatBinding.user_id)
            .where(
                ChatBinding.platform == adapter.platform,
                ChatSession.pending.is_not(None),
            )
        )
        async with self._sessions() as db:
            found = (await db.execute(query)).all()
        for row, binding, user in found:
            noted = json.loads(row.pending)
            mine = [n for n in noted if n[0] == self.run]
            if len(mine) == len(noted) or not user.is_active:
                continue
            reads = await language.of(
                self._sessions, adapter, row.chat_id, binding.external_id
            )
            with hold():
                try:
                    await delivery.post(
                        adapter,
                        row.chat_id,
                        row.is_group,
                        texts.CUT_OFF.of(reads),
                    )
                except Exception as error:
                    logger.warning(
                        '%s cut-off note: %s', adapter.platform, error
                    )
                    continue
                async with self._sessions() as db:
                    fresh = await db.get(ChatSession, (binding.id, row.chat_id))
                    if fresh is None:
                        continue
                    left = [
                        n
                        for n in json.loads(fresh.pending or '[]')
                        if n[0] == self.run
                    ]
                    fresh.pending = json.dumps(left) if left else None
                    await db.commit()


def draft_of(watch: ChatWatch, key: str) -> delivery.Undelivered:
    """A report's draft, with the files an earlier run already sent."""
    draft = delivery.Undelivered()
    noted = json.loads(watch.files_sent or '{}')
    if noted.get('for') == [watch.created_at, key]:
        draft.done = set(noted['done'])
        draft.names = noted['names']
    return draft


async def note_files(
    sessions,
    watch_id: str,
    created_at: str,
    key: str,
    draft: delivery.Undelivered,
) -> None:
    async with sessions() as db:
        row = await db.get(ChatWatch, watch_id)
        if row and row.created_at == created_at:
            row.files_sent = json.dumps({
                'for': [created_at, key],
                'done': sorted(draft.done),
                'names': draft.names,
            })
            await db.commit()
