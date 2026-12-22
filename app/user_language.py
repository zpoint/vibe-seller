"""A person's UI language, as their page reports it.

The language lives in the browser (the i18n choice); the page reports
it on sign-in and on every switch (``PATCH /api/auth/me/language``) so
the server can ask another service for text in it — the ads service
writes a store's mode note, a plan's approval lines and its workspace
page in the language it is sent (``lang``). The tag is kept and sent
as the page gave it: the service reads it.
"""

from __future__ import annotations

from app.config import DEFAULT_USER_ID
from app.models.user import User

#: The longest tag kept (a BCP 47 tag the page sends is far shorter).
MAX_LEN = 35


def clean(value: object) -> str | None:
    """*value* as a tag to keep and forward: trimmed and length-capped;
    None when it is not text or is empty."""
    if not isinstance(value, str):
        return None
    return value.strip()[:MAX_LEN] or None


async def of_user(db, user_id: str | None) -> str | None:
    """The language *user_id* last used, or None when unknown."""
    user = await db.get(User, user_id) if user_id else None
    return user.ui_language if user is not None else None


def params(lang: str | None) -> dict[str, str]:
    """The ``lang`` query parameter for *lang*, or none when unknown."""
    return {'lang': lang} if lang else {}


async def installation_params(db, lang: str | None) -> dict[str, str]:
    """``lang`` for text that is the installation's rather than one
    person's (a store's ads mode note, shared by every task on it): the
    language given, else the installation admin's."""
    return params(clean(lang) or await of_user(db, DEFAULT_USER_ID))
