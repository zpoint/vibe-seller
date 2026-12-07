"""What a task agent may do to the shared workspace files.

Observed on a production install (Nov–Dec 2026, one model, three
scheduled tasks): the agent's only write tool replaced a file WHOLE, so
an agent that meant to ADD a few lines rewrote a 1,700-line shared
``knowledge/notes.md`` with just its new section, cut a store's notes
from 187 lines to 14 (never restored), and "tried the tool" by writing
``test`` over a 1,900-line store notes file. A tool that can only
replace makes every addition a full retype.

The tools are CRUD, so a change never has to retype the file:

- **append** adds to the end of a file and never touches what is there;
- **edit** replaces one exact passage (it must match once, or the call
  says how often it matched);
- **delete-lines** drops numbered lines (the line count the caller read
  guards against a file that changed since);
- **write** writes a whole file;
- **delete** removes one knowledge file whose passages were moved out.

One rule is enforced (user decision 2026-12-02): the SYSTEM files
(:data:`SYSTEM_FILE_RE` — the files vibe-seller creates and every task
relies on) are never deleted by an agent nor left empty, and an agent
deletes only files under ``stores/`` and ``knowledge/``, never a
directory. A whole-file
write that replaces a note with something short is NOT refused — an
agent that insists may overwrite, and every write is committed, so the
history has the old version. Nothing here applies to a person editing
in the UI: the routes enforce it only for a write that carries a task
id.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import posixpath
import re

#: The files vibe-seller creates and every task relies on.
SYSTEM_FILE_RE = re.compile(
    r'^(?:knowledge/(?:notes|CATALOG)\.md'
    r'|stores/[^/]+/(?:notes\.md|STORE\.md|CATALOG\.md|logistics\.md'
    r'|metadata\.json|browser-routing\.md))$'
)

EMPTY_DENY = (
    '`{path}` is one of the workspace system files: it is never deleted '
    'or emptied. Remove the outdated passages with '
    'vibe_seller_delete_workspace_lines and keep the rest.'
)


def normalize(path: str) -> str:
    """A workspace-relative spelling, tidied (no filesystem access)."""
    rel = posixpath.normpath(path.replace('\\', '/'))
    return rel.lstrip('/')


def canonical(root: Path, path: str) -> str:
    """The workspace-relative path of the FILE *path* lands on.

    Every rule here compares this, never the caller's spelling: an
    absolute path, ``./`` or ``//`` names the same file and must meet
    the same rules (filesystem access — call it off the event loop).
    """
    try:
        resolved = (root / path).resolve()
        return resolved.relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return normalize(path)


def is_system_file(path: str) -> bool:
    return bool(SYSTEM_FILE_RE.match(normalize(path)))


def line_count(text: str) -> int:
    """Lines as a reader numbers them (a final newline ends a line)."""
    if not text:
        return 0
    lines = text.split('\n')
    if text.endswith('\n'):
        lines = lines[:-1]
    return len(lines)


def empty_error(path: str, new: str) -> str | None:
    """Refuse leaving a system file empty."""
    if is_system_file(path) and not new.strip():
        return EMPTY_DENY.format(path=normalize(path))
    return None


def delete_error(path: str) -> str | None:
    """Refuse an agent deleting anything but one knowledge file.

    Knowledge is reorganised by moving passages to the file for their
    topic; the file left behind may then be deleted. A system file, a
    path outside ``stores/`` and ``knowledge/`` (the run data under
    ``store-data/``, the skills, the app's own files) and the shipped
    ``knowledge/project/`` are never deleted by an agent.
    """
    rel = normalize(path)
    if is_system_file(rel):
        return (
            f'`{rel}` is one of the workspace system files: it is never '
            'deleted. Remove the outdated passages and keep the file.'
        )
    if rel.startswith('knowledge/project/') or not (
        rel.startswith('stores/') or rel.startswith('knowledge/')
    ):
        return (
            f'`{rel}` is not a knowledge file: an agent deletes only files '
            'under stores/ and knowledge/ (not knowledge/project/).'
        )
    return None


def appended(old: str | None, addition: str) -> str:
    """*old* with *addition* after it, on lines of its own."""
    old = old or ''
    if old and not old.endswith('\n'):
        old += '\n'
    if addition and not addition.endswith('\n'):
        addition += '\n'
    return old + addition


def edited(
    path: str, old: str, old_string: str, new_string: str, replace_all: bool
) -> str:
    """*old* with *old_string* replaced; ``ValueError`` names the problem."""
    rel = normalize(path)
    if not old_string:
        raise ValueError(
            'old_string is required. To add text, use '
            'vibe_seller_append_workspace_file.'
        )
    if old_string == new_string:
        raise ValueError('old_string and new_string are the same.')
    found = old.count(old_string)
    if found == 0:
        raise ValueError(
            f'The text to replace is not in `{rel}`. Read the file again: '
            'old_string must match it exactly, spaces and line breaks '
            'included.'
        )
    if found > 1 and not replace_all:
        raise ValueError(
            f'The text to replace appears {found} times in `{rel}`. Include '
            'more of the surrounding lines so it matches once, or set '
            'replace_all to change every one.'
        )
    return old.replace(old_string, new_string)


_LOCKS: dict[str, asyncio.Lock] = {}


def path_lock(resolved: str) -> asyncio.Lock:
    """One lock per file: a read-modify-write (append, edit, line
    deletion) must not lose a concurrent task's change."""
    lock = _LOCKS.get(resolved)
    if lock is None:
        lock = _LOCKS[resolved] = asyncio.Lock()
    return lock
