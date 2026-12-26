"""Actions a chat agent asked for that only its user may set off.

Kept free of imports: the MCP tool records the request here and the chat
manager asks the user. Held in memory: once, and only for a while.
"""

from dataclasses import dataclass
import time

EXPIRES_SECONDS = 600


@dataclass
class Ask:
    task_id: str
    until: float
    #: (platform, chat id) the user was asked in; only an asked request can
    #: be answered. None until the question is really out.
    asked_in: tuple[str, str] | None = None
    #: A typed "yes" still answers it: nothing was said since.
    typed: bool = True


_asks: dict[str, Ask] = {}


def request(key: str, task_id: str) -> None:
    """Conversation *key*'s agent wants *task_id* run again."""
    _asks[key] = Ask(task_id, time.monotonic() + EXPIRES_SECONDS)


def to_show(key: str) -> Ask | None:
    """A request the user has not been asked about yet."""
    ask = pending(key)
    return ask if ask and ask.asked_in is None else None


def shown(key: str, platform: str, chat_id: str) -> None:
    """The question reached the chat."""
    if ask := pending(key):
        ask.asked_in = (platform, chat_id)


def said(platform: str, chat_id: str) -> None:
    """Something else was said in the chat: a typed "yes" after it answers
    that. The request's own button still says which task it means."""
    for ask in _asks.values():
        if ask.asked_in == (platform, chat_id):
            ask.typed = False


def pending(key: str) -> Ask | None:
    ask = _asks.get(key)
    if ask and ask.until < time.monotonic():
        del _asks[key]
        return None
    return ask


def take(key: str, task_id: str = '') -> Ask | None:
    """Use up the request the user was asked about (once): by its button
    (*task_id*), or by a typed answer while the question is still last."""
    ask = pending(key)
    if ask is None or ask.asked_in is None:
        return None
    if task_id and ask.task_id != task_id:
        return None
    if not task_id and not ask.typed:
        del _asks[key]
        return None
    del _asks[key]
    return ask


def clear() -> None:
    _asks.clear()
