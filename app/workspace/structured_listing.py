"""The knowledge page's listings — split out of ``manager.py``.

``StructuredListingMixin`` is mixed into ``WorkspaceManager``, so
``self`` is the full manager: these methods rely on ``self.root``,
``self._paths`` (containment) and the SkillsMixin lockfile helpers
(``_read_lockfile`` / ``_parse_yaml_frontmatter``) and the ONE
managed-skills definition (``app.workspace.managed_skills``).

One design rule over everything here (the field failures this module
exists for were ``http_5xx`` and 30 s timeouts on the knowledge page):
**a listing is a static read.** No ``ensure_init`` (the venv build and
git hygiene behind it can block for minutes or raise), no git, no
locks, no writes — and one unreadable directory is NAMED, never fatal
and never silently dropped the way ``Path.rglob`` drops it.
"""

import asyncio
import logging
from pathlib import Path, PurePosixPath

from app.workspace import managed_skills
from app.workspace.fs_walk import safe_stat, walk_files
from app.workspace.structured_stores import collect_store_entries

logger = logging.getLogger(__name__)


class StructuredListingMixin:
    """``get_structured`` / ``get_structured_lazy`` and their sections."""

    async def get_structured(self) -> dict:
        """Return workspace organized by section — the FULL shape.

        The in-task MCP ``workspace_file action=structured`` contract:
        every run-data file listed. A pure read, on purpose: no
        ``ensure_init()``. That call runs the agent-venv build, the git
        hygiene (both serialized on locks the boot background work
        holds for minutes) and several scaffolding writes — behind a
        page load it meant timeouts and 500s, none of which a listing
        needs. The boot lifespan's ``ensure_init(create_venv=False)``
        guarantees the layout before the server serves; a tree that is
        missing reads as an empty section, and one that cannot be read
        is named in ``errors`` instead of failing the whole page.
        """
        return await asyncio.to_thread(self._structured_snapshot)

    async def get_structured_lazy(self) -> dict:
        """The knowledge page's listing: run data as FOLDERS, not files.

        Same sections and fault isolation as :meth:`get_structured`;
        only ``store-data/<slug>/`` differs — a directories-only walk
        (``data_folders`` with per-folder counts) whose cost grows with
        the folder count, not the run-data volume. The files of one
        folder are fetched on expand (:meth:`list_run_data_folder`).
        """
        return await asyncio.to_thread(
            self._structured_snapshot, lazy_run_data=True
        )

    def list_run_data_folder(self, rel_path: str) -> dict:
        """The DIRECT file children of one store-data folder (blocking).

        The lazy listing's expand call. A pure read like every
        knowledge-page path: no git, no venv, no locks, no writes. The
        path must name a directory under ``store-data/`` — validated by
        the containment policy, so an expand can never reach any other
        tree. Files sort newest-first (the run-data order the page has
        always used).

        Raises ``ValueError`` for a path that is not a store-data
        folder and ``FileNotFoundError`` when it no longer exists
        (the client refreshes the top list — a folder vanishing
        between list and expand is normal, not an error). A folder
        that exists but cannot be listed returns
        ``{'error': 'unreadable'}`` — the page shows that one row's
        message, not a failed request.
        """
        folder = self._resolve_run_data_dir(rel_path)
        # Paths are spelled from the request, not from the resolved
        # folder: with a symlinked or relative workspace root the two
        # no longer share a prefix with ``self.root``.
        base = PurePosixPath(rel_path).as_posix()
        files: list[dict] = []
        try:
            for entry in sorted(folder.iterdir()):
                if not entry.is_file():
                    continue
                stat = safe_stat(entry)
                if stat is None:
                    continue
                files.append({
                    'path': f'{base}/{entry.name}',
                    'name': entry.name,
                    'size': stat.st_size,
                    'mtime': stat.st_mtime,
                })
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                raise FileNotFoundError(
                    f'Folder not found: {rel_path}'
                ) from exc
            # Listed but its entries cannot be probed (no execute bit):
            # the same unreadable folder as one that cannot be listed.
            return {'path': rel_path, 'files': [], 'error': 'unreadable'}
        files.sort(key=lambda f: -f['mtime'])
        return {'path': rel_path, 'files': files}

    def _resolve_run_data_dir(self, rel_path: str) -> Path:
        """Validated absolute path for a store-data FOLDER.

        Containment plus scope: the resolved path must sit under the
        workspace root (the :meth:`safe_path` policy — symlink-planted
        escapes included) AND under ``store-data/``, spelled as a
        relative POSIX path (``store-data/<slug>/…``) with no ``..``
        and no backslashes. Must be an existing directory.
        """
        p = Path(rel_path)
        if (
            p.is_absolute()
            or '\\' in rel_path
            or any(part == '..' for part in p.parts)
            or p.parts[:1] != ('store-data',)
            or len(p.parts) < 2
        ):
            raise ValueError(f'Not a store-data folder: {rel_path}')
        folder = self._paths.safe_path(rel_path)
        store_data_root = (self.root / 'store-data').resolve()
        if not folder.is_relative_to(store_data_root):
            raise ValueError(f'Not a store-data folder: {rel_path}')
        if not folder.is_dir():
            raise FileNotFoundError(f'Folder not found: {rel_path}')
        return folder

    def _unreadable_recorder(
        self, errors: list[dict], section: str, fallback: Path
    ):
        """``on_unreadable`` callback for one section's walk."""

        def _record(exc: OSError) -> None:
            target = Path(exc.filename or str(fallback))
            try:
                rel = target.relative_to(self.root).as_posix()
            except ValueError:
                rel = fallback.relative_to(self.root).as_posix()
            errors.append({'section': section, 'path': rel})
            logger.warning(
                'workspace %s: cannot read %s: %s', section, rel, exc
            )

        return _record

    def _structured_skills(self, errors: list[dict]) -> list[dict]:
        """Skill entries; one unreadable skill dir is named, not fatal."""
        skills = []
        skills_dir = self.root / '.claude' / 'skills'
        if not skills_dir.is_dir():
            return skills
        try:
            skill_dirs = sorted(skills_dir.iterdir())
        except OSError as exc:
            if not isinstance(exc, FileNotFoundError):
                self._unreadable_recorder(errors, 'skills', skills_dir)(exc)
            return skills
        lockfile = self._read_lockfile()
        managed = managed_skills.managed_skills(self.root)

        def _collect_skill(skill_path, source, origin_url=''):
            files = []
            description = ''
            record = self._unreadable_recorder(errors, 'skills', skill_path)
            for f in walk_files(skill_path, on_unreadable=record):
                if '.git' in f.parts:
                    continue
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
                    'path': rel.as_posix(),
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
                'path': skill_path.relative_to(self.root).as_posix(),
                'files': files,
                'file_count': len(files),
                'description': description,
                'source': source,
                'origin_url': origin_url,
            }

        for skill_path in skill_dirs:
            if not skill_path.is_dir():
                continue
            if skill_path.name.startswith('.'):
                continue
            lock_entry = lockfile['skills'].get(skill_path.name, {})
            if skill_path.name in managed:
                source = 'builtin'
                origin_url = ''
            elif lock_entry.get('source') == 'url':
                source = 'imported'
                origin_url = lock_entry.get('origin_url', '')
            else:
                source = 'custom'
                origin_url = ''
            skills.append(_collect_skill(skill_path, source, origin_url))
        return skills

    def _structured_knowledge(
        self, errors: list[dict]
    ) -> tuple[list[dict], list[dict]]:
        """Knowledge files split into project (synced) and local."""
        knowledge_dir = self.root / 'knowledge'
        project_knowledge_dir = knowledge_dir / 'project'
        project_knowledge = []
        local_knowledge = []
        if not knowledge_dir.is_dir():
            return project_knowledge, local_knowledge
        record = self._unreadable_recorder(errors, 'knowledge', knowledge_dir)
        for f in walk_files(knowledge_dir, on_unreadable=record):
            if '.git' in f.parts or '__pycache__' in f.parts:
                continue
            stat = safe_stat(f)
            if stat is None:
                continue
            rel = f.relative_to(self.root)
            entry = {
                'path': rel.as_posix(),
                'name': f.name,
                'size': stat.st_size,
            }
            if project_knowledge_dir.is_dir() and f.is_relative_to(
                project_knowledge_dir
            ):
                project_knowledge.append(entry)
            else:
                local_knowledge.append(entry)
        return project_knowledge, local_knowledge

    def _structured_root_files(self, errors: list[dict]) -> list[dict]:
        """Files at the workspace root (gitignore, etc.)."""
        root_files = []
        try:
            root_entries = sorted(self.root.iterdir())
        except OSError as exc:
            if not isinstance(exc, FileNotFoundError):
                self._unreadable_recorder(errors, 'root_files', self.root)(exc)
            return root_files
        for f in root_entries:
            if f.is_file() and f.name != '.DS_Store':
                stat = safe_stat(f)
                if stat is None:
                    continue
                root_files.append({
                    'path': f.name,
                    'name': f.name,
                    'size': stat.st_size,
                })
        return root_files

    def _guarded(self, errors, section, base, collect, empty):
        """Run one section's collector behind its own boundary.

        The collectors handle the failures they expect, but a probe
        can still raise: pathlib re-raises EACCES from ``is_dir`` /
        ``is_file`` when a parent cannot be traversed. Whatever escapes
        empties THIS section and is named in ``errors``; the other
        sections still list.
        """
        try:
            return collect(errors)
        except OSError as exc:
            if not isinstance(exc, FileNotFoundError):
                self._unreadable_recorder(errors, section, self.root / base)(
                    exc
                )
            return empty

    def _structured_snapshot(self, lazy_run_data: bool = False) -> dict:
        """Build the tree snapshot (blocking — runs in a thread).

        Every section collects behind its own error boundary: one
        unreadable directory empties that section's entry and is named
        in ``errors``, never failing the page (and never silently
        dropping the subtree the way ``Path.rglob`` does).
        ``lazy_run_data`` switches the store-data section to the
        folders-only walk (see :meth:`get_structured_lazy`).
        """
        errors: list[dict] = []
        skills = self._guarded(
            errors, 'skills', '.claude/skills', self._structured_skills, []
        )
        # One entry per store: stores/ (knowledge) + store-data/ (run
        # data) joined by slug in the backend — see structured_stores.
        store_profiles = self._guarded(
            errors,
            'stores',
            'stores',
            lambda e: collect_store_entries(
                self.root, e, lazy_run_data=lazy_run_data
            ),
            [],
        )
        project_knowledge, local_knowledge = self._guarded(
            errors,
            'knowledge',
            'knowledge',
            self._structured_knowledge,
            ([], []),
        )
        root_files = self._guarded(
            errors, 'root_files', '.', self._structured_root_files, []
        )
        return {
            'skills': skills,
            'store_profiles': store_profiles,
            'project_knowledge': project_knowledge,
            'local_knowledge': local_knowledge,
            'root_files': root_files,
            'errors': errors,
        }
