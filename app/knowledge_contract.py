"""Where an install's knowledge stands, and what a catalog run may write.

The nightly catalog sync visits every tier: the global run keeps
``knowledge/`` tidy (not the read-only ``knowledge/project/``), one run
per store keeps ``stores/<slug>/`` tidy, and each then rebuilds its
catalog. When an upgrade changes where knowledge belongs, a scope whose
recorded contract is older than :data:`KNOWLEDGE_CONTRACT` gets a
one-time reorganisation instruction and runs even if nothing changed.
The contract is recorded only when that task COMPLETES — a failed run
(provider out of credits, a crash) leaves the scope behind, so the next
catalog sync runs it again.

The recorded values live in ``app_settings`` (server-owned; an agent
cannot write them). Scopes with no record fall back to the install's
floor, which boot writes once (``database.init_db``): the current
contract on a fresh install (nothing to reorganise), 1 on an install
that existed before it. No floor at all means nothing is owed.
"""

from __future__ import annotations

import logging
import posixpath

from app.models.app_settings import AppSettings

logger = logging.getLogger(__name__)

# Bump when a harness change makes notes written before it misleading
#   2 — reviewer/reflection removed; ad checks read TSVs; approval
#       freezes at the execute declaration.
#   3 — notes split into topic files; built-in skill follow-ups move to
#       knowledge/skills/ correction files.
KNOWLEDGE_CONTRACT = 3

FLOOR_KEY = 'knowledge_contract:floor'
L2_SCOPE = 'knowledge'


def store_scope(store_id: str) -> str:
    return f'store:{store_id}'


def cleanup_scope(store_id: str | None) -> str:
    """The scope a catalog task covers: L2 without a store, else L3."""
    return L2_SCOPE if store_id is None else store_scope(store_id)


def _key(scope: str) -> str:
    return f'knowledge_contract:{scope}'


async def _int_setting(db, key: str) -> int | None:
    row = await db.get(AppSettings, key)
    try:
        return int(row.value) if row is not None else None
    except (TypeError, ValueError):
        return None


async def recorded(db, scope: str) -> int:
    """The contract this scope's knowledge was last cleaned to."""
    value = await _int_setting(db, _key(scope))
    if value is not None:
        return value
    floor = await _int_setting(db, FLOOR_KEY)
    return floor if floor is not None else KNOWLEDGE_CONTRACT


async def needs_cleanup(db, scope: str) -> bool:
    return await recorded(db, scope) < KNOWLEDGE_CONTRACT


async def mark_cleaned(db, scope: str) -> None:
    """Record the scope as clean. Caller commits."""
    key = _key(scope)
    row = await db.get(AppSettings, key)
    if row is None:
        db.add(AppSettings(key=key, value=str(KNOWLEDGE_CONTRACT)))
    else:
        row.value = str(KNOWLEDGE_CONTRACT)


def tier_error(
    path: str, store_slug: str | None, *, append: bool
) -> str | None:
    """Refuse a catalog run's write outside its own tier.

    The global run changes ``knowledge/`` (not the read-only
    ``knowledge/project/``). A store's run changes ``stores/<slug>/``
    and may only APPEND to ``knowledge/``: the store runs go in
    parallel, and each sees one store, so a store run that edited or
    cut shared notes could race another store's run or drop a fact
    another store needs. What it appends, the next global run tidies.
    """
    # Normalised first: a prefix check on the raw string is escaped by
    # `stores/<slug>/../<other>/notes.md`. Compared case-insensitively:
    # the default macOS filesystem treats `Stores/` as `stores/`.
    rel = posixpath.normpath(path).lower()
    if rel.startswith('../') or rel == '..' or posixpath.isabs(rel):
        rel = ''
    shared = rel.startswith('knowledge/') and not rel.startswith(
        'knowledge/project/'
    )
    if store_slug is None:
        if shared:
            return None
        return (
            f'This run tidies knowledge/ (not knowledge/project/); {path} '
            "belongs to a store and is tidied by that store's run."
        )
    own = f'stores/{store_slug}/'
    if rel.startswith(own.lower()):
        return None
    if rel == 'knowledge/notes.md':
        # The rules the user set for EVERY store. A store's run tidies one
        # store and never learns such a rule; observed: a store run
        # appended another store's rule here, making it every store's.
        return (
            'knowledge/notes.md holds the rules the user set for every '
            "store; a store's run never adds to it. A rule the user set for "
            f"a store stays in that store's notes.md ({own}notes.md here)."
        )
    if shared:
        if append:
            return None
        return (
            f"This store's run only appends to knowledge/; {path} is "
            'shared by every store, and the global run tidies it. Append '
            'what belongs there with vibe_seller_append_workspace_file.'
        )
    return (
        f'This run tidies {own} and appends to knowledge/; {path} belongs '
        'to another tier and is tidied by its own run.'
    )
