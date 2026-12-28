"""The chat a chat MCP call belongs to, and what that chat may be told.

The chat agent's MCP config names its conversation in a request header
(``words.HEADER``): the conversation's key, or that key with ``notice``
for the short-lived turn that words a server notice. The endpoint
resolves the live conversation once per tool call and holds it for the
call, so a tool that answers a miss in a chat can speak about this
conversation's own ids instead of a listing the calling session may not
have (a wording turn has only the read tools), and can say what became
of a question the user answered on a card.

``manager`` registers its live conversations here (``track`` /
``untrack``): the chat package imports the MCP package, so this module
cannot import the manager back.
"""

from contextvars import ContextVar

from app.chat_channels import ledger, words
from app.database import async_session

#: ``Conversation`` of the tool call being served, or None.
_current: ContextVar = ContextVar('chat_conversation', default=None)
#: Suffix of a notice-wording session's key (``Conversation.word_notice``).
_NOTICE = 'notice'
#: Live conversations by their session key, kept by the manager.
_live: dict[str, object] = {}
#: The database session factory; the manager sets its own.
_sessions = async_session


def use_sessions(factory) -> None:
    """Query through *factory* (the manager's, which tests replace)."""
    global _sessions
    _sessions = factory


def track(conversation) -> None:
    """Route *conversation*'s session keys to it while it lives."""
    _live[conversation.key] = conversation


def untrack(conversation) -> None:
    _live.pop(conversation.key, None)


def forget_all() -> None:
    _live.clear()


def conversation_of(request):
    """The live conversation whose session made *request*, or None."""
    if request is None:
        return None
    raw = request.headers.get(words.HEADER, '')
    if not raw:
        return None
    key = raw[: -len(_NOTICE)] if raw.endswith(_NOTICE) else raw
    return _live.get(key)


def bind(request):
    """Hold *request*'s conversation for this tool call; returns the token
    ``release`` takes."""
    return _current.set(conversation_of(request))


def release(token) -> None:
    _current.reset(token)


def current():
    """The conversation of the tool call being served, or None."""
    return _current.get()


def staged_files() -> list[str]:
    """``name: upload_id`` for the files this chat has staged."""
    conversation = current()
    if conversation is None:
        return []
    return [
        f'{pending.name}: {pending.upload_id}'
        for pending in conversation.files
        if pending.upload_id
    ]


async def chat_tasks() -> list[tuple[str, str]]:
    """``(task_id, title)`` of the tasks this chat follows, newest first."""
    conversation = current()
    if conversation is None:
        return []
    async with _sessions() as db:
        return await ledger.titles(
            db,
            conversation.binding_id,
            conversation.chat_id,
            is_group=conversation.is_group,
        )


def nearest_task(wanted: str, tasks: list[tuple[str, str]]) -> str:
    """The id in *tasks* a mistyped *wanted* was most likely meant to be;
    '' when none starts alike enough to guess."""
    given = wanted.strip().lower().replace('-', '')
    best, score = '', 0
    for task_id, _title in tasks:
        candidate = task_id.lower().replace('-', '')
        shared = 0
        for one, other in zip(given, candidate, strict=False):
            if one != other:
                break
            shared += 1
        if shared > score:
            best, score = task_id, shared
    return best if score >= 8 else ''
