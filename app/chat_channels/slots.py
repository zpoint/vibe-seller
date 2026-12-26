"""How many chats may have a turn running, and how many sessions stay up.

Separate from task concurrency: a chat agent takes no task slot, and a
running task takes none of these. Server pushes are not counted.
"""

from collections import Counter
import time

from app.chat_channels.conversation import Conversation

#: Chat turns in progress at once. Fixed: not a setting.
MAX_CHATS = 10
#: An agent session nobody used for this long is stopped.
IDLE_SECONDS = 900


class ChatSlots:
    def __init__(self):
        self._turns: Counter[str] = Counter()

    def enter(self, key: str) -> bool:
        """Count a turn of conversation *key*; False when ten other chats
        are busy. A chat already busy queues behind itself instead."""
        if not self._turns[key] and len(+self._turns) >= MAX_CHATS:
            return False
        self._turns[key] += 1
        return True

    def leave(self, key: str) -> None:
        self._turns[key] -= 1
        if self._turns[key] <= 0:
            del self._turns[key]

    def clear(self) -> None:
        self._turns.clear()


async def make_room(conversations, current: Conversation) -> None:
    """Stop the longest-idle session when the cap is reached."""
    if current.session:
        return
    live = [c for c in conversations if c.session]
    # A chat with scheduled jobs is stopped last: it is started again.
    idle = sorted(
        (c for c in live if not c.lock.locked()),
        key=lambda c: (bool(c.jobs), c.last_used),
    )
    for conversation in idle[: max(len(live) - MAX_CHATS + 1, 0)]:
        await conversation.close()


async def evict_idle(conversations) -> None:
    cutoff = time.monotonic() - IDLE_SECONDS
    for conversation in list(conversations):
        if conversation.jobs.prune() and conversation.jobs.save:
            await conversation.jobs.save()
        if (
            conversation.session
            and not conversation.lock.locked()
            and conversation.last_used < cutoff
            # Its jobs only run while the process does.
            and not conversation.jobs
        ):
            await conversation.close()
