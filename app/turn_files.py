"""Files a turn hands to the user, kept as that turn's own copies.

The agent names its deliverables when it records the answer
(``vibe_seller_set_task_result(files=[...])``). Each one is copied into
``<task dir>/.turn-files/<snapshot id>/<name>`` at that moment, so the
turn's cards keep downloading what the turn made even after a later turn
overwrites the same workspace path. The report row is a snapshot of the
turn; its files are too.

A file over ``MAX_SNAPSHOT_BYTES``, or past the turn's
``MAX_TURN_SNAPSHOT_BYTES`` budget, is not copied: its card links the
live workspace file and says so. Every entry of a turn carries the
turn's snapshot id (``turn``), which also names the turn's ZIP
(``turn_zip_members``): its copies plus its live files, listed in the
snapshot's ``LIVE_MANIFEST``. A path that names nothing attachable is
skipped and named once in the tool result, never refused: the agent
decides what to do about it (zip a folder, copy a shared file in).

The store is a dot directory, so the generated-files list and the ZIP
(``_walk_task_files``) and the workspace file route (``_safe_task_file``)
never see it; ``snapshot_file`` is its only way out.
"""

from dataclasses import dataclass
import json
import mimetypes
from pathlib import Path
import re
import shutil
from urllib.parse import quote
import uuid

SNAPSHOT_DIR = '.turn-files'
# Above this a deliverable is linked live instead of copied: a turn's
# copy must not double a multi-GB export on disk.
MAX_SNAPSHOT_BYTES = 25 * 1024 * 1024
# What one turn's copies may take on disk in all; later files are linked
# live, like an oversize one.
MAX_TURN_SNAPSHOT_BYTES = 200 * 1024 * 1024
# A turn may hand over hundreds of files (a batch of product images): the
# page previews the first few and lists the rest beside a ZIP of the
# turn. The cap only stops a runaway list.
MAX_FILES_PER_TURN = 500
# The snapshot's list of the turn's live-linked workspace paths, so its
# ZIP holds them too. A dot name: never served as a copy.
LIVE_MANIFEST = '.live.json'
# The role of the transcript row that carries a turn's files, right
# after that turn's ``result`` row.
FILES_ROLE = 'files'

# How ``vibe_seller_set_task_result`` tells the agent about ``files``
# (app/mcp_tool_schemas.py).
FILES_TOOL_NOTE = (
    'Deliverable files (an export, a spreadsheet, a chart) go in '
    "`files`: download cards under this turn's answer. Never scratch "
    'scripts or intermediate dumps. A markdown report is not a file '
    'deliverable: the answer card renders markdown, so a report you '
    'wrote to a `.md` is the answer itself — declare it as '
    '`result_file`, never as a summary in `result` plus the same '
    'report in `files` (the user reads it twice, in two versions). '
    'List a `.md` in `files` only when the user asked for the file. '
    'A path that is missing, a folder (zip it) or outside your '
    'workspace is skipped and named in the reply.'
)
FILES_ARG_SCHEMA = {
    'type': 'array',
    'items': {'type': 'string'},
    'description': (
        'Optional. Workspace paths of the files the user asked for or '
        'will want to download — not a markdown report (that is '
        '`result_file`). A `result_file` is attached by itself.'
    ),
}

_SNAPSHOT_ID_RE = re.compile(r'^[0-9a-f]{32}$')
# Never handed out, whatever the agent names: the agent's own config
# (``.claude``, ``.mcp.json``, ``.custom-mcp.json`` with third-party
# tokens) and the task's system prompt. Same exclusions as the
# workspace file routes.
_SKIP_NAMES = {'.claude', '.mcp.json', 'CLAUDE.md'}


@dataclass
class AttachResult:
    """What ``attach_turn_files`` kept and what it skipped (and why)."""

    files: list[dict]
    skipped: list[dict]


def resolve_task_file(raw: str, task_root: Path) -> tuple[Path | None, str]:
    """The workspace file ``raw`` names, else ``(None, reason)``."""
    if not isinstance(raw, str) or not raw.strip() or '\n' in raw:
        return None, 'not a path'
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    rel = raw[2:] if raw.startswith('./') else raw
    candidate = Path(rel) if Path(rel).is_absolute() else task_root / rel
    try:
        target = candidate.resolve()
    except (OSError, ValueError):
        return None, 'not a path'
    # Resolved first, so a symlink that points out of the workspace
    # (``stores/`` and ``knowledge/`` are such links) is outside too.
    if not target.is_relative_to(task_root):
        return None, (
            'outside your task workspace — copy it into your task folder first'
        )
    parts = target.relative_to(task_root).parts
    if not parts or any(p.startswith('.') or p in _SKIP_NAMES for p in parts):
        return None, 'a hidden or system file'
    if (task_root / parts[0]).is_symlink():
        return None, 'outside your task workspace'
    if target.is_dir():
        return None, 'a directory — zip it and attach the archive'
    if not target.is_file():
        return None, 'no such file'
    return target, ''


def _unique_name(name: str, taken: set[str]) -> str:
    if name not in taken:
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while f'{stem}-{n}{suffix}' in taken:
        n += 1
    return f'{stem}-{n}{suffix}'


def _keep(
    task_id: str,
    task_root: Path,
    target: Path,
    store: Path,
    names: set[str],
    budget: list[int],
    max_bytes: int,
) -> dict:
    """The card entry for *target*: copied into *store* when it fits
    both the per-file cap and what is left of the turn's *budget*."""
    rel = target.relative_to(task_root).as_posix()
    size = target.stat().st_size
    mime = mimetypes.guess_type(target.name)[0]
    entry = {
        'name': target.name,
        'path': rel,
        'size': size,
        'mime': mime or 'application/octet-stream',
        'turn': store.name,
    }
    if size > max_bytes or size > budget[0]:
        entry['snapshot'] = False
        entry['url'] = f'/api/tasks/{task_id}/files/{quote(rel)}'
        return entry
    name = _unique_name(target.name, names)
    shutil.copy2(target, store / name)
    names.add(name)
    budget[0] -= size
    entry['snapshot'] = True
    entry['url'] = f'/api/tasks/{task_id}/turn-files/{store.name}/{quote(name)}'
    return entry


def attach_turn_files(
    task_id: str,
    task_root: Path,
    paths: list[str],
    report: str | None = None,
    max_bytes: int = MAX_SNAPSHOT_BYTES,
    turn_bytes: int = MAX_TURN_SNAPSHOT_BYTES,
) -> AttachResult:
    """Snapshot the named workspace files for this turn (blocking I/O).

    Returns one entry per kept file — ``{name, path, size, mime, url,
    snapshot}``, the transcript row's shape — and one ``{path, reason}``
    per skipped one. Call it off the event loop.

    *report* is the turn's declared ``result_file``: attached first, and
    marked ``report: true`` because its text is already the turn's
    result card — the UI offers its download without a second preview.
    """
    task_root = task_root.resolve()
    report_target = resolve_task_file(report, task_root)[0] if report else None
    if report:
        paths = [report, *paths]
    files: list[dict] = []
    skipped: list[dict] = []
    seen: set[Path] = set()
    names: set[str] = set()
    snapshot_id = uuid.uuid4().hex
    store = task_root / SNAPSHOT_DIR / snapshot_id
    budget = [turn_bytes]
    for raw in paths:
        target, reason = resolve_task_file(raw, task_root)
        if target is None:
            skipped.append({'path': raw, 'reason': reason})
            continue
        if target in seen:
            continue
        if len(files) >= MAX_FILES_PER_TURN:
            skipped.append({
                'path': raw,
                'reason': (
                    f'more than {MAX_FILES_PER_TURN} files — zip the '
                    'rest and attach the archive'
                ),
            })
            continue
        seen.add(target)
        try:
            # The turn's id names its ZIP even when nothing is copied.
            store.mkdir(parents=True, exist_ok=True)
            entry = _keep(
                task_id, task_root, target, store, names, budget, max_bytes
            )
            if target == report_target:
                entry['report'] = True
            files.append(entry)
        except OSError:
            skipped.append({'path': raw, 'reason': 'could not be read'})
    live = [f['path'] for f in files if not f['snapshot']]
    if live:
        (store / LIVE_MANIFEST).write_text(json.dumps(live), encoding='utf-8')
    return AttachResult(files=files, skipped=skipped)


def turn_zip_members(
    task_root: Path, snapshot_id: str
) -> list[tuple[Path, str]] | None:
    """``(file, name in the archive)`` for every file of one turn, else
    None when *snapshot_id* names no turn.

    The turn's copies, then its live-linked files (``LIVE_MANIFEST``),
    each still held to the attach rules: a live file since deleted or
    swapped for a link out of the workspace is left out.
    """
    if not _SNAPSHOT_ID_RE.match(snapshot_id):
        return None
    task_root = task_root.resolve()
    store = task_root / SNAPSHOT_DIR / snapshot_id
    if store.is_symlink() or not store.is_dir():
        return None
    members: list[tuple[Path, str]] = []
    names: set[str] = set()
    for path in sorted(store.iterdir()):
        if path.name.startswith('.') or path.is_symlink() or not path.is_file():
            continue
        members.append((path, path.name))
        names.add(path.name)
    try:
        live = json.loads((store / LIVE_MANIFEST).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        live = []
    for rel in live if isinstance(live, list) else []:
        target, _ = resolve_task_file(rel, task_root)
        if target is not None:
            name = _unique_name(target.name, names)
            names.add(name)
            members.append((target, name))
    return members


def snapshot_file(task_root: Path, snapshot_id: str, name: str) -> Path | None:
    """The stored copy ``<snapshot id>/<name>`` of a turn, else None.

    The only way a file leaves ``.turn-files``: the id is a hex uuid,
    the name one plain component, and the result a real file (never a
    symlink) inside that snapshot.
    """
    if not _SNAPSHOT_ID_RE.match(snapshot_id):
        return None
    # A copy's name is a workspace file's, never a dot name; the
    # snapshot's own LIVE_MANIFEST is one.
    if not name or '/' in name or '\\' in name or name.startswith('.'):
        return None
    base = (task_root / SNAPSHOT_DIR / snapshot_id).resolve()
    path = base / name
    if path.is_symlink():
        return None
    try:
        resolved = path.resolve()
    except (OSError, ValueError):
        return None
    if not resolved.is_relative_to(base) or not resolved.is_file():
        return None
    return resolved
