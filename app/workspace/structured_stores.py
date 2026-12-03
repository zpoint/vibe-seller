"""Store entries for the workspace UI: knowledge + run data, joined.

Disk keeps two roots on purpose — ``stores/<slug>/`` (curated
knowledge, wired into catalogs and prompts) and ``store-data/<slug>/``
(run artifacts, never knowledge). The STORE is one domain entity
though, so the slug join happens HERE in the backend; the frontend
renders one entry per store with no combining.

Every walk here is fault-isolated per directory: a store (or the whole
``stores/`` / ``store-data/`` root) that cannot be LISTED is reported
on ``errors`` and reads as an empty entry, so one unreadable folder
never blanks the whole page — and a path that merely does not exist
(a root not yet scaffolded, a store deleted mid-walk) reads as empty
without an error, because nothing is wrong.
"""

import logging
from pathlib import Path

from app.workspace.fs_walk import safe_stat, walk_dirs, walk_files

logger = logging.getLogger(__name__)


def _collect_store_tree(
    root: Path,
    base_dir: Path,
    section: str,
    errors: list[dict],
) -> list[dict]:
    """One entry per <slug> dir under base_dir, files walked.

    A path that vanishes mid-walk (a store rename on another thread)
    is skipped — this is a UI snapshot, not a transaction. A directory
    that cannot be listed is reported on ``errors`` and yields an
    empty entry, never an exception.
    """
    entries: list[dict] = []
    for store_path, readable in _store_dirs(root, base_dir, section, errors):
        files = []

        def _unreadable(exc: OSError, _sp=store_path) -> None:
            _report(errors, section, _sp, root, exc)

        walked = walk_files(store_path, _unreadable) if readable else []
        for f in walked:
            if '.git' in f.parts:
                continue
            rel = f.relative_to(root)
            stat = safe_stat(f)
            if stat is None:
                continue
            files.append({
                'path': rel.as_posix(),
                'name': f.name,
                'size': stat.st_size,
                'mtime': stat.st_mtime,
                'has_content': stat.st_size > 50,
            })
        entries.append({
            'slug': store_path.name,
            'path': store_path.relative_to(root).as_posix(),
            'files': files,
            'file_count': len(files),
            'has_content': any(f['has_content'] for f in files),
        })
    return entries


def _store_dirs(
    root: Path, base_dir: Path, section: str, errors: list[dict]
) -> list[tuple[Path, bool]]:
    """The ``<slug>`` dirs under ``base_dir``, each with ``readable``.

    Every probe sits behind a boundary. When a parent cannot be
    traversed (no execute bit, an ACL, an antivirus lock), ``stat``
    fails and pathlib RAISES instead of answering False. So a base dir
    that cannot be probed or listed is reported and yields nothing,
    and a store dir that cannot be probed is reported and still
    returned (``readable=False``): the page shows the store, empty,
    with its error, and every other store as usual.
    """
    try:
        if not base_dir.is_dir():
            return []
        candidates = sorted(base_dir.iterdir())
    except OSError as exc:
        if not isinstance(exc, FileNotFoundError):
            _report(errors, section, base_dir, root, exc)
        return []
    out: list[tuple[Path, bool]] = []
    for path in candidates:
        if path.name.startswith('.'):
            continue
        try:
            if path.is_dir():
                out.append((path, True))
        except OSError as exc:
            if not isinstance(exc, FileNotFoundError):
                _report(errors, section, path, root, exc)
                out.append((path, False))
    return out


def _report(
    errors: list[dict],
    section: str,
    path: Path,
    root: Path,
    exc: OSError,
) -> None:
    """Append one unreadable-path entry, relative to the workspace."""
    target = path
    if exc.filename:
        # The failing directory (os.walk reports it on the error).
        named = Path(exc.filename)
        if named.is_relative_to(root):
            target = named
    try:
        rel = target.relative_to(root).as_posix()
    except ValueError:
        rel = path.relative_to(root).as_posix()
    errors.append({'section': section, 'path': rel})
    logger.warning('workspace %s: cannot read %s: %s', section, rel, exc)


def _collect_store_data_tree(
    root: Path,
    base_dir: Path,
    errors: list[dict],
) -> list[dict]:
    """One entry per <slug> dir under store-data/, FOLDERS ONLY.

    The lazy listing for the knowledge page: a directories-only walk
    (no per-file stat, no per-file payload) whose cost grows with the
    number of folders, not the number of run-data files. Each folder
    that DIRECTLY contains files becomes ``{folder, file_count}`` —
    the same "a group appears iff it has files" semantics the old
    grouped-file rendering had; the files themselves are fetched per
    folder on expand (``list_run_data_folder``).
    """
    entries: list[dict] = []
    for store_path, readable in _store_dirs(
        root, base_dir, 'store-data', errors
    ):
        folders: list[dict] = []
        root_file_count = 0
        total = 0

        def _unreadable(exc: OSError, _sp=store_path) -> None:
            _report(errors, 'store-data', _sp, root, exc)

        walked = walk_dirs(store_path, _unreadable) if readable else []
        for dir_path, filenames in walked:
            count = len(filenames)
            total += count
            if count == 0:
                continue  # a folder shows iff it has files (today's rule)
            rel = dir_path.relative_to(store_path)
            if rel == Path('.'):
                root_file_count = count
            else:
                folders.append({'folder': rel.as_posix(), 'file_count': count})
        folders.sort(key=lambda e: e['folder'])
        entries.append({
            'slug': store_path.name,
            'path': store_path.relative_to(root).as_posix(),
            'folders': folders,
            'root_file_count': root_file_count,
            'file_count': total,
        })
    return entries


def collect_store_entries(
    root: Path, errors: list[dict], *, lazy_run_data: bool = False
) -> list[dict]:
    """stores/ + store-data/ joined by slug — one entry per store.

    ``lazy_run_data`` (the knowledge page) lists run-data FOLDERS with
    counts instead of every file; the full shape (the in-task MCP
    ``workspace_file action=structured`` contract) keeps ``data_files``
    unchanged.
    """
    store_profiles = _collect_store_tree(
        root, root / 'stores', 'stores', errors
    )
    if lazy_run_data:
        store_data = _collect_store_data_tree(root, root / 'store-data', errors)
        data_by_slug = {d['slug']: d for d in store_data}
        for entry in store_profiles:
            d = data_by_slug.pop(entry['slug'], None)
            entry['data_path'] = (
                d['path'] if d else f'store-data/{entry["slug"]}'
            )
            entry['data_folders'] = d['folders'] if d else []
            entry['data_root_file_count'] = d['root_file_count'] if d else 0
            entry['data_file_count'] = d['file_count'] if d else 0
        for d in data_by_slug.values():
            # Run data without a stores/ profile still surfaces.
            store_profiles.append({
                'slug': d['slug'],
                'path': f'stores/{d["slug"]}',
                'files': [],
                'file_count': 0,
                'has_content': False,
                'data_path': d['path'],
                'data_folders': d['folders'],
                'data_root_file_count': d['root_file_count'],
                'data_file_count': d['file_count'],
            })
        return store_profiles

    store_data = _collect_store_tree(
        root, root / 'store-data', 'store-data', errors
    )
    # Run data reads newest-first (knowledge keeps stable name order).
    for d in store_data:
        d['files'].sort(key=lambda f: -f['mtime'])
    data_by_slug = {d['slug']: d for d in store_data}
    for entry in store_profiles:
        d = data_by_slug.pop(entry['slug'], None)
        entry['data_path'] = d['path'] if d else f'store-data/{entry["slug"]}'
        entry['data_files'] = d['files'] if d else []
        entry['data_file_count'] = d['file_count'] if d else 0
    for d in data_by_slug.values():
        # Run data without a stores/ profile still surfaces.
        store_profiles.append({
            'slug': d['slug'],
            'path': f'stores/{d["slug"]}',
            'files': [],
            'file_count': 0,
            'has_content': False,
            'data_path': d['path'],
            'data_files': d['files'],
            'data_file_count': d['file_count'],
        })
    return store_profiles
