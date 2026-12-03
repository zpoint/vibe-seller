"""Fault isolation and read-path independence for get_structured().

The workspace listing feeds the 知识库 page (and the app-wide SSE
refetch). The contract pinned here, in reaction to field failures
(``http_5xx`` / ``timeout`` on ``GET /api/workspace/structured``):

* a directory that cannot be LISTED (locked, permissions) empties its
  own section and is named in ``errors`` — it never raises, so one bad
  folder never blanks the whole page, and it is never silently
  dropped the way ``Path.rglob`` drops it;
* a path that simply does not exist reads as an empty section without
  an error entry (nothing is wrong);
* the listing is a pure read: it neither bootstraps the workspace
  (venv build, git hygiene, scaffolding writes — the boot lifespan
  owns those) nor waits on the locks that work holds.
"""

import asyncio
import os
from pathlib import Path

import pytest

from app.workspace.manager import WorkspaceManager

pytestmark = pytest.mark.unit


def _make_run_data(root: Path) -> None:
    """Two stores with month-bucketed run data + one loose root file."""
    for slug in ('alpha', 'beta'):
        month = root / 'store-data' / slug / 'ads' / '2026-06'
        month.mkdir(parents=True)
        for i in range(3):
            f = month / f'r{i}.csv'
            f.write_text('a,b\n1,2\n', encoding='utf-8')
            # Distinct mtimes: the listing reads newest-first.
            os.utime(f, (1000 + i, 1000 + i))
        older = root / 'store-data' / slug / 'ads' / '2026-05'
        older.mkdir(parents=True)
        (older / 'old.csv').write_text('a\n', encoding='utf-8')
    (root / 'store-data' / 'alpha' / 'loose.txt').write_text(
        'x' * 60, encoding='utf-8'
    )


def _deny_iterdir(monkeypatch, target: Path):
    """``Path.iterdir`` raises ``PermissionError`` for ``target`` only.

    Fault injection instead of chmod: a permissions bit proves nothing
    under root (CI containers, docker), and this runs on every OS.
    """
    real_iterdir = Path.iterdir

    def _fake(self):
        if self == target:
            raise PermissionError(13, 'Permission denied', str(self))
        return real_iterdir(self)

    monkeypatch.setattr(Path, 'iterdir', _fake)


def _deny_scandir(monkeypatch, target: Path):
    """``os.scandir`` raises ``PermissionError`` for ``target`` only.

    ``os.walk`` (and pathlib, which shares the entry point) reports
    the failure through its ``onerror`` — this is the "a directory
    exists but cannot be listed" fault.
    """
    real_scandir = os.scandir

    def _fake(path, *args, **kwargs):
        if Path(path) == target:
            raise PermissionError(13, 'Permission denied', str(path))
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, 'scandir', _fake)


def _make_workspace(root: Path) -> None:
    """A minimal but real layout: one skill, knowledge, two stores."""
    skills = root / '.claude' / 'skills' / 'demo-skill'
    skills.mkdir(parents=True)
    (skills / 'SKILL.md').write_text(
        '---\nname: demo\n---\n# demo\n', encoding='utf-8'
    )
    (root / 'knowledge').mkdir(parents=True)
    (root / 'knowledge' / 'note.md').write_text('n', encoding='utf-8')
    for slug in ('alpha', 'beta'):
        store = root / 'stores' / slug
        store.mkdir(parents=True)
        (store / f'{slug}.md').write_text('s', encoding='utf-8')


class TestSectionIsolation:
    """One unreadable directory never breaks the whole listing."""

    async def test_unreadable_stores_root_is_named_not_fatal(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _deny_iterdir(monkeypatch, root / 'stores')

        result = await WorkspaceManager(root).get_structured()

        # The page still answers with everything else readable...
        assert len(result['skills']) == 1
        assert len(result['local_knowledge']) == 1
        # ...names the unreadable section instead of raising...
        assert {'section': 'stores', 'path': 'stores'} in result['errors']

    async def test_unreadable_store_dir_siblings_intact(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _deny_scandir(monkeypatch, root / 'stores' / 'alpha')

        result = await WorkspaceManager(root).get_structured()

        by_slug = {s['slug']: s for s in result['store_profiles']}
        assert by_slug['alpha']['file_count'] == 0
        assert by_slug['beta']['file_count'] == 1
        assert {'section': 'stores', 'path': 'stores/alpha'} in (
            result['errors']
        )

    async def test_unreadable_skills_dir_is_named_not_fatal(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _deny_iterdir(monkeypatch, root / '.claude' / 'skills')

        result = await WorkspaceManager(root).get_structured()

        assert result['skills'] == []
        assert {'section': 'skills', 'path': '.claude/skills'} in (
            result['errors']
        )
        assert len(result['store_profiles']) == 2

    async def test_unreadable_knowledge_subdir_named_siblings_listed(
        self, tmp_path, monkeypatch
    ):
        """The pre-fix walk DROPPED an unreadable subtree silently."""
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        locked = root / 'knowledge' / 'locked'
        locked.mkdir()
        (locked / 'hidden.md').write_text('h', encoding='utf-8')
        _deny_scandir(monkeypatch, locked)

        result = await WorkspaceManager(root).get_structured()

        paths = [f['path'] for f in result['local_knowledge']]
        assert 'knowledge/note.md' in paths
        assert {'section': 'knowledge', 'path': 'knowledge/locked'} in (
            result['errors']
        )

    async def test_missing_layout_reads_empty_and_creates_nothing(
        self, tmp_path
    ):
        """A workspace root with no layout yet: empty sections, no
        errors — and the read must not bootstrap it into existence."""
        root = tmp_path / 'never-made'

        result = await WorkspaceManager(root).get_structured()

        assert result == {
            'skills': [],
            'store_profiles': [],
            'project_knowledge': [],
            'local_knowledge': [],
            'root_files': [],
            'errors': [],
        }
        assert not root.exists()

    async def test_healthy_workspace_has_no_errors(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)

        result = await WorkspaceManager(root).get_structured()

        assert result['errors'] == []
        assert len(result['store_profiles']) == 2
        assert result['store_profiles'][0]['files'][0]['path'] == (
            'stores/alpha/alpha.md'
        )


class TestPureRead:
    """The listing neither bootstraps nor waits on maintenance work."""

    async def test_venv_build_failure_does_not_break_listing(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)

        async def _boom():
            raise RuntimeError('uv venv failed (injected)')

        monkeypatch.setattr(WorkspaceManager, '_ensure_venv', _boom)

        result = await WorkspaceManager(root).get_structured()

        assert len(result['skills']) == 1

    async def test_read_does_not_wait_for_venv_lock(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        mgr = WorkspaceManager(root)

        async def _hold():
            async with mgr._venv_lock:
                await asyncio.sleep(3)

        holder = asyncio.create_task(_hold())
        await asyncio.sleep(0.2)  # let the holder acquire
        try:
            result = await asyncio.wait_for(mgr.get_structured(), 1.5)
            assert len(result['skills']) == 1
        finally:
            await holder

    async def test_read_does_not_wait_for_git_lock(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        mgr = WorkspaceManager(root)

        async def _hold():
            async with mgr._git_lock:
                await asyncio.sleep(3)

        holder = asyncio.create_task(_hold())
        await asyncio.sleep(0.2)
        try:
            result = await asyncio.wait_for(mgr.get_structured(), 1.5)
            assert len(result['skills']) == 1
        finally:
            await holder


class TestLazyRunData:
    """The knowledge page's lazy listing: folders, not files."""

    def _lazy(self, root: Path) -> dict:
        return asyncio.run(WorkspaceManager(root).get_structured_lazy())

    def test_folders_with_counts_no_files(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)

        result = self._lazy(root)

        by_slug = {s['slug']: s for s in result['store_profiles']}
        alpha = by_slug['alpha']
        # Folders with their direct file counts; no file entries, and
        # a folder shows iff it has files (ads/ itself has none).
        assert alpha['data_folders'] == [
            {'folder': 'ads/2026-05', 'file_count': 1},
            {'folder': 'ads/2026-06', 'file_count': 3},
        ]
        assert 'data_files' not in alpha
        # The loose file at the store's data root counts separately.
        assert alpha['data_root_file_count'] == 1
        assert alpha['data_file_count'] == 5
        assert result['errors'] == []

    def test_full_shape_unchanged_for_mcp(self, tmp_path):
        """get_structured() (the in-task MCP contract) keeps data_files."""
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)

        result = asyncio.run(WorkspaceManager(root).get_structured())

        alpha = {s['slug']: s for s in result['store_profiles']}['alpha']
        assert len(alpha['data_files']) == 5
        assert 'data_folders' not in alpha
        # Run data still reads newest-first in the full shape.
        assert alpha['data_files'] == sorted(
            alpha['data_files'], key=lambda f: -f['mtime']
        )

    def test_folder_files_newest_first(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_run_data(root)

        result = WorkspaceManager(root).list_run_data_folder(
            'store-data/alpha/ads/2026-06'
        )

        assert result['path'] == 'store-data/alpha/ads/2026-06'
        assert [f['name'] for f in result['files']] == [
            'r2.csv',
            'r1.csv',
            'r0.csv',
        ]

    def test_folder_refuses_paths_outside_store_data(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_run_data(root)
        mgr = WorkspaceManager(root)

        for bad in (
            'stores/alpha',
            'knowledge',
            'store-data',
            'store-data/../data',
            '/etc',
            '../outside',
            'store-data\\alpha',
        ):
            with pytest.raises(ValueError):
                mgr.list_run_data_folder(bad)

    def test_missing_folder_raises_file_not_found(self, tmp_path):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_run_data(root)

        with pytest.raises(FileNotFoundError):
            WorkspaceManager(root).list_run_data_folder(
                'store-data/alpha/ads/2026-01'
            )

    def test_unreadable_folder_is_named_not_raised(self, tmp_path, monkeypatch):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)
        month = root / 'store-data' / 'alpha' / 'ads' / '2026-06'
        _deny_iterdir(monkeypatch, month)

        result = WorkspaceManager(root).list_run_data_folder(
            'store-data/alpha/ads/2026-06'
        )

        assert result == {
            'path': 'store-data/alpha/ads/2026-06',
            'files': [],
            'error': 'unreadable',
        }

    def test_folder_read_writes_nothing(self, tmp_path, monkeypatch):
        """The knowledge page is static: an expand may not bootstrap,
        commit, or otherwise write — only read."""
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)

        async def _forbidden(*args, **kwargs):
            raise AssertionError('read path ran a write/bootstrap step')

        monkeypatch.setattr(WorkspaceManager, 'ensure_init', _forbidden)
        monkeypatch.setattr(WorkspaceManager, '_auto_commit', _forbidden)

        before = sorted(str(p.relative_to(root)) for p in root.rglob('*'))
        result = WorkspaceManager(root).list_run_data_folder(
            'store-data/alpha/ads/2026-06'
        )
        lazy = self._lazy(root)
        after = sorted(str(p.relative_to(root)) for p in root.rglob('*'))

        assert len(result['files']) == 3
        assert lazy['errors'] == []
        assert before == after  # nothing created, nothing removed


def _deny_is_dir(monkeypatch, target: Path):
    """``Path.is_dir`` raises ``PermissionError`` for ``target`` only.

    What a probe does when the PARENT cannot be traversed (no execute
    bit, an ACL or an antivirus lock): ``stat`` fails with EACCES, and
    pathlib re-raises it instead of answering False.
    """
    real_is_dir = Path.is_dir

    def _fake(self):
        if self == target:
            raise PermissionError(13, 'Permission denied', str(self))
        return real_is_dir(self)

    monkeypatch.setattr(Path, 'is_dir', _fake)


class TestProbeFailuresStayLocal:
    """A probe that raises is one section's error, never the page's."""

    @pytest.mark.parametrize('lazy', [True, False])
    async def test_untraversable_skills_dir(self, tmp_path, monkeypatch, lazy):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)
        _deny_is_dir(monkeypatch, root / '.claude' / 'skills')
        mgr = WorkspaceManager(root)

        result = await (
            mgr.get_structured_lazy() if lazy else mgr.get_structured()
        )

        assert result['skills'] == []
        assert {'section': 'skills', 'path': '.claude/skills'} in (
            result['errors']
        )
        # Everything else still lists.
        assert len(result['local_knowledge']) == 1
        assert {s['slug'] for s in result['store_profiles']} == {
            'alpha',
            'beta',
        }

    async def test_one_untraversable_store(self, tmp_path, monkeypatch):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)
        _deny_is_dir(monkeypatch, root / 'store-data' / 'alpha')

        result = await WorkspaceManager(root).get_structured_lazy()

        by_slug = {s['slug']: s for s in result['store_profiles']}
        assert by_slug['beta']['data_file_count'] == 4
        assert by_slug['alpha']['data_folders'] == []
        assert {'section': 'store-data', 'path': 'store-data/alpha'} in (
            result['errors']
        )

    async def test_untraversable_store_data_root(self, tmp_path, monkeypatch):
        root = tmp_path / 'ws'
        root.mkdir()
        _make_workspace(root)
        _make_run_data(root)
        _deny_is_dir(monkeypatch, root / 'store-data')

        result = await WorkspaceManager(root).get_structured_lazy()

        # The store profiles still list; their run data is the error.
        by_slug = {s['slug']: s for s in result['store_profiles']}
        assert by_slug['alpha']['files']
        assert {'section': 'store-data', 'path': 'store-data'} in (
            result['errors']
        )


class TestFolderPathsWithAnAliasedRoot:
    """The workspace root may be a symlink or a relative path."""

    def test_symlinked_root(self, tmp_path):
        real = tmp_path / 'real-home'
        real.mkdir()
        _make_run_data(real)
        link = tmp_path / 'home-link'
        link.symlink_to(real, target_is_directory=True)

        result = WorkspaceManager(link).list_run_data_folder(
            'store-data/alpha/ads/2026-06'
        )

        assert [f['path'] for f in result['files']] == [
            'store-data/alpha/ads/2026-06/r2.csv',
            'store-data/alpha/ads/2026-06/r1.csv',
            'store-data/alpha/ads/2026-06/r0.csv',
        ]

    def test_relative_root(self, tmp_path, monkeypatch):
        (tmp_path / 'ws').mkdir()
        _make_run_data(tmp_path / 'ws')
        monkeypatch.chdir(tmp_path)

        result = WorkspaceManager(Path('ws')).list_run_data_folder(
            'store-data/alpha/ads/2026-05'
        )

        assert [f['path'] for f in result['files']] == [
            'store-data/alpha/ads/2026-05/old.csv'
        ]
