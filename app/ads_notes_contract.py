"""Retracting ads-service notes when the ads skill moves.

vibe-seller agents write knowledge notes as workarounds for ads-service
bugs ("POST /facts/funnel is broken, avoid it"). The service fixes the
bug and ships a retraction list in its skill bundle
(``retractions.json``) — but nothing on this side connected the two:
a nightly catalog tidy treats such notes as ordinary store knowledge
and never consults the ads skill, so they keep steering every later
task.

The retraction is keyed to the event that makes the notes stale:
:func:`app.ads_skill.sync_bundle` installing a **new bundle version**
owes one constrained pass on its next catalog sync to ``knowledge/``
and each ads-authorized store — and to nothing else: an install with
no authorized store (never bound, or unbound from everything) owes
L2 nothing either, and an unauthorized store never owes a pass. The
pass replaces that run's tidy guidance with an exact instruction:
remove or correct ONLY a passage matching a retraction entry;
**every other passage stays byte-identical**. The debt is recorded in
server-owned ``app_settings`` (an agent cannot write it), and cleared
only when that catalog task COMPLETES — a failed run (provider out of
credits, a crash) leaves the scope owing, so the next nightly sync
retries it.

The scope's normal tidy is not skipped for the pass's night: once the
pass has ended — completed, restored or failed — the pass's pipeline
queues the plain tidy as its own run, with exactly the guidance an
install owing nothing would get (``ads_notes_tidy:<scope>`` reserves
that run's task id). Two runs, never one: a run told to tidy at the
same time as the pass could not keep the byte-identical promise — the
guard would roll the tidy's legitimate edits back.

A bundle version that did not change owes nothing, and a bundle with
no retraction list (an older service) owes nothing either: the keys
are written only by an install that carried entries. If the skill is
later unbound and removed, :func:`owed` answers False (no list on disk
to match against) and the dangling keys change no behaviour.
"""

from __future__ import annotations

import difflib
import json
import logging
from pathlib import Path
import re

from sqlalchemy import select

from app import ads_auth_state, ads_skill
from app.config import VIBE_SELLER_DIR
from app.knowledge_contract import L2_SCOPE, cleanup_scope, store_scope
from app.models.app_settings import AppSettings
from app.models.store import Store
from app.models.task import Task
from app.task_states import TaskStatus

logger = logging.getLogger(__name__)

#: ``ads_notes_retract:<scope>`` = the bundle version the scope owes a
#: retraction pass for. Same scope shape as the knowledge contract
#: (``knowledge`` / ``store:<id>``), different key family: this debt is
#: owed by the *service* moving, not by a harness upgrade.
KEY_PREFIX = 'ads_notes_retract:'

#: The plain-tidy half of a retraction pair (see :func:`mark_tidy_due`).
TIDY_KEY_PREFIX = 'ads_notes_tidy:'


def _key(scope: str) -> str:
    return f'{KEY_PREFIX}{scope}'


def retractions_text() -> str | None:
    """The installed retraction list as prompt lines, or ``None``.

    ``None`` means "no list to match against" — the skill is not
    installed, the bundle predates the list, or the file is unreadable.
    Callers treat that as "not owed": a pass with no list can only
    guess, and a guess with a byte-identical guarantee is worse than
    waiting for the next bundle.
    """
    entries = _entries()
    if not entries:
        return None
    lines = []
    for entry in entries:
        calls = ', '.join(entry.get('calls') or []) or '—'
        lines.append(
            f'- {entry.get("date", "—")} — calls: {calls} — fixed: '
            f'{entry.get("fixed", "")} — a stale note would say: '
            f'{entry.get("retracts", "")}'
        )
    return '\n'.join(lines) or None


def _entries() -> list[dict] | None:
    """The installed retraction entries, or ``None`` (see above)."""
    path = ads_skill.skill_dir() / 'retractions.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        entries = data['retractions']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(entries, list) or not entries:
        return None
    return [e for e in entries if isinstance(e, dict)] or None


async def version_installed(db, version: str) -> None:
    """A new bundle version is installed: every scope owes a pass.

    Called by :func:`app.ads_skill.sync_bundle` on its updated path —
    a version that did not change never reaches here, and a forced
    re-pull of the same version re-owes nothing (the key already names
    it). Caller commits.
    """
    if not version or retractions_text() is None:
        # Nothing to match against: an older service's bundle, or a
        # skill tree that lost its files. Owing a pass with no list
        # would only force a nightly run that cannot act.
        return
    result = await db.execute(
        select(Store.id).where(Store.ads_authorized.is_(True))
    )
    authorized = [row[0] for row in result.all()]
    if not authorized:
        # Nobody uses the ads skill here: the retraction is a non-event
        # for every scope, L2 included. (The bundle paths that reach
        # this hook guard on an authorized store anyway; the check
        # makes the invariant hold on its own, not by caller courtesy.)
        return
    scopes = [L2_SCOPE] + [store_scope(store_id) for store_id in authorized]
    for scope in scopes:
        key = _key(scope)
        row = await db.get(AppSettings, key)
        if row is None:
            db.add(AppSettings(key=key, value=version))
        elif row.value != version:
            row.value = version


async def owed(db, scope: str) -> bool:
    """Whether this scope still owes an ads-notes retraction pass.

    Three things must hold, checked at the moment a catalog run asks:

    * a retraction list is on disk — a scope whose list is gone
      (service unbound, skill removed) is not owed, whatever the
      settings row says; the pass could only guess;
    * the scope's key exists (a bundle version once changed);
    * the store is ads-authorized **now** — a consent that lapsed, was
      revoked, or was unbound between the skill update and this run
      means the store's advertising no longer goes through the API, and
      a pass on its notes is not ours to run. The key is kept, not
      dropped: a store re-authorized later still has the stale notes,
      and its next catalog run owes the pass again. For the global
      scope, at least one store must be authorized now.

    Authorization is read as :func:`app.ads_auth_state.of` states it —
    ``ok`` and ``expiring`` count (``expiring`` still works);
    ``expired``/``revoked``/``None`` do not.
    """
    if retractions_text() is None:
        return False
    row = await db.get(AppSettings, _key(scope))
    if row is None:
        return False
    if scope == L2_SCOPE:
        result = await db.execute(select(Store))
        return any(_authorized_now(store) for store in result.scalars())
    store = await db.get(Store, scope.removeprefix('store:'))
    return store is not None and _authorized_now(store)


def _authorized_now(store) -> bool:
    """Whether a store's advertising goes through the API right now."""
    return ads_auth_state.of(store)['state'] in (
        ads_auth_state.OK,
        ads_auth_state.EXPIRING,
    )


async def mark_cleaned(db, scope: str) -> None:
    """Record the pass as done. Caller commits, on COMPLETED only."""
    row = await db.get(AppSettings, _key(scope))
    if row is not None:
        await db.delete(row)


#: ``ads_notes_tidy:<scope>`` = the id of the plain-tidy task the pass
#: queues for the same night. The id is reserved (and the key written)
#: BEFORE the pass runs, so whoever starts the tidy — the task queue
#: for a store half, the L2 fanout for the global half (after the
#: night's store runs: its tidy reads every store's notes) — can find
#: it without racing the pass's end. The tidy task recognises itself
#: by comparing this value to its own id; the key is dropped when that
#: task's run ends.
def _tidy_key(scope: str) -> str:
    return f'{TIDY_KEY_PREFIX}{scope}'


async def mark_tidy_due(db, scope: str, task_id: str) -> None:
    """Reserve ``task_id`` as the scope's plain-tidy half. Caller
    commits.

    A previous pair's half that never ran is superseded here: its
    marker is about to name a different task, and a leftover PENDING
    row would otherwise run as an unguarded extra pass (its launch no
    longer recognises it as a tidy). Never two halves for one scope.
    """
    key = _tidy_key(scope)
    row = await db.get(AppSettings, key)
    if row is not None and row.value != task_id:
        leftover = await db.get(Task, row.value)
        if leftover is not None and leftover.status in (
            TaskStatus.PENDING,
            TaskStatus.QUEUED,
        ):
            leftover.status = TaskStatus.FAILED
            leftover.error = 'Superseded by a newer retraction night'
    if row is None:
        db.add(AppSettings(key=key, value=task_id))
    else:
        row.value = task_id


async def tidy_task_id(db, scope: str) -> str | None:
    """The id reserved for the scope's plain-tidy half, if any."""
    row = await db.get(AppSettings, _tidy_key(scope))
    return row.value if row is not None else None


async def clear_tidy_due(db, scope: str) -> None:
    """Drop the reservation (the tidy half's run has ended). Caller
    commits."""
    row = await db.get(AppSettings, _tidy_key(scope))
    if row is not None:
        await db.delete(row)


# ── the byte-identical guard ────────────────────────────────────────
#
# "Every other passage stays byte for byte" cannot be a promise an LLM
# makes; it has to be a check the server runs. The pass's caller
# snapshots the tier before the agent starts, and after a COMPLETED
# pass every changed line must be accounted for by a retraction entry:
# it names one of the entry's calls, or it is a heading or blank line
# (no fact to lose). Anything else — a valid note edited, an unrelated
# file touched, a file deleted with lines no entry accounts for —
# rolls the whole tier back to the snapshot and leaves the scope owing,
# so the next night retries and the log says what was refused.


def tier_root(slug: str | None) -> Path:
    """The directory a scope's pass may touch."""
    if slug is None:
        return VIBE_SELLER_DIR / 'knowledge'
    return VIBE_SELLER_DIR / 'stores' / slug


def _tier_files(slug: str | None) -> dict[str, Path]:
    """The guardable files of a tier: everything except the catalog the
    pass rebuilds and the shipped, read-only project tree."""
    root = tier_root(slug)
    if not root.is_dir():
        return {}
    out: dict[str, Path] = {}
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.name.startswith('.'):
            continue
        rel = path.relative_to(root).as_posix()
        if rel == 'CATALOG.md':
            continue
        if slug is None and rel.startswith('project/'):
            continue
        out[rel] = path
    return out


def snapshot_tier(slug: str | None) -> dict[str, str]:
    """``{relpath: content}`` before the pass runs."""
    out: dict[str, str] = {}
    for rel, path in _tier_files(slug).items():
        try:
            out[rel] = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
    return out


def _call_matchers(
    entries: list[dict],
) -> list[tuple[str, tuple[str, ...] | None]]:
    """``(route, qualifier tokens)`` for every call an entry names.

    A note names the call the way its author typed it — any method,
    bare path — so the route is matched without its method and without
    the query string. But a call that CARRIES a qualifier (``GET
    /facts/rollup?grain=placement``) must be named together with one of
    its query tokens: bare-route matching would make every note that
    so much as mentions ``/facts/rollup`` deletable under the placement
    retraction, valid ones included.
    """
    matchers: list[tuple[str, tuple[str, ...] | None]] = []
    for entry in entries:
        for call in entry.get('calls') or []:
            route, sep, query = call.split(' ', 1)[-1].partition('?')
            if not route.startswith('/'):
                continue
            qualifier = None
            if sep and query:
                tokens: set[str] = set()
                for pair in query.split('&'):
                    name, _, value = pair.partition('=')
                    if name:
                        tokens.add(name)
                    if value:
                        tokens.add(value)
                qualifier = tuple(tokens) or None
            matchers.append((route, qualifier))
    return matchers


def _passage_names_call(text: str, matchers) -> bool:
    for route, qualifier in matchers:
        if route not in text:
            continue
        if qualifier is None:
            return True
        if any(token in text for token in qualifier):
            return True
    return False


#: A numbered-list item: "1. ", "42) " …
_NUMBERED = re.compile(r'\d+[.)]\s')


def _starts_passage(stripped: str) -> bool:
    """Whether a content line begins a new passage rather than wrapping
    the previous one.

    Every list marker a notes file uses counts — ``-``, ``*``, ``+``,
    ``1.``/``1)`` — and a table row (``| … |``) is a passage of its
    own, one per row. A marker the splitter does not know would be
    treated as a wrapped continuation of the bullet above it and could
    be deleted under that bullet's call match.
    """
    if stripped.startswith(('- ', '* ', '+ ', '|')):
        return True
    return bool(_NUMBERED.match(stripped))


def _split_passages(lines: list[str]) -> list[list[str]]:
    """Content passages: a list item, table row or paragraph plus its
    wrapped continuation lines.

    Headings and blank lines are separators, not passages — they carry
    no fact, and they never make a change allowed.
    """
    passages: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith('#'):
            if current:
                passages.append(current)
            current = []
            continue
        if _starts_passage(stripped) or not current:
            if current:
                passages.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        passages.append(current)
    return passages


def _hunks_changed(before: str, now: str) -> list[list[str]]:
    """The changed runs of a diff, without context.

    Each run is one passage rather than one line: a note wraps
    mid-sentence, and the continuation line of a retracted bullet often
    carries no call name at all — a line-level guard would refuse the
    very correction the entry asks for.
    """
    hunks: list[list[str]] = []
    run: list[str] = []
    for line in difflib.unified_diff(
        before.splitlines(), now.splitlines(), n=0
    ):
        if line[:3] in ('+++', '---'):
            continue
        if line.startswith('@@'):
            if run:
                hunks.append(run)
            run = []
        elif line[:1] in '+-':
            run.append(line[1:])
    if run:
        hunks.append(run)
    return hunks


def _hunk_allowed(lines: list[str], matchers) -> bool:
    """A changed hunk is accounted for when EVERY content passage in it
    names a call an entry retracts.

    Not "any line": a hunk that deletes a whole valid section carries
    its heading and its blank lines too, and an adjacent valid bullet
    rides along with a retracted one in the same hunk — both would pass
    an any()-line check. Headings and blank lines are neutral: they
    never make a hunk allowed, and a hunk of nothing but neutral lines
    is refused — the pass has no business retitling or respacing
    anything it did not retract.
    """
    passages = _split_passages(lines)
    if not passages:
        return False
    return all(
        _passage_names_call('\n'.join(passage), matchers)
        for passage in passages
    )


def guard_violations(snapshot: dict[str, str], slug: str | None) -> list[str]:
    """Changed passages no retraction entry accounts for, if any.

    Reads the tier as it stands now and diffs it against the snapshot.
    Empty means the pass kept its promise; a non-empty result names the
    offending files and passages (for the log) and the caller restores.
    """
    entries = _entries()
    if not entries:
        return []
    matchers = _call_matchers(entries)
    violations: list[str] = []
    current: dict[str, str] = {}
    for rel, path in _tier_files(slug).items():
        try:
            current[rel] = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
    for rel, now in current.items():
        before = snapshot.get(rel)
        if before is None:
            violations.append(f'{rel}: created by the pass')
            continue
        if now == before:
            continue
        for hunk in _hunks_changed(before, now):
            if not _hunk_allowed(hunk, matchers):
                violations.append(
                    f'{rel}: {hunk[0].strip()[:80]!r} '
                    'no retraction entry accounts for'
                )
    for rel, before in snapshot.items():
        if rel in current:
            continue
        if _hunk_allowed(before.splitlines(), matchers):
            # Every passage of it was retraction-matched: deleting the
            # file is a correction, not a loss.
            continue
        violations.append(
            f'{rel}: deleted with lines no retraction entry accounts for'
        )
    return violations


def restore_tier(snapshot: dict[str, str], slug: str | None) -> None:
    """Put the tier back to the snapshot, byte for byte."""
    for rel, path in _tier_files(slug).items():
        if rel not in snapshot:
            path.unlink(missing_ok=True)
    for rel, content in snapshot.items():
        target = tier_root(slug) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')


__all__ = [
    'KEY_PREFIX',
    'TIDY_KEY_PREFIX',
    'clear_tidy_due',
    'cleanup_scope',
    'guard_violations',
    'mark_cleaned',
    'mark_tidy_due',
    'owed',
    'restore_tier',
    'retractions_text',
    'snapshot_tier',
    'store_scope',
    'tidy_task_id',
    'tier_root',
    'version_installed',
]
