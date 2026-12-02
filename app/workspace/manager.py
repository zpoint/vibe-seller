"""WorkspaceManager: manages the ~/.vibe-seller/ directory.

Git-managed, contains ``.claude/skills/`` (auto-discovered via
``--add-dir``), ``knowledge/`` (shared platform knowledge), and
``stores/<slug>/`` (per-store profiles and accumulated knowledge).
"""

import asyncio
from collections.abc import Collection
import logging
import os
from pathlib import Path
import re
import shutil
import time

import git as gitlib

from app.config import VIBE_SELLER_DIR
from app.errors import LaunchError
from app.platform import agent_venv_python
from app.system_proxy import GITHUB, checked_download_env_async
from app.text_utils import sanitize_text
from app.workspace import proc_guard, skills_tree, task_links, venv_bootstrap
from app.workspace.actor import current_actor
from app.workspace.fs_walk import safe_stat, tolerant_rglob
from app.workspace.git_run import run_git
from app.workspace.ignored_paths import (
    RUNTIME_DIRS,
    purge_ignored_history,
    untrack_ignored,
)
from app.workspace.paths import WorkspacePaths
from app.workspace.skills_manager import (
    SkillsMixin,
    parse_yaml_frontmatter,
)
from app.workspace.store_data_migrate import migrate_store_data
from app.workspace.store_profile import scaffold_store_profile
from app.workspace.structured_stores import collect_store_entries
from app.workspace.templates import WORKSPACE_CLAUDE_MD

logger = logging.getLogger(__name__)

# Kept when a retry wipes a task workspace (``clean=True``). ``uploads/``
# holds files the USER supplied — create-time attachments and chat
# uploads — not run output. They are referenced by ``task_attachments``
# rows that a retry does not delete, and ``uploaded_files_note()`` reads
# them off disk to build every run's prompt. Wiping them turned a retry
# of an image task back into the "where is the image?" bug that putting
# attachments in the workspace was meant to fix.
PRESERVED_ON_CLEAN = ('uploads',)


class WorkspaceManager(SkillsMixin):
    """File operations + git auto-commit for ~/.vibe-seller/."""

    def __init__(self, root: Path | None = None):
        self.root = root or VIBE_SELLER_DIR
        # The path-confinement policy (containment, the skills-symlink
        # rule, the read-only L1 tree) — see app/workspace/paths.py.
        self._paths = WorkspacePaths(self.root)
        self._repo: gitlib.Repo | None = None
        # Serialise git subprocesses; concurrent tasks race on index.lock.
        self._git_lock = asyncio.Lock()
        # Serialise shared-venv creation (boot build vs agent ensure_init).
        self._venv_lock = asyncio.Lock()
        # Whether the shared venv has working pip/uv, as of the last
        # ``ensure_init`` (None = never checked). The task launch reads
        # this to tell the user the task proceeds without some
        # components (notice ``env_partial``) instead of guessing.
        self.venv_tools_ready: bool | None = None

    async def ensure_init(self, *, create_venv: bool = True):
        """Ensure workspace directory exists and is a git repo.

        ``create_venv=False`` skips the slow cold venv build so server
        boot never blocks ``/api/health`` — it's built in the background
        (``ensure_shared_venv``); agent runs use the default and await
        the venv before launching, so nothing runs without it.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / '.claude' / 'skills').mkdir(parents=True, exist_ok=True)
        (self.root / 'knowledge').mkdir(parents=True, exist_ok=True)
        (self.root / 'stores').mkdir(parents=True, exist_ok=True)
        # The skills lockfile is scaffold too — built once at init.
        await self._ensure_lockfile_scaffold()
        # Per-store RUN DATA lives outside stores/ (never surfaces as
        # knowledge, still git-tracked). First boot after a layout bump
        # relocates old artifacts → store-data/<YYYY-MM>/; then O(1).
        await asyncio.to_thread(migrate_store_data, self.root)

        # Generate workspace CLAUDE.md (write-once)
        claude_md = self.root / 'CLAUDE.md'
        if not claude_md.exists():
            await asyncio.to_thread(claude_md.write_text, WORKSPACE_CLAUDE_MD)

        # .gitignore is complete BEFORE the first commit: committing first
        # is how a pre-existing .gitignore without data/ put the app
        # database into the initial commit and then every task's commit.
        gitignore = self.root / '.gitignore'
        if not gitignore.exists():
            await asyncio.to_thread(
                gitignore.write_text,
                '*.pyc\n__pycache__/\n.DS_Store\n.venv/\nconfig/\n*.db-wal\n*.db-shm\n',
            )
        content = gitignore.read_text()
        # Whole lines, not substrings: 'r/' is inside '.cursor/'.
        present = {line.strip() for line in content.splitlines()}
        # Anchored ('/bin/'), because an unanchored 'bin/' also ignores a
        # bin/ folder inside knowledge/, a store or a skill. A legacy
        # unanchored line counts as present and is left as it is: anchoring
        # it now would start committing nested folders it has always kept
        # out.
        additions = [
            f'/{d}/'
            for d in RUNTIME_DIRS
            if f'{d}/' not in present and f'/{d}/' not in present
        ]
        if '*.db-journal' not in present:
            additions.append('*.db-journal')
        if additions:
            data = content.rstrip() + '\n' + '\n'.join(additions) + '\n'
            await asyncio.to_thread(gitignore.write_text, data)

        git_dir = self.root / '.git'
        if not git_dir.exists():
            await self._run_git('init')
            await self._run_git('add', '-A')
            await self._run_git('commit', '-m', 'Initial workspace setup')

        # Ignoring a path does not untrack it: a workspace whose
        # .gitignore gained data/ after its first commit went on committing
        # the app database after every task (see ignored_paths).
        await untrack_ignored(self.root, self._git_lock)

        # Ensure the venv DIRECTORY exists (the launch's only venv
        # wait — local, guarded). The pip/uv bootstrap is EnvPrepare's
        # network work and is deliberately not waited for here.
        # create_venv=False (boot/read paths) skips even this.
        if create_venv:
            await self.ensure_venv_dir()

    async def purge_ignored_history(self) -> bool:
        """One-shot, at boot, in the background: drop ignored runtime
        paths from the workspace history (see ignored_paths)."""
        try:
            return await purge_ignored_history(self.root, self._git_lock)
        except Exception:
            logger.exception('purge_ignored_history failed')
            return False

    async def ensure_shared_venv(self):
        """Build the shared agent venv (run as a boot background task so a
        cold ``uv venv`` doesn't block readiness; idempotent + lock-
        guarded, races safely with an agent run's ``ensure_init()``)."""
        await self._ensure_venv()

    @property
    def venv_dir(self) -> Path:
        """The shared agent venv directory."""
        return self.root / '.venv'

    async def ensure_venv_dir(self) -> None:
        """Ensure the venv DIRECTORY exists — the launch path's only
        environment wait (B'): local and fast when a Python is
        available, guarded + typed when uv must download a managed
        one. The pip/uv BOOTSTRAP is deliberately NOT here — it is
        network work owned by EnvPrepare (``ensure_shared_venv``);
        a launch must never wait for it. The lock-free fast path is
        the point: a bootstrap holding the lock (downloading pip/uv
        on a slow link) must not park every launch behind it when the
        directory already exists and its python runs."""
        if self.venv_dir.exists() and await venv_bootstrap.python_runnable(
            self.venv_dir
        ):
            return
        async with self._venv_lock:
            await self._ensure_venv_dir_locked()

    async def _ensure_venv(self):
        """Create the shared agent venv at ~/.vibe-seller/.venv/ (uv venv
        + pip/uv bootstrap; re-bootstraps if tools are missing).
        Lock-guarded against concurrent ``uv venv`` invocations.

        On return, ``venv_tools_ready`` says whether the venv has
        working pip/uv (a bootstrap that failed or stalled is
        tolerated — the dir exists, so agent PATH is right and only
        skill scripts are degraded)."""
        async with self._venv_lock:
            await self._ensure_venv_dir_locked()
            venv_dir = self.venv_dir
            if await venv_bootstrap.venv_tools_ok(venv_dir):
                self.venv_tools_ready = True
                return
            logger.info('Venv missing tools, bootstrapping pip/uv')
            await venv_bootstrap.bootstrap_venv_tools(venv_dir)
            self.venv_tools_ready = await venv_bootstrap.venv_tools_ok(venv_dir)

    async def _ensure_venv_dir_locked(self) -> None:
        venv_dir = self.venv_dir
        if venv_dir.exists():
            # Is python3 itself broken (not just missing tools)?
            if not await venv_bootstrap.python_runnable(venv_dir):
                logger.warning(
                    'Venv python3 broken, recreating: %s',
                    venv_dir,
                )
                broken = venv_dir.with_name(f'.venv.broken.{time.time_ns()}')
                try:
                    venv_dir.rename(broken)
                except (FileNotFoundError, FileExistsError):
                    pass  # concurrent caller handled it
                try:
                    await asyncio.to_thread(shutil.rmtree, broken)
                except Exception:
                    logger.warning(
                        'Failed to remove broken venv: %s',
                        broken,
                        exc_info=True,
                    )
                # The packages are gone with the old venv: forget the
                # recorded dep hashes or every later readiness check
                # would skip installs that are actually missing.
                self._forget_installed_deps()
                # Fall through to create fresh venv
            else:
                # The directory exists and its python runs: the
                # directory need is SATISFIED. Re-running ``uv venv``
                # here would fail on the existing dir (and, tools
                # missing, rmtree it below!) — re-bootstrapping tools
                # is ``_ensure_venv``'s step, not this one's.
                return
        logger.info('Creating shared agent venv at %s', venv_dir)
        # ``uv venv`` may download a managed Python (astral-sh/
        # python-build-standalone, served from GitHub releases) when
        # no local interpreter matches — a DOWNLOAD, so it goes
        # through the system-proxy decision like every other download
        # (a bare inherit-the-server-env uv would ignore a dead OS
        # proxy; see app/system_proxy.py).
        proc = await asyncio.create_subprocess_exec(
            'uv',
            'venv',
            str(venv_dir),
            '--python',
            agent_venv_python(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=await checked_download_env_async((GITHUB,)),
        )
        timed_out, (_out, stderr_bytes) = await proc_guard.run_guarded(
            proc, what='uv venv'
        )
        if timed_out or proc.returncode != 0:
            # Kill/tree-kill and venv-dir cleanup already happened in
            # the guard; a partial venv dir must not survive (PATH
            # wiring would prepend a broken bin for the whole session)
            # — unless someone else finished a build concurrently.
            if venv_dir.exists() and await venv_bootstrap.venv_tools_ok(
                venv_dir
            ):
                return
            await asyncio.to_thread(shutil.rmtree, venv_dir, True)
            stderr = stderr_bytes.decode() if stderr_bytes else ''
            raise LaunchError(
                f'Failed to create agent venv at {venv_dir}: '
                + ('no progress (network?)' if timed_out else stderr)
            )
        self._forget_installed_deps()

    def _forget_installed_deps(self) -> None:
        """Invalidate the skills' recorded dep hashes (venv recreated)."""
        # Lazy import of the SINGLETON: the module imports
        # VIBE_SELLER_DIR from here, so a module-level import would be
        # circular.
        from app.workspace.skills_sync import (  # noqa: PLC0415
            skills_sync as _skills_sync,
        )

        _skills_sync.clear_installed_deps()

    async def list_tree(self) -> list[dict]:
        """Return a flat list of all files in the workspace."""
        await self.ensure_init()
        return await asyncio.to_thread(self._list_tree_entries)

    def _list_tree_entries(self) -> list[dict]:
        """Walk the workspace tree (blocking; vanished paths skipped)."""
        items = []
        for path in sorted(tolerant_rglob(self.root)):
            if (
                '.git' in path.parts
                or '.venv' in path.parts
                or 'tasks' in path.parts
            ):
                continue
            rel = path.relative_to(self.root)
            stat = safe_stat(path)
            if stat is None:
                continue
            items.append({
                # Always '/'-separated: callers (the UI tree, the MCP
                # read_knowledge filters) match on POSIX prefixes, and
                # str() would give 'knowledge\\x.md' on native Windows.
                'path': rel.as_posix(),
                'is_dir': path.is_dir(),
                'size': stat.st_size if path.is_file() else 0,
            })
        return items

    async def read_file(self, rel_path: str) -> str:
        """Read a file from the workspace.

        Skill reads (``.claude/skills/<slug>``) follow symlinks for
        the web UI (maintainer-installed external skills) but stay
        contained for API-token callers — see ``resolve_file``. Every
        other tree keeps the strict ``_safe_path`` guard.
        """
        file_path = self.resolve_file(rel_path)
        try:
            return file_path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            # Platform exports (csv/tsv) may be GB18030.
            try:
                return file_path.read_text(encoding='gb18030')
            except UnicodeDecodeError:
                raise ValueError(
                    f'Binary file (use /api/workspace/file/raw): {rel_path}'
                )

    def resolve_file(self, rel_path: str) -> Path:
        """Validated absolute path for a workspace file.

        The policy (containment, the skills-symlink rule) lives in
        ``app/workspace/paths.py`` (``WorkspacePaths.resolve_file``);
        this keeps the manager's own name working for every existing
        call site (``routers/workspace.py`` passes it as a callable).
        """
        return self._paths.resolve_file(rel_path)

    def _reject_l1_write(self, rel_path: str) -> None:
        """Raise if rel_path targets read-only L1 knowledge.

        The rule lives in ``app/workspace/paths.py``.
        """
        self._paths.reject_l1_write(rel_path)

    async def write_file(self, rel_path: str, content: str) -> None:
        """Write a file and auto-commit.

        Content reaching here is agent-authored, so it is sanitized at
        this boundary: a lone surrogate would make the UTF-8 encode
        below raise and surface to the agent as an opaque tool error.
        See ``app.text_utils``.
        """
        await self.ensure_init()
        file_path = self._safe_path(rel_path)
        self._reject_l1_write(rel_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(
            file_path.write_text, sanitize_text(content), encoding='utf-8'
        )
        await self._auto_commit(f'Update {rel_path}')

    async def delete_file(self, rel_path: str) -> None:
        """Delete a file and auto-commit."""
        file_path = self._safe_path(rel_path)
        self._reject_l1_write(rel_path)
        if file_path.is_file():
            file_path.unlink()
        elif file_path.is_dir():
            await asyncio.to_thread(shutil.rmtree, file_path)
        else:
            raise FileNotFoundError(f'Not found: {rel_path}')
        await self._auto_commit(f'Delete {rel_path}')

    def _parse_yaml_frontmatter(self, text: str) -> dict:
        """Parse YAML frontmatter from a markdown file (--- delimited).

        Delegates to ``skills_manager.parse_yaml_frontmatter`` — one
        parser for the workspace, so the skill import's slug rule and
        the listings cannot drift apart.
        """
        return parse_yaml_frontmatter(text)

    async def get_structured(self) -> dict:
        """Return workspace organized by section for the UI."""
        await self.ensure_init()
        return await asyncio.to_thread(self._structured_snapshot)

    def _structured_snapshot(self) -> dict:
        """Build the tree snapshot (blocking — runs in a thread)."""
        knowledge_dir = self.root / 'knowledge'
        skills_dir = self.root / '.claude' / 'skills'

        # Collect skills (built-in from _builtin/ + user top-level)
        skills = []
        if skills_dir.is_dir():
            lockfile = self._read_lockfile()

            # Helper to collect one skill directory
            def _collect_skill(skill_path, source, origin_url=''):
                files = []
                description = ''
                for f in sorted(tolerant_rglob(skill_path)):
                    if f.is_file() and '.git' not in f.parts:
                        if '.venv' in f.parts:
                            continue
                        if '__pycache__' in f.parts:
                            continue
                        if f.suffix == '.pyc':
                            continue
                        stat = safe_stat(f)
                        if stat is None:
                            continue
                        rel = f.relative_to(self.root)
                        files.append({
                            'path': str(rel),
                            'name': f.name,
                            'size': stat.st_size,
                        })
                        if f.name == 'SKILL.md':
                            try:
                                fm = self._parse_yaml_frontmatter(
                                    f.read_text(encoding='utf-8')
                                )
                                description = fm.get(
                                    'description',
                                    '',
                                )
                            except Exception:
                                pass
                return {
                    'slug': skill_path.name,
                    'path': str(skill_path.relative_to(self.root)),
                    'files': files,
                    'file_count': len(files),
                    'description': description,
                    'source': source,
                    'origin_url': origin_url,
                }

            # All skills are direct children of skills/
            synced = self._read_synced_skills(skills_dir)
            for skill_path in sorted(skills_dir.iterdir()):
                if not skill_path.is_dir():
                    continue
                if skill_path.name.startswith('.'):
                    continue
                lock_entry = lockfile['skills'].get(skill_path.name, {})
                if skill_path.name in synced:
                    source = 'builtin'
                    origin_url = ''
                elif lock_entry.get('source') == 'url':
                    source = 'imported'
                    origin_url = lock_entry.get('origin_url', '')
                else:
                    source = 'custom'
                    origin_url = ''
                skills.append(_collect_skill(skill_path, source, origin_url))

        # One entry per store: stores/ (knowledge) + store-data/ (run
        # data) joined by slug in the backend — see structured_stores.
        store_profiles = collect_store_entries(self.root)

        # Collect knowledge files, split into project (synced from repo) and local
        project_knowledge_dir = knowledge_dir / 'project'
        project_knowledge = []
        local_knowledge = []
        if knowledge_dir.is_dir():
            for f in sorted(tolerant_rglob(knowledge_dir)):
                if not f.is_file():
                    continue
                if '.git' in f.parts or '__pycache__' in f.parts:
                    continue
                stat = safe_stat(f)
                if stat is None:
                    continue
                rel = f.relative_to(self.root)
                entry = {
                    'path': str(rel),
                    'name': f.name,
                    'size': stat.st_size,
                }
                if project_knowledge_dir.is_dir() and f.is_relative_to(
                    project_knowledge_dir
                ):
                    project_knowledge.append(entry)
                else:
                    local_knowledge.append(entry)

        # Collect root-level files (gitignore, etc.)
        root_files = []
        for f in sorted(self.root.iterdir()):
            if f.is_file() and f.name != '.DS_Store':
                stat = safe_stat(f)
                if stat is None:
                    continue
                root_files.append({
                    'path': f.name,
                    'name': f.name,
                    'size': stat.st_size,
                })

        return {
            'skills': skills,
            'store_profiles': store_profiles,
            'project_knowledge': project_knowledge,
            'local_knowledge': local_knowledge,
            'root_files': root_files,
        }

    async def create_store_profile(
        self,
        slug: str,
        name: str,
        platform: str = '',
        country: str = '',
        backend: str = 'chrome',
    ) -> str:
        """Scaffold store profile directory.

        The files a new store starts with are written by
        ``app.workspace.store_profile.scaffold_store_profile`` (which
        also validates the slug — the layer that builds the path); the
        manager keeps the git commit and the public method name.
        """
        store_dir = await asyncio.to_thread(
            scaffold_store_profile, self.root, slug, name, backend
        )
        await self._auto_commit(f'Create store profile: {name}')
        return str(store_dir.relative_to(self.root))

    def _get_repo(self) -> gitlib.Repo:
        """Get or create GitPython Repo for the workspace."""
        if self._repo is None or not (self.root / '.git').exists():
            self._repo = gitlib.Repo(str(self.root))
        return self._repo

    async def file_history(
        self, rel_path: str, max_count: int = 50
    ) -> list[dict]:
        """Return git log for a file (commit sha, message, date, author)."""
        self._safe_path(rel_path)  # validate path
        repo = self._get_repo()

        def _log():
            commits = list(
                repo.iter_commits(paths=rel_path, max_count=max_count)
            )
            return [
                {
                    'sha': c.hexsha[:12],
                    'message': c.message.strip(),
                    'date': c.committed_datetime.isoformat(),
                    'author': str(c.author),
                }
                for c in commits
            ]

        return await asyncio.get_event_loop().run_in_executor(None, _log)

    async def file_at_commit(self, rel_path: str, commit_sha: str) -> str:
        """Return file content at a specific commit."""
        self._safe_path(rel_path)  # validate path
        repo = self._get_repo()

        def _show():
            commit = repo.commit(commit_sha)
            # Use forward slashes for git tree paths
            blob = commit.tree / rel_path.replace('\\', '/')
            return blob.data_stream.read().decode('utf-8')

        return await asyncio.get_event_loop().run_in_executor(None, _show)

    async def reset_file_to_commit(
        self, rel_path: str, commit_sha: str
    ) -> None:
        """Reset a file to a specific commit version and auto-commit."""
        self._reject_l1_write(rel_path)
        content = await self.file_at_commit(rel_path, commit_sha)
        file_path = self._safe_path(rel_path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(file_path.write_text, content, encoding='utf-8')
        await self._auto_commit(f'Revert {rel_path} to {commit_sha[:12]}')

    def _safe_path(self, rel_path: str) -> Path:
        """Resolve path and ensure it's within workspace.

        The policy itself lives in ``app/workspace/paths.py``
        (``WorkspacePaths.safe_path``); this keeps the manager's own
        name working for every existing call site.
        """
        return self._paths.safe_path(rel_path)

    async def _auto_commit(self, message: str):
        """Stage all changes and commit.

        When a signed-in caller's request is on the stack the commit is
        authored by that caller and the message says how they
        authenticated (``Via: session`` / ``api_token`` / …) — see
        ``app/workspace/actor.py``. The identity itself is set by
        ``git_env``; the trailer is the part only the commit message
        can carry.
        """
        actor = current_actor()
        if actor is not None:
            message = f'{message}\n\nVia: {actor.via}'
        try:
            await self._run_git('add', '-A')
            # Check if there are changes to commit
            result = await self._run_git(
                'diff', '--cached', '--quiet', check=False
            )
            if result.returncode != 0:  # There are staged changes
                await self._run_git('commit', '-m', message)
        except Exception as e:
            logger.warning(f'Auto-commit failed: {e}')

    async def _run_git(
        self, *args, check: bool = True
    ) -> asyncio.subprocess.Process:
        """Run git in self.root; serialised on ``self._git_lock``."""
        async with self._git_lock:
            return await run_git(self.root, *args, check=check)

    async def prepare_task_workspace(
        self,
        task_id: str,
        *,
        clean: bool = False,
        exclude_skills: Collection[str] = (),
    ) -> Path:
        """Create a per-task working directory linked to shared dirs.

        Returns the absolute path to ``tasks/{task_id}/``. Shared
        resources (knowledge, stores, store-data, CLAUDE.md) are linked
        to the shared root — POSIX symlinks, or Windows directory
        junctions plus a CLAUDE.md copy, since ``os.symlink`` needs a
        privilege stock Windows lacks (see ``app/workspace/task_links``).
        Task-specific files stay isolated.

        The ``browser-use`` skill is copied for every task, including
        no-store (orchestrator) tasks — they now have the store-less
        ``web`` browser for neutral public web work, so they need the
        skill's CLI reference too.

        ``exclude_skills`` names skill directories to leave out of this
        task's copy. It is how a store bound to an ads service gets the
        API skill while an unbound one keeps the browser skill: shipping
        both would leave the choice to the agent. See
        ``app.ads_routing``.

        ``clean=True`` (retry) wipes the run's residue but KEEPS
        ``PRESERVED_ON_CLEAN`` — see the constant.
        """
        await self.ensure_init()
        task_dir = await asyncio.to_thread(
            self._prepare_task_dirs, task_id, clean
        )
        # Only the .claude copy READS the shared skills tree — the lock
        # covers exactly that (see app.workspace.skills_tree).
        async with skills_tree.hold():
            await asyncio.to_thread(
                self._copy_claude_tree, task_dir, exclude_skills
            )
        await asyncio.to_thread(_make_skill_root, task_dir)
        return task_dir

    def _prepare_task_dirs(self, task_id: str, clean: bool) -> Path:
        """Clean + scaffold the task dir and its shared links.

        Touches no shared tree — deliberately outside the tree lock.
        """
        task_dir = self.root / 'tasks' / task_id
        if clean and task_dir.exists():
            task_links.remove_task_workspace(
                task_dir, preserve=PRESERVED_ON_CLEAN
            )
        task_dir.mkdir(parents=True, exist_ok=True)

        links: dict[str, Path] = {
            'knowledge': self.root / 'knowledge',
            'stores': self.root / 'stores',
            'store-data': self.root / 'store-data',
            'CLAUDE.md': self.root / 'CLAUDE.md',
        }
        for name, target in links.items():
            link_path = task_dir / name
            task_links._clear_workspace_link(link_path)
            if target.exists():
                task_links._link_shared_into_task(link_path, target)
        return task_dir

    def _copy_claude_tree(
        self, task_dir: Path, exclude_skills: Collection[str]
    ) -> None:
        """Copy the workspace ``.claude`` into the task dir (the one
        skills-tree read — callers hold ``skills_tree`` for it)."""
        # .claude is copied (not symlinked) because Claude Code's
        # Glob doesn't follow symlinks when traversing ** patterns.
        # Exclude __pycache__ and stale .venv dirs (skills use the
        # shared workspace venv at ~/.vibe-seller/.venv/ instead).
        skills_root = str(self.root / '.claude' / 'skills')
        omit = set(exclude_skills)

        def _ignore(directory: str, contents: list[str]) -> set[str]:
            drop = {
                name
                for name in contents
                # '.sync-staging' is the skills sync's half-built tree
                # (app/workspace/skills_sync.py): it must never travel
                # into a task workspace, where Claude Code would find a
                # second, partial copy of a skill.
                if name in ('__pycache__', '.venv', '.sync-staging')
            }
            if omit and directory == skills_root:
                drop |= {name for name in contents if name in omit}
            return drop

        claude_src = self.root / '.claude'
        claude_dst = task_dir / '.claude'
        task_links._clear_workspace_link(claude_dst)
        if claude_src.is_dir():
            shutil.copytree(
                claude_src,
                claude_dst,
                ignore=_ignore,
            )


def _make_skill_root(task_dir: Path) -> None:
    """Make the task folder the boundary of skill discovery.

    Claude Code finds skills in every ``.claude/skills`` from the working
    directory up to the git root — and a task folder sits inside the
    workspace repo, so an agent also saw the shared copy of every skill,
    including the ads skill its store was routed away from (an unbound
    store's task loaded ``amazon-ads-api`` that way). A repo of its own
    stops the search at the task folder, so the agent sees exactly the
    skills copied in above. ``CLAUDE.md`` is unaffected: it is still read
    from parent folders (and is linked into the task folder anyway).
    ``tasks/`` is ignored by the workspace repo, so nothing is nested in
    its history.
    """
    if (task_dir / '.git').exists():
        return
    try:
        gitlib.Repo.init(str(task_dir))
    except Exception:  # discovery then falls back to the load-time refusal
        logger.warning(
            'Could not make %s its own skill root; shared skills stay '
            'visible to its agent (excluded ones are still refused)',
            task_dir,
            exc_info=True,
        )


# Singleton
workspace_manager = WorkspaceManager()


def reset_task_runtime_state(task_id: str) -> None:
    """Wipe ALL on-disk state for a task so a retry starts truly fresh —
    like a brand-new task. Clearing the DB rows is not enough: two stores
    outlive it and leak prior-run context into the fresh session.

    1. The task workspace ``tasks/{id}/`` (generated_images, the copied
       .claude skills, symlinks) — rebuilt by prepare_task_workspace.
       ``PRESERVED_ON_CLEAN`` survives: prior-run *residue* is what must
       not leak, and the user's own attachments are neither residue nor
       reproducible — the retry keeps their ``task_attachments`` rows,
       and nothing re-uploads the files.
    2. Claude Code's per-task Task/todo store. We pin a STABLE
       ``CLAUDE_CODE_TASK_LIST_ID='vibe-<id8>'`` (claude_backend.py) so a
       task's todos survive its own follow-ups/resumes — but that means a
       retry inherits them too unless we delete the store here. Claude Code
       keeps it at ``$CLAUDE_CONFIG_DIR|~/.claude / tasks/<task-list-id>/``.
    3. Claude Code's project transcripts, keyed by the workspace CWD
       (each ``/`` and ``.`` → ``-``), under ``.../projects/<cwd>/``.
    """
    task_dir = VIBE_SELLER_DIR / 'tasks' / task_id
    try:
        task_links.remove_task_workspace(task_dir, preserve=PRESERVED_ON_CLEAN)
    except OSError:
        logger.exception('Failed to reset workspace for task %s', task_id)

    claude_home = Path(
        os.environ.get('CLAUDE_CONFIG_DIR') or (Path.home() / '.claude')
    )
    shutil.rmtree(
        claude_home / 'tasks' / f'vibe-{task_id[:8]}', ignore_errors=True
    )
    cwd_key = str(task_dir).replace('/', '-').replace('.', '-')
    shutil.rmtree(claude_home / 'projects' / cwd_key, ignore_errors=True)


# A background shell command's launch marker in the transcript (the same
# BashTool/PowerShellTool phrasing tracked live by _track_async_agents).
_BG_START_RE = re.compile(
    r'backgroundTaskId"\s*:\s*"([\w-]+)"'
    r'|(?:moved to the background|running in background'
    r'|backgrounded by user) with ID: ([\w-]+)'
)
# A completed/stopped background task carries its id inside a
# ``<task-notification>`` block; an orphan (killed by teardown) never does.
_TASK_NOTIFY_ID_RE = re.compile(r'<task-id>([\w-]+)</task-id>')


def _session_transcript_path(task_id: str, session_id: str) -> Path:
    """Where Claude Code stores this session's transcript.

    Keyed by the workspace CWD (each ``/`` and ``.`` → ``-``), matching
    ``reset_task_runtime_state``.
    """
    task_dir = VIBE_SELLER_DIR / 'tasks' / task_id
    claude_home = Path(
        os.environ.get('CLAUDE_CONFIG_DIR') or (Path.home() / '.claude')
    )
    cwd_key = str(task_dir).replace('/', '-').replace('.', '-')
    return claude_home / 'projects' / cwd_key / f'{session_id}.jsonl'


def session_has_orphaned_bg_task(task_id: str, session_id: str | None) -> bool:
    """True if the prior session left a background shell command running.

    The RUNAWAY backstop paired with the turn-level wait (a turn now
    holds open for a background shell until its ``<task-notification>``;
    see ``claude_backend_subagents._track_async_agents``). A command that
    never completes still hits the HARD_IDLE force-close — whose "total
    silence = dead" premise is false for a silent background shell — so
    it is killed with no completion record. Resuming that session then
    makes Claude Code inject a reconciliation ``<task-notification>`` that
    collides with the follow-up and aborts the turn's tool calls
    (``CANCEL_MESSAGE``) — e.g. a confirm-gated ``generate_image`` dies
    before its gate. The caller starts a FRESH session (compacted
    history) instead of resuming, so no reconciliation fires.

    An orphan = a background-start id in the transcript with no matching
    ``<task-notification>``. Best-effort: any read/parse failure returns
    False (resume as normal).
    """
    if not session_id:
        return False
    path = _session_transcript_path(task_id, session_id)
    try:
        text = path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return False
    started = {a or b for a, b in _BG_START_RE.findall(text)}
    started.discard('')
    if not started:
        return False
    notified = set(_TASK_NOTIFY_ID_RE.findall(text))
    return bool(started - notified)
