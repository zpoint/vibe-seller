"""Skills sync: copies built-in skills to local workspace.

Architecture:
  PACKAGE (app/skills/)               LOCAL (~/.vibe-seller/)
    amazon-invoice/SKILL.md             .claude/skills/
    amazon-invoice/generate_invoice.py    amazon-invoice/  <- synced
    ...                                   user-skill/     <- user-created

Two sync tiers (mirrors knowledge_sync.py):
  1. Local package — importlib.resources, once at server boot
  2. Remote GitHub — MANIFEST.txt + changed files, driven by the
     central sync scheduler's ``skills`` job (app/sync/jobs.py)

WHEN the remote tier runs is not decided here: that is the scheduler's
``sync_state`` row (last_ok_at + cadence + jitter). This module only
knows how to ask upstream what it has (:meth:`SkillsSyncManager.
probe_remote`) and how to put it on disk without ever exposing a
half-written skill (:meth:`SkillsSyncManager.do_remote_sync`).

After sync, skill Python dependencies (requirements.txt) are
auto-installed into the shared workspace venv (~/.vibe-seller/.venv/).
Skills do NOT have their own .venv — agents use ``python`` from PATH.
"""

import asyncio
from collections.abc import Callable
import hashlib
import importlib.resources
import logging
from pathlib import Path
import shutil

import httpx

from app.config import AI_BOT_USER_ID, SKILLS_REPO_URL, SKILLS_SUBDIR
from app.database import async_session
from app.models.event import Event
from app.plugins import registered_skill_sources
from app.sync import github as github_probe
from app.utils.json_file import read_json_object, update_json_file
from app.workspace import skills_tree
from app.workspace.manager import VIBE_SELLER_DIR
from app.workspace.skill_mirror import (
    _COPY_IGNORE,
    _PACKAGE_ONLY_SUFFIXES,
    SkillMirrorMixin,
    _remove,
)

logger = logging.getLogger(__name__)


# Wall-clock hang guard for ONE install child (`uv pip install` /
# `pip install`). Not a performance timeout: it replaces an infinite
# wait on a network that accepts connections and never answers
# (observed: Windows installs behind a restricted network where every
# task launch parked forever in ``wait_deps_ready``). Generous — a
# legitimately slow big wheel over a bad network — but finite: past it
# the child is KILLED and the install is skipped (best-effort, same as
# a non-zero exit), so the launch and the next boot can proceed.
class SkillsSyncManager(SkillMirrorMixin):
    """Syncs built-in skills to ~/.vibe-seller/.claude/skills/.

    Skills are direct children of the skills/ directory so that
    Claude Code's automatic skill discovery can find them.
    """

    def __init__(self):
        self._dest_dir = VIBE_SELLER_DIR / '.claude' / 'skills'
        self._lock = asyncio.Lock()
        # Skills whose latest dep install failed or stalled (cleared
        # when one succeeds). EnvPrepare — the one installer — reads
        # and writes this; the Skill hook's timeout notice is the
        # user-visible side.
        self.deps_failed: set[str] = set()

    # ── dependency-install RECORDS (the installer is EnvPrepare) ──

    def deps_to_install(self) -> list[tuple[str, Path]]:
        """``(skill name, requirements.txt path)`` pairs whose content
        hash is not recorded as installed. LOCAL ONLY — no network,
        no venv check: the caller decides what "ready" means."""
        installed = self._deps_record()
        out: list[tuple[str, Path]] = []
        for skill_dir in sorted(self._dest_dir.iterdir()):
            if not skill_dir.is_dir() or skill_dir.name.startswith('.'):
                continue
            req = skill_dir / 'requirements.txt'
            if not req.exists():
                continue
            try:
                content_hash = hashlib.md5(req.read_bytes()).hexdigest()
            except OSError:
                content_hash = ''
            if installed.get(skill_dir.name) != content_hash:
                out.append((skill_dir.name, req))
        return out

    def dep_recorded(self, skill_name: str) -> bool:
        """The skill's requirements.txt hash is recorded as installed
        (as of the current file content)."""
        try:
            req = self._dest_dir / skill_name / 'requirements.txt'
            if not req.exists():
                return True
            content_hash = hashlib.md5(req.read_bytes()).hexdigest()
        except OSError:
            return False
        return self._deps_record().get(skill_name) == content_hash

    def record_dep_installed(self, skill_name: str, req: Path) -> None:
        """Record THIS skill's hash the moment its install lands
        (merge-on-write, never a batch: one slow or hung skill must
        not make the next pass redo the ones that finished — #204)."""
        try:
            content_hash = hashlib.md5(req.read_bytes()).hexdigest()
        except OSError:
            content_hash = ''
        self._update_sync_meta(
            lambda meta, name=skill_name, ch=content_hash: meta.setdefault(
                'installed_deps', {}
            ).__setitem__(name, ch)
        )

    def note_dep_failed(self, skill_name: str) -> None:
        self.deps_failed.add(skill_name)

    def clear_dep_failed(self, skill_name: str) -> None:
        self.deps_failed.discard(skill_name)

    def clear_installed_deps(self) -> None:
        """Forget every recorded dep hash — the shared venv was
        recreated, so the packages are gone even where the hashes say
        ``installed``. Without this, a venv rebuild would make every
        readiness check skip installs that are actually missing."""
        self._update_sync_meta(lambda meta: meta.update({'installed_deps': {}}))
        logger.info('Cleared installed_deps (shared venv recreated)')

    def _deps_record(self) -> dict:
        installed = self._read_sync_meta().get('installed_deps', {})
        return installed if isinstance(installed, dict) else {}

    # ── Staging (atomic tree updates) ───────────────────

    def _get_local_source(self) -> Path | None:
        """Find bundled skills tree via importlib.resources.

        The subdir (``skills`` legacy vs ``skills_v2``) is pinned by
        :data:`app.config.SKILLS_SUBDIR` — the one place that decides which
        skill tree this release line ships and syncs. See
        docs/browser-use-0.13-migration.md.
        """
        try:
            ref = importlib.resources.files('app') / SKILLS_SUBDIR
            p = Path(str(ref))
            return p if p.is_dir() else None
        except Exception:
            return None

    @property
    def source_dir(self) -> Path | None:
        return self._get_local_source()

    def _get_source_dirs(self) -> list[Path]:
        """Skill source dirs to sync: core's ``app/skills`` + plugins'.

        ``app/skills`` is core's own bundled source (public OSS skills
        stay there — it is NOT a plugin contribution), so it stays the
        primary/first source. Plugins (e.g. external customer
        wheels) register ADDITIONAL skill dirs via :mod:`app.plugins`,
        appended here. De-duped on resolved path, order preserved, so a
        plugin can't double-sync an already-listed skill dir.
        """

        sources: list[Path] = []
        local = self._get_local_source()
        if local:
            sources.append(local)
        sources.extend(registered_skill_sources())
        seen: set[Path] = set()
        ordered: list[Path] = []
        for s in sources:
            rp = s.resolve()
            if s.is_dir() and rp not in seen:
                seen.add(rp)
                ordered.append(s)
        return ordered

    async def fetch(self) -> dict:
        """Sync built-in + plugin skill dirs to the workspace.

        Each skill directory is replaced atomically: build it in the
        staging root beside the tree, then rename it into place. The
        staging root is never inside ``.claude/`` — that whole tree is
        copied into every task workspace. User-created skills (no
        matching source dir) are left untouched.

        Serialized with an asyncio.Lock so concurrent task launches
        don't race.

        """
        srcs = self._get_source_dirs()
        if not srcs:
            return {
                'synced': False,
                'reason': 'No skills/ in installed package',
            }

        async with self._lock:
            return await self._fetch_locked(srcs)

    async def _fetch_locked(self, srcs: list[Path]) -> dict:
        """Inner fetch, called under lock."""
        # The tree lock is the one contract for skills-tree mutation
        # (and for the task-workspace copy) — see
        # ``app.workspace.skills_tree``. Held only around the mirror;
        # the dep install below touches the venv, not the tree.
        async with skills_tree.hold():
            replaced, skipped = await asyncio.to_thread(
                self._sync_skill_dirs, srcs
            )

        # Skill DEP installs no longer run here: EnvPrepare
        # (app/workspace/env_prepare.py) is the one owner of the
        # venv → bootstrap → deps chain, kicked at boot and retried
        # on its sync-job cadence.

        logger.info(
            'Skills sync (local): %d replaced, %d unchanged',
            replaced,
            skipped,
        )
        return {
            'synced': True,
            'replaced': replaced,
            'skipped': skipped,
        }

    def _sync_skill_dirs(self, srcs: list[Path]) -> tuple[int, int]:
        """Mirror the source trees into the skills tree (blocking work).

        Tree compares, copies, atomic swaps and deletions — grouped so
        ``_fetch_locked`` can hand the whole mirror to one thread while
        it keeps holding the lock. Returns ``(replaced, skipped)``.
        """
        self._dest_dir.mkdir(parents=True, exist_ok=True)
        replaced = 0
        skipped = 0
        synced_names: list[str] = []
        # First source wins on a skill-NAME collision: core's app/skills
        # (always srcs[0]) must not be silently shadowed by a same-named
        # skill from a later plugin source. Dedup on name, not path.
        seen_names: set[str] = set()

        for src in srcs:
            for src_skill in sorted(src.iterdir()):
                if not src_skill.is_dir():
                    continue
                if src_skill.name.startswith(('.', '_')):
                    continue
                if src_skill.name in seen_names:
                    logger.warning(
                        'Skill %r from %s shadowed by an earlier source; '
                        'skipping',
                        src_skill.name,
                        src,
                    )
                    continue
                seen_names.add(src_skill.name)

                synced_names.append(src_skill.name)
                dest_skill = self._dest_dir / src_skill.name

                # Quick content check: skip if unchanged
                if (
                    dest_skill.is_dir()
                    and not dest_skill.is_symlink()
                    and self._skill_unchanged(src_skill, dest_skill)
                ):
                    skipped += 1
                    continue

                # A swap over an EXISTING dir/symlink supersedes
                # whatever the user had there ("first source wins" is
                # the mirror rule) — the lockfile must stop claiming
                # user ownership the moment that lands, and the log
                # must say so instead of swapping silently.
                if dest_skill.exists():
                    self._note_takeover(src_skill.name)

                # Atomic replace: build beside the tree, rename in.
                tmp = self._make_staging(f'{src_skill.name}_')
                try:
                    # mkdtemp creates the dir; copy into it with
                    # dirs_exist_ok so it can populate the existing
                    # empty temp dir.
                    shutil.copytree(
                        src_skill,
                        tmp,
                        ignore=_COPY_IGNORE,
                        dirs_exist_ok=True,
                    )
                    self._swap_in(tmp, dest_skill)
                except Exception:
                    _remove(tmp)
                    raise
                replaced += 1

        # In-place-upgrade cleanup: the browser skill was renamed
        # browser-use -> browser-harness in the browser-use 0.13
        # migration (docs/browser-use-0.13-migration.md). On a client
        # upgraded in place, the stale 0.12 ``browser-use`` skill lingers
        # in the workspace next to the new ``browser-harness`` and could
        # be auto-discovered / loaded instead — feeding the agent 0.12
        # subcommand syntax against a 0.13 binary. Remove it whenever the
        # current source ships ``browser-harness`` and not ``browser-use``.
        # Scoped to that exact rename, so it can never touch a
        # user-created skill or a legitimately-shipped ``browser-use``.
        if 'browser-harness' in seen_names and 'browser-use' not in seen_names:
            stale = self._dest_dir / 'browser-use'
            if stale.is_dir() and not stale.is_symlink():
                shutil.rmtree(stale, ignore_errors=True)
                replaced += 1
                logger.info(
                    'Removed superseded browser-use skill '
                    '(renamed to browser-harness in the 0.13 migration)'
                )

        # Mirror the PACKAGE's set too: a release that drops a skill
        # must drop it locally, without waiting for the remote job to
        # notice. Scoped to skills the previous boot saw the package
        # ship — a remote-only skill is never in that set and is left
        # for the remote job to own.
        self._reap_dropped_package_skills(synced_names)

        # Track synced skills from source dirs (not dest contents)
        self._update_synced_skills(synced_names)
        return replaced, skipped

    def _note_takeover(self, name: str) -> None:
        """The lockfile must not go on lying after a mirror swap.

        When this release ships a built-in under a slug the USER
        already owns (an import with ``source=url``, or a hand-made
        entry), the swap replaces their tree with maintainer content.
        A stale entry would have ``manage_skill(list)``/the UI keep
        reporting it as the user's import — and if the built-in is
        later reaped, the entry would RESURRECT the gone tree as
        "imported". Drop the entry and log the supersession.
        """
        lock_path = self._dest_dir / 'skills.lock.json'
        if not lock_path.exists():
            return
        taken: list = []

        def _drop(data: dict) -> None:
            entry = (data.get('skills') or {}).pop(name, None)
            if entry is not None:
                taken.append(entry)

        update_json_file(lock_path, _drop)
        if taken:
            entry = taken[0]
            logger.warning(
                'Built-in sync superseded the user-owned skill %r '
                '(lockfile entry removed — was source=%s origin=%s)',
                name,
                entry.get('source'),
                entry.get('origin_url'),
            )

    @staticmethod
    def _skill_unchanged(src_dir: Path, dest_dir: Path) -> bool:
        """Check if all source files exist in dest with same content."""
        for src_file in src_dir.rglob('*'):
            if not src_file.is_file():
                continue
            if src_file.name.startswith('.'):
                continue
            if src_file.name in _PACKAGE_ONLY_SUFFIXES:
                continue
            if '__pycache__' in src_file.parts:
                continue
            dest_file = dest_dir / src_file.relative_to(src_dir)
            if not dest_file.exists():
                return False
            try:
                if src_file.read_bytes() != dest_file.read_bytes():
                    return False
            except Exception:
                return False
        # Also check dest doesn't have extra files or stale dirs
        for dest_path in dest_dir.rglob('*'):
            rel_parts = dest_path.relative_to(dest_dir).parts
            # Treat any .venv or __pycache__ path component as stale
            if '__pycache__' in rel_parts or '.venv' in rel_parts:
                return False
            if not dest_path.is_file():
                continue
            if dest_path.name.startswith('.'):
                continue
            src_file = src_dir / dest_path.relative_to(dest_dir)
            if not src_file.exists():
                return False
        return True

    # ── Inventory (.sync_meta.json) ─────────────────────

    # NOTE: this file holds INVENTORY only — which skill dirs this
    # manager put on disk (``synced_skills``) and which requirements.txt
    # hashes are already pip-installed (``installed_deps``); a
    # ``gws_installed`` key older releases wrote is no longer read
    # (Google Workspace is a managed platform now,
    # ``app.cli_integrations.gws``). Schedule
    # state (last sync, upstream commit, ...) lives in the ``sync_state``
    # table; see app/sync/state.py.

    @property
    def _sync_meta_path(self) -> Path:
        # Derive from ``self._dest_dir`` so test fixtures that
        # override ``_dest_dir`` to a tmp dir also redirect the meta
        # file. Using a module-level constant instead would leak
        # inventory between test runs on hosts where ``~/.vibe-seller``
        # persists (self-hosted CI).
        return self._dest_dir / '.sync_meta.json'

    def _read_sync_meta(self) -> dict:
        """Read .sync_meta.json."""
        return read_json_object(self._sync_meta_path)

    def _update_sync_meta(self, mutate: Callable[[dict], None]) -> None:
        """Read-modify-write .sync_meta.json, serialised across threads.

        Every write to this file goes through the shared
        :func:`app.utils.json_file.update_json_file` — including the
        boot migration's legacy-key trim — so this is the manager's
        only write path (#204). The mutation runs as a plain function:
        it cannot ``await``, so no caller can hold the dict across an
        ``await`` (a pip install, a DB write) and write a stale copy
        back over concurrent changes. Mutations must MERGE their keys
        into ``meta``, never replace sibling keys. ``update_json_file``
        holds a lock over the whole read-modify-write, so writers on
        worker threads (the skills mirror) and on the event loop
        cannot interleave.
        """
        update_json_file(self._sync_meta_path, mutate)

    def get_synced_skills(self) -> set[str]:
        """Return set of skill names synced by this manager."""
        return set(self._read_sync_meta().get('synced_skills', []))

    def _reap_dropped_package_skills(self, shipped: list[str]) -> None:
        """Delete package skills the installed package no longer ships.

        Same mirror rule as the remote tier, same guard: a run that
        would delete most of the tree is refused and nothing changes.
        """
        previous = set(self._read_sync_meta().get('package_skills') or [])
        now = set(shipped)
        dropped = sorted(
            name
            for name in previous - now
            if name in self.get_synced_skills()
            and (self._dest_dir / name).is_dir()
        )
        if dropped and len(dropped) * 2 > max(len(previous), 1):
            logger.warning(
                'refusing to drop %d of %d package skills',
                len(dropped),
                len(previous),
            )
            return
        for name in dropped:
            _remove(self._dest_dir / name)
            logger.info('Dropped package skill %s (no longer shipped)', name)

        def _record(meta: dict) -> None:
            meta['package_skills'] = sorted(now)

        self._update_sync_meta(_record)

    def _forget_synced_skills(self, names: list[str]) -> None:
        """Drop skills sync removed from the inventory."""

        def _drop(meta: dict) -> None:
            remaining = set(meta.get('synced_skills') or []) - set(names)
            meta['synced_skills'] = sorted(remaining)

        self._update_sync_meta(_drop)

    def _update_synced_skills(self, names: list[str]) -> None:
        """Merge skill names into .sync_meta.json."""

        def _merge(meta: dict) -> None:
            existing = set(meta.get('synced_skills', []))
            existing.update(names)
            meta['synced_skills'] = sorted(existing)

        self._update_sync_meta(_merge)

    # ── Remote sync ─────────────────────────────────────

    async def probe_remote(
        self, client: httpx.AsyncClient, etag: str | None = None
    ) -> dict:
        """Ask GitHub for the latest commit of this skill tree.

        See :func:`app.sync.github.probe_commit`. ``etag`` is the
        validator stored from the previous probe; a 304 answer is the
        common case and costs nothing against the rate limit.
        """
        return await github_probe.probe_commit(
            client, f'app/{SKILLS_SUBDIR}', etag=etag
        )

    async def do_remote_sync(self, client: httpx.AsyncClient) -> dict:
        """Download files from remote URL using MANIFEST.txt.

        Remote sync NEVER overwrites a file that exists in the local
        package source. Rationale: the installed package version is
        the authoritative content for the lifetime of that version —
        ``pip install vibe-seller==X.Y.Z`` is the user's signed-up
        contract. Remote sync exists to add NEW skills shipped after
        the user's release, not to silently mutate skills the user
        already has.

        Without this guard, a dev-checkout or in-flight CI run gets
        its local skills clobbered by the public-main version, which
        in CI manifested as the skill-prereq hook silently never
        seeing the new ``requires:`` frontmatter field.

        Every network read happens before the first disk write (see
        :meth:`_apply_downloads`) so the tree is never left
        half-updated in front of a task launch's ``copytree``.
        """
        base_url = SKILLS_REPO_URL.rstrip('/')
        local_source = self._get_local_source()
        try:
            # 1. Fetch MANIFEST.txt
            resp = await client.get(
                f'{base_url}/MANIFEST.txt',
                timeout=15,
            )
            if resp.status_code != 200:
                err = (
                    'Failed to fetch skills MANIFEST.txt: '
                    f'HTTP {resp.status_code}'
                )
                logger.warning(err)
                return {'status': 'failed', 'error': err}

            files = [
                line.strip()
                for line in resp.text.splitlines()
                if line.strip() and not line.startswith('#')
            ]
            if not files:
                # An empty (or unparseable) manifest is not "upstream is
                # empty" — it is a broken answer, and treating it as the
                # former would delete the tree.
                err = 'skills MANIFEST.txt is empty; refusing to delete'
                logger.warning(err)
                return {'status': 'failed', 'error': err, 'deleted': 0}

            # 2. Download each file into memory. All awaits end here.
            downloads: dict[str, bytes] = {}
            listed = set(files)
            failed: set[str] = set()
            local_skips = 0
            for rel_path in files:
                # Path traversal validation (resolve follows symlinks)
                resolved = (self._dest_dir / rel_path).resolve()
                if not str(resolved).startswith(str(self._dest_dir.resolve())):
                    logger.warning(
                        'Path traversal in MANIFEST: %s',
                        rel_path,
                    )
                    continue

                # Local-package precedence: if this file exists in
                # the installed package, the package version is
                # authoritative — do not let remote overwrite it.
                if local_source and (local_source / rel_path).is_file():
                    local_skips += 1
                    continue

                url = f'{base_url}/{rel_path}'
                try:
                    file_resp = await client.get(url, timeout=15)
                except Exception as e:
                    logger.warning('Error downloading %s: %s', rel_path, e)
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

            # 3. Put it on disk, atomically. Tree walks + renames are
            # blocking: one thread hop for the whole apply, under the
            # skills-tree lock (see ``app.workspace.skills_tree``).
            async with skills_tree.hold():
                applied = await asyncio.to_thread(
                    self._apply_downloads, downloads, listed, failed
                )
            if applied.get('failed'):
                # A listed file we could not fetch is not an upstream
                # deletion: keep the tree, keep last_ok_at where it is,
                # and retry next cadence.
                err = f'{applied["failed"]} files failed to download'
                logger.warning('Skills sync (remote): %s', err)
                return {
                    'status': 'failed',
                    'error': err,
                    'copied': applied['copied'],
                    'skipped': applied['skipped'],
                    'deleted': 0,
                    'needs_restart': applied['needs_restart'],
                }
            if applied.get('refused'):
                err = str(applied['refused'])
                logger.warning('Skills sync (remote): %s', err)
                return {
                    'status': 'failed',
                    'error': err,
                    'copied': 0,
                    'skipped': 0,
                    'deleted': 0,
                    'needs_restart': False,
                }

            # Track synced skill dirs from manifest (not dest)
            manifest_skill_dirs: set[str] = set()
            for rel_path in files:
                parts = Path(rel_path).parts
                if parts:
                    manifest_skill_dirs.add(parts[0])
            self._update_synced_skills(sorted(manifest_skill_dirs))

            # Post-sync: install deps into shared venv
            # New requirements landed: kick the ONE installer (lazy
            # import — env_prepare imports this module).
            from app.workspace.env_prepare import env_prepare  # noqa: PLC0415

            asyncio.create_task(env_prepare.run_once())

            applied['skipped'] += local_skips
            logger.info(
                'Skills sync (remote): %d copied, %d unchanged, %d deleted',
                applied['copied'],
                applied['skipped'],
                applied['deleted'],
            )
            if applied['copied']:
                await self._log_sync_event(
                    'success',
                    f'Synced {applied["copied"]} skill files from remote',
                )
            return {
                'status': 'success',
                'copied': applied['copied'],
                'skipped': applied['skipped'],
                'deleted': applied['deleted'],
                'needs_restart': applied['needs_restart'],
            }

        except Exception as e:
            err = f'Remote skills sync error: {e}'
            logger.warning(err)
            await self._log_sync_event('failed', err)
            return {'status': 'failed', 'error': err}

    # ── System event logging ────────────────────────────

    async def _log_sync_event(
        self,
        status: str,
        details: str,
    ) -> None:
        """Log a sync result as a system Event."""
        try:
            async with async_session() as db:
                event = Event(
                    title=f'Skills sync: {status}',
                    description=details,
                    status=('resolved' if status == 'success' else 'open'),
                    created_by=AI_BOT_USER_ID,
                    platform='system',
                )
                db.add(event)
                await db.commit()
        except Exception as e:
            logger.warning('Failed to log sync event: %s', e)


# Singleton
skills_sync = SkillsSyncManager()
