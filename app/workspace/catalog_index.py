"""The catalog must index exactly the tier's files, whatever the model did.

Every task finds knowledge through its tier's ``CATALOG.md``: a file
with no row is invisible, and a row whose file is gone sends a task to
nothing. The write-time checks (``catalog_validation``) are told once
and only see the catalog as it is written — a tidy that moves or deletes
a file AFTER writing the catalog, or a weak model that writes an
incomplete catalog twice, would leave it wrong until the next sync.

So after every catalog run the server reconciles the index with the
files on disk (:func:`reconcile`): rows naming files that no longer
exist are dropped, and every tier file without a row gets one — copied
verbatim when an upper tier's catalog has it (L1 in L2, L2 in L3),
otherwise a row whose summary is the file's first heading. Only rows
change: the model's own summaries and tags stay as written.
"""

from __future__ import annotations

import os
from pathlib import Path

from app.workspace.catalog_validation import (
    STUB_SUMMARY,
    CatalogRow,
    _l2_files,
    _store_files,
    assemble_store_catalog,
    is_near_empty,
    parse_catalog,
)

_HEADER = '| File | Relevance | Summary |\n|---|---|---|\n'


def _read_rows(path: Path) -> list[CatalogRow] | None:
    try:
        return parse_catalog(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _summary(root: Path, rel: str) -> str:
    try:
        text = (root / rel).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return STUB_SUMMARY
    if is_near_empty(text):
        return STUB_SUMMARY
    for line in text.splitlines():
        line = line.strip().lstrip('#').strip()
        if line and line != '---':
            line = line.replace('|', '/')
            return line if len(line) <= 80 else line[:77] + '...'
    return STUB_SUMMARY


def expected_rows(root: Path, slug: str | None) -> tuple[set[str], list]:
    """(the tier's own files, the upper tier's rows) a catalog must carry."""
    if slug is None:
        upper = _read_rows(root / 'knowledge' / 'project' / 'CATALOG.md') or []
        upper = [
            CatalogRow(
                path='knowledge/project/'
                + r.path.removeprefix('knowledge/project/'),
                relevance=r.relevance,
                summary=r.summary,
            )
            for r in upper
        ]
        return _l2_files(root), upper
    upper = _read_rows(root / 'knowledge' / 'CATALOG.md') or []
    return _store_files(root, slug), upper


def drift(root: Path, slug: str | None) -> tuple[list[str], list[str]]:
    """``(missing, dangling)``: files the catalog does not index, and
    rows naming files that do not exist. Empty lists: the index is
    whole. Filesystem work: call off the event loop."""
    catalog = (
        root / 'knowledge' / 'CATALOG.md'
        if slug is None
        else root / 'stores' / slug / 'CATALOG.md'
    )
    rows = _read_rows(catalog) or []
    have = {r.path for r in rows}
    own, upper = expected_rows(root, slug)
    want = own | {r.path for r in upper}
    missing = sorted(want - have)
    dangling = sorted(r.path for r in rows if not (root / r.path).exists())
    return missing, dangling


def reconcile(root: Path, slug: str | None) -> tuple[list[str], list[str]]:
    """Make the tier's catalog index exactly its files; return
    ``(added, dropped)``. A catalog that is missing or unreadable is
    left to the next sync (nothing to reconcile against)."""
    catalog = (
        root / 'knowledge' / 'CATALOG.md'
        if slug is None
        else root / 'stores' / slug / 'CATALOG.md'
    )
    rows = _read_rows(catalog)
    if rows is None:
        return [], []
    missing, dangling = drift(root, slug)
    if not missing and not dangling:
        return [], []
    _, upper = expected_rows(root, slug)
    by_path = {r.path: r for r in upper}
    kept = [r for r in rows if r.path not in set(dangling)]
    for path in missing:
        kept.append(
            by_path.get(path)
            or CatalogRow(path=path, relevance='', summary=_summary(root, path))
        )
    body = ''.join(
        f'| {r.path} | {r.relevance} | {r.summary} |\n' for r in kept
    )
    # Whatever the writer put above the table (a title, a note) stays.
    text = catalog.read_text(encoding='utf-8')
    lines = text.splitlines(keepends=True)
    first = next(
        (i for i, ln in enumerate(lines) if ln.lstrip().startswith('|')),
        len(lines),
    )
    content = ''.join(lines[:first]) + _HEADER + body
    if slug is not None:
        # A store catalog's shape is the ASSEMBLY's contract (the L2
        # rows verbatim in front, then the store's own rows), so the
        # reconciled table goes through the same assembly a write
        # does. Composed row-by-row here, a row the shared catalog
        # gained after this store's catalog was written (observed: a
        # reorg run appends a correction file mid-fanout) would land
        # after the store's own rows, and every reader of "starts
        # with the L2 rows" would break until the next full sync.
        content = assemble_store_catalog(root, slug, content)
    catalog.write_text(content, encoding='utf-8')
    return missing, dangling


GATE = 'catalog_index'


def index_problems(root: Path, slug: str | None) -> list[str]:
    """What a catalog run left wrong in its own tier's index, one line
    per item — the agent is told these once, before it finishes."""
    missing, dangling = drift(root, slug)
    rel = (
        'knowledge/CATALOG.md' if slug is None else f'stores/{slug}/CATALOG.md'
    )
    out = [f'{rel} has no row for {p}' for p in missing]
    out += [
        f'{rel} has a row for {p}, which no longer exists' for p in dangling
    ]
    return out


def mark_reviewed(root: Path, slug: str | None) -> None:
    """After a completed catalog run: the tier as it stands now is what
    the run reviewed. A file the run itself edited after writing the
    catalog must not make the next night's sync tidy the tier again
    (observed: a run that touched a file after its catalog ran again,
    for nothing, the next night)."""
    catalog = (
        root / 'knowledge' / 'CATALOG.md'
        if slug is None
        else root / 'stores' / slug / 'CATALOG.md'
    )
    if catalog.exists():
        os.utime(catalog, None)
