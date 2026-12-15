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
#   4 — a passage is judged by what it says, not the file it is in:
#       facts and logs that older versions wrote into notes.md leave
#       it; an every-store fact is promoted from any file.
#   5 — a promoted every-store fact goes to its topic file, never
#       knowledge/notes.md (the user's rules for every store): filed
#       there it reads as a rule, so each store keeps its copy and the
#       promotion never completes. One more pass moves it and the
#       store copies go.
KNOWLEDGE_CONTRACT = 5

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
    path: str,
    store_slug: str | None,
    *,
    append: bool,
    reorg: bool = False,
) -> str | None:
    """Refuse a catalog run's write outside its own tier.

    The global run changes ``knowledge/`` (not the read-only
    ``knowledge/project/``) and is the only run that sees every store,
    so it owns everything shared: it promotes a fact that holds for
    every store out of ``stores/`` itself. A store's run changes only
    ``stores/<slug>/`` — the store runs go in parallel and each sees
    one store, so a store run that wrote shared notes could race
    another store's run or drop a fact another store needs. One narrow
    exception: while a scope still owes the one-time reorganisation
    (*reorg*), a store run may APPEND to a correction file under
    ``knowledge/skills/`` (its name already validated by
    ``corrections.name_error``) — that is how a ``## Skill follow-ups``
    entry reaches its correction file while the store's own notes are
    being split.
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
    if shared:
        if reorg and append and rel.startswith('knowledge/skills/'):
            return None
        if reorg and not append and rel.startswith('knowledge/skills/'):
            # The one refusal that has a legal next move on the very
            # same path — say it, or the run drops the follow-up entry
            # it is holding (observed: a store run answered with the
            # file's full content, was refused as "never writes
            # knowledge/", and deleted the entry instead).
            return (
                f'To add the entry, append it to {path} instead of '
                'rewriting the file — the reorganisation keeps '
                'existing correction files whole '
                '(append_workspace_file).'
            )
        return (
            f"A store's run never writes knowledge/; {path} is shared by "
            'every store and belongs to the global run, which is the only '
            'one that sees every store. A fact that holds for every store '
            'is promoted by the global run, not from here.'
        )
    return (
        f'This run tidies {own}; {path} belongs to another tier and is '
        'tidied by its own run.'
    )
