"""The knowledge page's HTTP reads are static file reads.

The user's rule for the 知识库 page: it only loads files. No route it
calls may bootstrap the workspace (``ensure_init``: the agent-venv
build, git hygiene, scaffolding writes), commit, wait on the locks that
maintenance work holds, or write anything. Field failures came from
exactly that (``http_5xx`` and 30 s timeouts on
``GET /api/workspace/structured``).

Pinned here, through the route functions themselves:

* every read route works with ``ensure_init`` / ``_auto_commit`` /
  ``_ensure_venv`` forbidden, and leaves the tree byte-for-byte as it
  found it (a missing layout included);
* every read route answers while ``_venv_lock`` or ``_git_lock`` is
  held;
* the first screen does not grow with run-data volume: thousands of
  run-data files (one folder of 5,000 among them) add no per-file
  entries, only folder rows;
* one huge file is listed with its size and never read by a listing;
  opening it reads in a thread, so the server keeps answering.
"""

import asyncio
import builtins
import json
import os
from pathlib import Path
import time

from fastapi import HTTPException
import pytest

from app.routers import workspace as ws_route
from app.workspace.manager import WorkspaceManager

pytestmark = pytest.mark.unit

FOLDER = 'store-data/alpha/ads/2026-06'
HUGE = 2 * 1024**3  # 2 GiB, sparse: no disk is used


def _layout(root: Path) -> None:
    """One skill, knowledge, a store with notes and run data."""
    skill = root / '.claude' / 'skills' / 'demo-skill'
    skill.mkdir(parents=True)
    (skill / 'SKILL.md').write_text(
        '---\nname: demo\ndescription: d\n---\n# demo\n', encoding='utf-8'
    )
    (root / 'knowledge').mkdir()
    (root / 'knowledge' / 'note.md').write_text('n', encoding='utf-8')
    (root / 'stores' / 'alpha').mkdir(parents=True)
    (root / 'stores' / 'alpha' / 'notes.md').write_text('s', encoding='utf-8')
    month = root / FOLDER
    month.mkdir(parents=True)
    for i in range(3):
        (month / f'r{i}.csv').write_text('a,b\n', encoding='utf-8')


def _sparse(path: Path, size: int) -> None:
    """A file of ``size`` bytes that uses no disk."""
    with open(path, 'wb') as f:
        f.truncate(size)


def _tree(root: Path) -> list[tuple[str, int, int]]:
    """Every path under root with its size and mtime (ns)."""
    if not root.exists():
        return []
    out = []
    for p in sorted(root.rglob('*')):
        st = p.lstat()
        out.append((p.relative_to(root).as_posix(), st.st_size, st.st_mtime_ns))
    return out


@pytest.fixture
def manager(tmp_path, monkeypatch):
    """A real manager on a temp workspace, wired into the routes."""
    root = tmp_path / 'ws'
    root.mkdir()
    _layout(root)
    mgr = WorkspaceManager(root)
    monkeypatch.setattr(ws_route, 'workspace_manager', mgr)
    return mgr


def _reads():
    """Every route the knowledge page reads through, as callables."""
    return {
        'structured': lambda: ws_route.get_structured(user=None),
        'tree': lambda: ws_route.list_tree(_user=None),
        'skills': lambda: ws_route.list_skills(task_id=None, _user=None),
        'folder': lambda: ws_route.store_data_files(path=FOLDER, _user=None),
        'file': lambda: ws_route.read_file(
            path='knowledge/note.md', _user=None
        ),
    }


def _forbid_maintenance(monkeypatch):
    async def _forbidden(*args, **kwargs):
        raise AssertionError('a knowledge-page read ran maintenance work')

    monkeypatch.setattr(WorkspaceManager, 'ensure_init', _forbidden)
    monkeypatch.setattr(WorkspaceManager, '_auto_commit', _forbidden)
    monkeypatch.setattr(WorkspaceManager, '_ensure_venv', _forbidden)


class TestStaticReads:
    @pytest.mark.parametrize('name', list(_reads()))
    async def test_read_runs_no_maintenance_and_writes_nothing(
        self, name, manager, monkeypatch
    ):
        _forbid_maintenance(monkeypatch)
        before = _tree(manager.root)

        result = await _reads()[name]()

        assert result  # answered with data
        assert _tree(manager.root) == before

    async def test_missing_layout_lists_empty_and_creates_nothing(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / 'never-created'
        monkeypatch.setattr(
            ws_route, 'workspace_manager', WorkspaceManager(root)
        )
        _forbid_maintenance(monkeypatch)

        result = await ws_route.get_structured(user=None)

        assert result['store_profiles'] == []
        assert result['errors'] == []
        assert not root.exists()


class TestNoLockWaits:
    @pytest.mark.parametrize('lock', ['_venv_lock', '_git_lock'])
    @pytest.mark.parametrize('name', ['structured', 'tree', 'skills', 'folder'])
    async def test_read_answers_while_lock_is_held(self, name, lock, manager):
        held, release = asyncio.Event(), asyncio.Event()

        async def _hold():
            async with getattr(manager, lock):
                held.set()
                await release.wait()

        holder = asyncio.create_task(_hold())
        await held.wait()
        try:
            result = await asyncio.wait_for(_reads()[name](), 1.5)
            assert result
        finally:
            release.set()
            await holder


class TestFirstScreenIsBounded:
    async def test_run_data_volume_adds_folders_not_files(self, manager):
        big = manager.root / 'store-data' / 'alpha' / 'exports' / 'big-folder'
        big.mkdir(parents=True)
        for i in range(5000):
            (big / f'f{i}.csv').touch()
        for m in range(20):
            month = manager.root / 'store-data' / 'alpha' / 'ads' / f'm{m:02d}'
            month.mkdir()
            for i in range(50):
                (month / f'r{i}.csv').touch()

        result = await ws_route.get_structured(user=None)

        alpha = {s['slug']: s for s in result['store_profiles']}['alpha']
        assert alpha['data_file_count'] == 3 + 5000 + 20 * 50
        assert {'folder': 'exports/big-folder', 'file_count': 5000} in (
            alpha['data_folders']
        )
        body = json.dumps(result)
        # No run-data file is named on the first screen…
        assert 'f4999.csv' not in body and 'r49.csv' not in body
        # …so it stays small however much run data there is.
        assert len(body) < 20_000


class TestOneHugeFile:
    @pytest.fixture
    def huge(self, manager):
        paths = [
            manager.root / 'knowledge' / 'huge-export.csv',
            manager.root / FOLDER / 'huge-export.csv',
        ]
        for p in paths:
            _sparse(p, HUGE)
        return paths

    def _forbid_reading(self, monkeypatch, paths):
        """Opening or reading a huge file is an assertion failure."""
        targets = {str(p) for p in paths}
        real_open = builtins.open

        def _open(file, *args, **kwargs):
            if str(file) in targets:
                raise AssertionError(f'listing read {file}')
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, 'open', _open)

    async def test_listings_show_its_size_and_never_read_it(
        self, manager, huge, monkeypatch
    ):
        self._forbid_reading(monkeypatch, huge)

        listing = await ws_route.get_structured(user=None)
        folder = await ws_route.store_data_files(path=FOLDER, _user=None)

        sizes = {f['name']: f['size'] for f in listing['local_knowledge']}
        assert sizes['huge-export.csv'] == HUGE
        sizes = {f['name']: f['size'] for f in folder['files']}
        assert sizes['huge-export.csv'] == HUGE

    async def test_opening_it_does_not_stall_other_requests(
        self, manager, monkeypatch
    ):
        """A slow read (a big file on a slow disk) runs off the loop."""
        slow = manager.root / 'knowledge' / 'slow.md'
        slow.write_text('x', encoding='utf-8')
        real_read_text = Path.read_text

        def _read_text(self, *args, **kwargs):
            if self == slow:
                time.sleep(1.0)
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'read_text', _read_text)

        gaps = []

        async def _ticker():
            last = time.monotonic()
            for _ in range(15):
                await asyncio.sleep(0.05)
                now = time.monotonic()
                gaps.append(now - last)
                last = now

        ticker = asyncio.create_task(_ticker())
        await asyncio.sleep(0.06)
        result = await ws_route.read_file(path='knowledge/slow.md', _user=None)
        await ticker

        assert result['content'] == 'x'
        # The loop kept ticking while the file was read.
        assert max(gaps) < 0.5


def test_store_data_files_route_confines_paths(manager):
    """400 outside store-data, 404 for a vanished folder."""
    for bad, code in (
        ('knowledge', 400),
        ('../outside', 400),
        ('store-data/alpha/ads/2025-01', 404),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(ws_route.store_data_files(path=bad, _user=None))
        assert exc.value.status_code == code
    assert os.path.isdir(manager.root / FOLDER)


class TestPreviewLimit:
    """Over 50 MB the page offers a download, never a preview."""

    async def test_meta_says_whether_a_file_may_be_previewed(
        self, manager, monkeypatch
    ):
        monkeypatch.setattr(ws_route, 'PREVIEW_LIMIT_BYTES', 10)
        (manager.root / 'knowledge' / 'at-limit.md').write_bytes(b'x' * 10)
        (manager.root / 'knowledge' / 'over.md').write_bytes(b'x' * 11)

        at = await ws_route.file_meta(path='knowledge/at-limit.md', _user=None)
        over = await ws_route.file_meta(path='knowledge/over.md', _user=None)

        assert (at['size'], at['previewable']) == (10, True)
        assert (over['size'], over['previewable']) == (11, False)

    async def test_the_real_limit_is_50_mb(self, manager):
        big = manager.root / 'knowledge' / 'export.csv'
        _sparse(big, 50 * 1024**2 + 1)

        meta = await ws_route.file_meta(path='knowledge/export.csv', _user=None)

        assert ws_route.PREVIEW_LIMIT_BYTES == 50 * 1024**2
        assert meta['previewable'] is False

    async def test_reading_a_file_over_the_limit_is_refused_unread(
        self, manager, monkeypatch
    ):
        big = manager.root / FOLDER / 'export.csv'
        _sparse(big, HUGE)
        real_open = builtins.open

        def _open(file, *args, **kwargs):
            if str(file) == str(big):
                raise AssertionError('a file over the limit was read')
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, 'open', _open)

        with pytest.raises(HTTPException) as exc:
            await ws_route.read_file(path=f'{FOLDER}/export.csv', _user=None)

        assert exc.value.status_code == 413
        assert exc.value.detail['code'] == 'file_too_large'
        assert exc.value.detail['size'] == HUGE

    async def test_a_file_under_the_limit_still_opens(self, manager):
        result = await ws_route.read_file(path='knowledge/note.md', _user=None)

        assert result['content'] == 'n'
