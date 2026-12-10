"""Knowledge sync: copies project knowledge to local workspace.

Architecture:
  PACKAGE (app/knowledge/)             LOCAL (~/.vibe-seller/)
    common/ziniao-browser.md             knowledge/
    README.md                             project/  <- synced
                                          (root)    <- agent-generated
                                        stores/    <- per-store (local)

Two sync tiers (mirrors skills_sync.py):
  1. Local package — importlib.resources, once at server boot
  2. Remote GitHub — MANIFEST.txt + changed files, driven by the
     central sync scheduler's ``knowledge`` job (app/sync/jobs.py)

WHEN the remote tier runs is the scheduler's ``sync_state`` row — there
is no per-module cooldown file any more. Remote sync produces a system
Event when new content is synced.
"""

import asyncio
import importlib.resources
import logging
import os
from pathlib import Path
import shutil
import uuid

import httpx

from app import upstream
from app.config import KNOWLEDGE_REPO_URL
from app.sync import github as github_probe
from app.workspace import corrections
from app.workspace.catalog_validation import parse_catalog
from app.workspace.fs_walk import safe_stat, tolerant_rglob
from app.workspace.manager import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)


class KnowledgeSyncManager:
    """Syncs project knowledge to ~/.vibe-seller/knowledge/project/."""

    def __init__(self):
        self._dest_dir = VIBE_SELLER_DIR / 'knowledge' / 'project'

    # ── Local package sync ──────────────────────────────

    def _get_local_source(self) -> Path | None:
        """Find bundled knowledge/ via importlib.resources."""
        try:
            ref = importlib.resources.files('app') / 'knowledge'
            # Traversable → real path (works for editable installs)
            p = Path(str(ref))
            return p if p.is_dir() else None
        except Exception:
            return None

    def _read_manifest(self, src: Path) -> set[str] | None:
        """Read MANIFEST.txt and return the set of relative paths."""
        manifest = src / 'MANIFEST.txt'
        if not manifest.exists():
            return None
        lines = manifest.read_text(encoding='utf-8').splitlines()
        return {
            stripped
            for line in lines
            if (stripped := line.strip()) and not stripped.startswith('#')
        }

    async def fetch(self) -> dict:
        """Copy local package knowledge/ to workspace.

        Only files listed in MANIFEST.txt are synced.  Falls back
        to rglob if MANIFEST.txt is missing (skipping __pycache__).
        """
        src = self._get_local_source()
        if not src:
            return {
                'synced': False,
                'reason': 'No knowledge/ in installed package',
            }
        return await asyncio.to_thread(self._fetch_sync, src)

    def _fetch_sync(self, src: Path) -> dict:
        """Copy the local knowledge tree (blocking — runs in a thread)."""
        self._dest_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        skipped = 0
        manifest = self._read_manifest(src)

        if manifest is not None:
            candidates = []
            for rel in manifest:
                p = (src / rel).resolve()
                if not str(p).startswith(str(src.resolve())):
                    logger.warning('Path traversal in MANIFEST: %s', rel)
                    continue
                candidates.append(src / rel)
        else:
            candidates = [f for f in src.rglob('*') if f.is_file()]

        for src_file in candidates:
            if not src_file.is_file():
                continue
            if src_file.name.startswith('.'):
                continue
            if '__pycache__' in src_file.parts:
                continue
            rel = src_file.relative_to(src)
            dest_file = self._dest_dir / rel
            dest_file.parent.mkdir(parents=True, exist_ok=True)

            if dest_file.exists():
                try:
                    if dest_file.read_bytes() == src_file.read_bytes():
                        skipped += 1
                        continue
                except Exception:
                    pass

            shutil.copy2(src_file, dest_file)
            copied += 1

        logger.info(
            'Knowledge sync (local): %d copied, %d unchanged',
            copied,
            skipped,
        )
        return {'synced': True, 'copied': copied, 'skipped': skipped}

    # ── Remote sync ─────────────────────────────────────

    async def probe_remote(
        self, client: httpx.AsyncClient, etag: str | None = None
    ) -> dict:
        """Ask GitHub for the latest commit of ``app/knowledge``.

        See :func:`app.sync.github.probe_commit`.
        """
        return await github_probe.probe_commit(
            client, 'app/knowledge', etag=etag
        )

    async def do_remote_sync(
        self, client: httpx.AsyncClient, commit: str | None = None
    ) -> dict:
        """Download files from remote URL using MANIFEST.txt.

        Local-package precedence: files that exist in the installed
        package are authoritative for the package version's lifetime.
        Remote sync only fills in files NOT present locally. See
        ``skills_sync.do_remote_sync`` for the rationale.

        Every network read happens before the first disk write; the
        writes themselves are rename-atomic and run in one synchronous
        block, so a reader never sees a half-written file.
        """
        base_url = upstream.at_commit(KNOWLEDGE_REPO_URL.rstrip('/'), commit)
        local_source = self._get_local_source()
        try:
            # 1. Fetch MANIFEST.txt
            resp = await upstream.get(
                client, f'{base_url}/MANIFEST.txt', timeout=15
            )
            if resp.status_code != 200:
                err = f'Failed to fetch MANIFEST.txt: HTTP {resp.status_code}'
                logger.warning(err)
                return {'status': 'failed', 'error': err}

            files = [
                line.strip()
                for line in resp.text.splitlines()
                if line.strip() and not line.startswith('#')
            ]
            if not files:
                err = 'MANIFEST.txt is empty; refusing to delete'
                logger.warning(err)
                return {
                    'status': 'failed',
                    'error': err,
                    'copied': 0,
                    'skipped': 0,
                    'deleted': 0,
                }

            # 2. Download into memory (all awaits end here).
            downloads: dict[str, bytes] = {}
            listed = set(files)
            failed: set[str] = set()
            local_skips = 0
            wanted: dict[str, str] = {}
            for rel_path in files:
                # Path traversal validation (resolve follows symlinks)
                resolved = (self._dest_dir / rel_path).resolve()
                if not str(resolved).startswith(str(self._dest_dir.resolve())):
                    logger.warning(
                        'Path traversal in MANIFEST: %s',
                        rel_path,
                    )
                    continue

                # Local-package precedence: skip files that exist
                # in the installed package — local is authoritative.
                if local_source and (local_source / rel_path).is_file():
                    local_skips += 1
                    continue

                wanted[rel_path] = f'{base_url}/{rel_path}'

            fetched = await upstream.get_many(client, wanted, timeout=15)
            for rel_path, file_resp in fetched.items():
                if isinstance(file_resp, Exception):
                    logger.warning(
                        'Error downloading %s: %r', rel_path, file_resp
                    )
                    failed.add(rel_path)
                    continue
                if file_resp.status_code != 200:
                    logger.warning(
                        'Failed to fetch %s: HTTP %d',
                        rel_path,
                        file_resp.status_code,
                    )
                    failed.add(rel_path)
                    continue
                downloads[rel_path] = file_resp.content

            # 3. Mirror upstream — see ``_mirror_download``. Tree
            # walks, atomic writes and deletes are blocking, so the
            # whole mirror runs as one thread hop.
            applied = await asyncio.to_thread(
                self._mirror_download, downloads, listed, failed
            )
            if applied['error'] is not None:
                err = applied['error']
                logger.warning(err)
                return {
                    'status': 'failed',
                    'error': err,
                    'copied': 0,
                    'skipped': 0,
                    'deleted': 0,
                }
            copied = applied['copied']
            skipped = applied['skipped']
            if failed:
                err = f'{len(failed)} files failed to download'
                logger.warning('Knowledge sync (remote): %s', err)
                return {
                    'status': 'failed',
                    'error': err,
                    'copied': copied,
                    'skipped': skipped,
                    'deleted': 0,
                }
            return {
                'status': 'success',
                'copied': copied,
                'skipped': skipped,
                'deleted': applied['deleted'],
            }

        except Exception as e:
            err = f'Remote sync error: {e}'
            logger.warning(err)
            return {'status': 'failed', 'error': err}

    # ── Staging (atomic file writes) ────────────────────

    @property
    def _staging_root(self) -> Path:
        """Where a file waits for its rename (a sibling, never in-tree)."""
        return self._dest_dir.parent / '.sync-staging'

    def sweep_staging(self) -> None:
        """Drop half-written files left by an interrupted sync."""
        shutil.rmtree(self._staging_root, ignore_errors=True)

    def _package_files(self) -> dict[str, bytes]:
        """Files the local package ships (the package stays authoritative)."""
        src_dir = self._get_local_source()
        out: dict[str, bytes] = {}
        if not src_dir:
            return out
        manifest = self._read_manifest(src_dir)
        rels = (
            [src_dir / rel for rel in manifest]
            if manifest is not None
            else [f for f in src_dir.rglob('*') if f.is_file()]
        )
        for f in rels:
            if not f.is_file() or f.name.startswith('.'):
                continue
            if '__pycache__' in f.parts:
                continue
            out[f.relative_to(src_dir).as_posix()] = f.read_bytes()
        return out

    def _existing_files(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        if not self._dest_dir.is_dir():
            return out
        for f in sorted(self._dest_dir.rglob('*')):
            if not f.is_file() or f.name.startswith('.'):
                continue
            out[f.relative_to(self._dest_dir).as_posix()] = f
        return out

    def _mirror_download(
        self,
        downloads: dict[str, bytes],
        listed: set[str],
        failed: set[str],
    ) -> dict:
        """Make the knowledge tree match upstream (blocking; a thread).

        ``knowledge/project/`` is the synced subtree and nothing else is
        touched (the agent writes the knowledge root and stores/ itself):
        a file upstream dropped goes away here, so synced content cannot
        outlive what it was synced from.

        Returns ``{'error', 'copied', 'skipped', 'deleted'}``; a non-None
        ``error`` is the mass-deletion refusal and NOTHING was changed.
        """
        self._dest_dir.mkdir(parents=True, exist_ok=True)
        package = self._package_files()
        desired = dict(package)
        desired.update(downloads)
        existing = self._existing_files()
        # A listed file that failed to fetch is still upstream's:
        # keep the local copy and delete nothing this run.
        for rel in listed - set(downloads):
            if rel not in package and rel in existing:
                desired[rel] = existing[rel].read_bytes()
        doomed = (
            []
            if failed
            else sorted(
                rel
                for rel in existing
                if rel not in listed and rel not in package
            )
        )
        if doomed and len(doomed) * 2 > max(len(existing), 1):
            return {
                'error': (
                    f'refusing mass delete ({len(doomed)} of '
                    f'{len(existing)} knowledge files)'
                ),
                'copied': 0,
                'skipped': 0,
                'deleted': 0,
            }

        copied = 0
        skipped = 0
        for rel, content in sorted(desired.items()):
            if rel in package and rel not in downloads:
                # The local fetch owns package files.
                skipped += 1
                continue
            if self._install_file(self._dest_dir / rel, content):
                copied += 1
            else:
                skipped += 1
        for rel in doomed:
            self._remove(self._dest_dir / rel)

        logger.info(
            'Knowledge sync (remote): %d copied, %d unchanged, %d deleted',
            copied,
            skipped,
            len(doomed),
        )
        return {
            'error': None,
            'copied': copied,
            'skipped': skipped,
            'deleted': len(doomed),
        }

    @staticmethod
    def _remove(path: Path) -> None:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)

    def _install_file(self, target: Path, content: bytes) -> bool:
        """Atomically write one file; ``False`` when already identical."""
        if target.exists():
            try:
                if target.read_bytes() == content:
                    return False
            except OSError:
                pass
        root = self._staging_root
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f'file-{uuid.uuid4().hex}'
        tmp.write_bytes(content)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, target)
        return True

    # ── Sync status (legacy compat) ─────────────────────

    def get_sync_status(self) -> dict:
        """Compare source and destination, return status."""
        src = self._get_local_source()
        if not src:
            return {
                'available': False,
                'reason': 'No knowledge/ in package',
            }

        source_files = set()
        for f in src.rglob('*'):
            if (
                f.is_file()
                and not f.name.startswith('.')
                and f.name != 'MANIFEST.txt'
            ):
                source_files.add(str(f.relative_to(src)))

        dest_files = set()
        if self._dest_dir.is_dir():
            for f in self._dest_dir.rglob('*'):
                if f.is_file() and not f.name.startswith('.'):
                    dest_files.add(str(f.relative_to(self._dest_dir)))

        missing = source_files - dest_files
        extra = dest_files - source_files
        outdated = 0
        for rel in source_files & dest_files:
            src_f = src / rel
            dst_f = self._dest_dir / rel
            try:
                if src_f.read_bytes() != dst_f.read_bytes():
                    outdated += 1
            except Exception:
                outdated += 1

        return {
            'available': True,
            'source_count': len(source_files),
            'synced_count': len(dest_files),
            'missing': len(missing),
            'outdated': outdated,
            'extra': len(extra),
            'up_to_date': len(missing) == 0 and outdated == 0,
        }

    # ── Catalog staleness + rotation ─────────────────────

    @staticmethod
    def _max_mtime(directory: Path, exclude: set[str] | None = None) -> float:
        """Return max mtime of files in directory.

        A file that vanishes mid-walk (the knowledge mirror runs on a
        worker thread) is skipped — this is a freshness probe.
        """
        result = 0.0
        if not directory.is_dir():
            return result
        for f in tolerant_rglob(directory):
            if not f.is_file() or f.name.startswith('.'):
                continue
            if f == directory / 'CATALOG.md':
                continue
            rel_parts = f.relative_to(directory).parts
            if exclude and rel_parts and rel_parts[0] in exclude:
                continue
            stat = safe_stat(f)
            if stat is not None:
                result = max(result, stat.st_mtime)
        return result

    @staticmethod
    def _store_notes_unseen(stores_dir: Path) -> bool:
        """True when any store holds a note its own tidy has not seen.

        The global run's promotion duty reads ``stores/``: a note a
        store task learned may hold for every store. The comparison is
        against THAT STORE'S OWN catalog, not the global one — the L3
        tidy writes its catalog after its notes, so a tidy's own edits
        never re-trigger the global run (the mtime-of-stores version
        did, nightly forever). Catalogs never count (every store run
        rewrites its own) and neither does non-prose (``metadata.json``
        is rewritten after every store task); a store with notes but no
        catalog has never been tidied, so it counts as unseen.
        """
        if not stores_dir.is_dir():
            return False
        for store in tolerant_rglob(stores_dir):
            # Only store directories, not nested files.
            if store.parent != stores_dir or not store.is_dir():
                continue
            catalog = safe_stat(store / 'CATALOG.md')
            newest_note = 0.0
            for f in tolerant_rglob(store):
                if (
                    not f.is_file()
                    or f.name.startswith('.')
                    or f.suffix != '.md'
                    or f.name == 'CATALOG.md'
                ):
                    continue
                stat = safe_stat(f)
                if stat is not None:
                    newest_note = max(newest_note, stat.st_mtime)
            if newest_note == 0.0:
                continue
            if catalog is None or newest_note > catalog.st_mtime:
                return True
        return False

    def catalog_needs_update(
        self, store_slug: str | None = None
    ) -> tuple[bool, bool]:
        """Check if L2 and/or L3 catalogs are stale.

        Returns ``(l2_stale, l3_stale)``.  A catalog is stale
        when any source file in its directory is newer than
        the catalog, or when the catalog does not exist.  The
        global tier also reads ``stores/`` (promotion): a store
        note newer than that store's own catalog is a fact no
        tidy has seen yet.  For the store tier, a rebuilt L2
        catalog counts only when its ROWS changed — the L2 rows
        are carried by code (``assemble_store_catalog``), so an
        L2 run that changed nothing fires no store runs.
        """
        knowledge_dir = VIBE_SELLER_DIR / 'knowledge'
        l2_cat = knowledge_dir / 'CATALOG.md'
        l2_stat = safe_stat(l2_cat)
        # A shipped skill or project file that changed after the last
        # tidy may now cover what its correction says: the global run
        # re-reads that correction (app/workspace/corrections.py).
        l2_stale = (
            l2_stat is None
            or self._max_mtime(knowledge_dir) > l2_stat.st_mtime
            or self._store_notes_unseen(VIBE_SELLER_DIR / 'stores')
            or bool(corrections.changed_targets(VIBE_SELLER_DIR))
        )

        l3_stale = False
        if store_slug:
            store_dir = VIBE_SELLER_DIR / 'stores' / store_slug
            l3_cat = store_dir / 'CATALOG.md'
            l3_stat = safe_stat(l3_cat)
            l3_stale = (
                l3_stat is None
                or self._max_mtime(store_dir) > l3_stat.st_mtime
                or self._l2_rows_differ(l2_cat, l3_cat, l2_stat, l3_stat)
            )

        return l2_stale, l3_stale

    @staticmethod
    def _l2_rows_differ(l2_cat: Path, l3_cat: Path, l2_stat, l3_stat) -> bool:
        """True when the store catalog does not carry exactly the L2
        catalog's rows (path, Relevance and Summary, verbatim is the
        contract — ``assemble_store_catalog`` writes them).

        Content, not mtime: an L2 run that rebuilds the shared catalog
        with identical rows must not fire every store's run (observed
        cost of the mtime rule). When either catalog cannot be read or
        parsed, the answer is "differ" — the safe direction is to run.
        """
        if l3_stat is None:
            return True
        if l2_stat is None:
            # No shared catalog to owe rows from — the global run is
            # stale itself and rebuilds it first.
            return False
        try:
            l2_rows = {
                (r.path, r.relevance, r.summary)
                for r in parse_catalog(l2_cat.read_text(encoding='utf-8'))
            }
            carried = {
                (r.path, r.relevance, r.summary)
                for r in parse_catalog(l3_cat.read_text(encoding='utf-8'))
                if r.path.startswith('knowledge/')
            }
        except (OSError, ValueError, UnicodeDecodeError):
            return True
        return l2_rows != carried

    @staticmethod
    def corrections_to_recheck() -> list[str]:
        """Correction files whose shipped target changed since the global
        tidy last checked them — what the global tidy re-reads."""
        return corrections.changed_targets(VIBE_SELLER_DIR)

    @staticmethod
    def rotate_catalogs(
        store_slug: str | None = None,
        *,
        l2_stale: bool = True,
        l3_stale: bool = True,
        task_id: str = 'manual',
    ) -> dict[str, tuple[Path, Path]]:
        """Move stale catalogs aside while a catalog run rebuilds them.

        The old catalog is MOVED to ``data/catalog-backups/<task>/`` —
        on disk, outside the agent's tree, so the agent cannot read it
        and a server restart mid-run cannot lose it
        (:func:`restore_orphaned_catalogs` puts it back at boot).
        Returns ``{'l2': (catalog, backup), ...}``.

        Only stale catalogs move, to avoid racing with concurrent
        per-store tasks.
        """
        saved: dict[str, tuple[Path, Path]] = {}
        wanted: list[tuple[str, Path]] = []
        if l2_stale:
            wanted.append(('l2', VIBE_SELLER_DIR / 'knowledge' / 'CATALOG.md'))
        if store_slug and l3_stale:
            wanted.append((
                'l3',
                VIBE_SELLER_DIR / 'stores' / store_slug / 'CATALOG.md',
            ))
        for tier, catalog in wanted:
            if not catalog.exists():
                continue
            backup = _backup_dir(task_id) / f'{tier}.md'
            backup.parent.mkdir(parents=True, exist_ok=True)
            (backup.parent / f'{tier}.path').write_text(
                str(catalog), encoding='utf-8'
            )
            shutil.copy2(catalog, backup)
            catalog.unlink()
            saved[tier] = (catalog, backup)
        return saved

    @staticmethod
    def restore_catalogs(saved: dict[str, tuple[Path, Path]]) -> None:
        """Put the old catalogs back when the run did not complete."""
        for catalog, backup in saved.values():
            if not catalog.exists() and backup.exists():
                catalog.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, catalog)
        _drop_backups(saved)

    @staticmethod
    def cleanup_catalog_backups(saved: dict[str, tuple[Path, Path]]) -> None:
        """Drop the backups of a run that completed."""
        _drop_backups(saved)

    @staticmethod
    def restore_orphaned_catalogs() -> list[Path]:
        """Boot: put back every catalog a run moved aside and never
        finished with (the server stopped mid-run). Returns the restored
        catalog paths; a catalog that exists again is left alone."""
        root = VIBE_SELLER_DIR / 'data' / 'catalog-backups'
        restored: list[Path] = []
        if not root.is_dir():
            return restored
        for run in root.iterdir():
            for marker in run.glob('*.path'):
                backup = marker.with_suffix('.md')
                try:
                    catalog = Path(marker.read_text(encoding='utf-8').strip())
                    if not catalog.exists() and backup.exists():
                        catalog.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(backup, catalog)
                        restored.append(catalog)
                except OSError:
                    logger.warning('Cannot restore catalog from %s', backup)
            shutil.rmtree(run, ignore_errors=True)
        return restored


def _backup_dir(task_id: str) -> Path:
    return VIBE_SELLER_DIR / 'data' / 'catalog-backups' / task_id


def _drop_backups(saved: dict[str, tuple[Path, Path]]) -> None:
    for _catalog, backup in saved.values():
        shutil.rmtree(backup.parent, ignore_errors=True)


# Singleton
knowledge_sync = KnowledgeSyncManager()
