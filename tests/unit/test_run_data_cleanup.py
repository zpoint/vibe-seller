"""Run data is deleted by its own modification time, file by file."""

import os
from pathlib import Path
import time

import pytest

from app.scheduler import run_data_cleanup as rdc
from app.scheduler.run_data_cleanup import (
    RUN_DATA_MAX_DAYS,
    run_data_retention_days,
    sweep_run_data,
    sweep_stale,
)

pytestmark = pytest.mark.unit

DAY = 86400


def _file(path: Path, age_days: float, text: str = 'x') -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    _age(path, age_days)
    return path


def _age(path: Path, age_days: float) -> None:
    t = time.time() - age_days * DAY
    os.utime(path, (t, t), follow_symlinks=False)


@pytest.mark.parametrize(
    ('task_days', 'expected'),
    [(1, 1), (30, 30), (180, 180), (181, 180), (3650, 180), (0, 180)],
)
def test_the_window_is_the_task_setting_capped_at_180(task_days, expected):
    assert RUN_DATA_MAX_DAYS == 180
    assert run_data_retention_days(task_days) == expected


def test_each_file_is_judged_on_its_own_time_at_any_depth(tmp_path):
    root = tmp_path / 'acme'
    stale_top = _file(root / 'old.csv', 40)
    fresh_top = _file(root / 'cursor.json', 2)
    stale_deep = _file(root / 'reports' / '2026-10' / 'a' / 'b.csv', 40)
    fresh_deep = _file(root / 'reports' / '2026-11' / 'a' / 'c.csv', 1)
    # A file a task relied on: old content, touched this run.
    reused = _file(root / 'reports' / '2026-10' / 'kept.csv', 90)
    reused.touch()

    removed = sweep_stale(root, time.time() - 30 * DAY)

    assert removed == 2
    assert not stale_top.exists() and not stale_deep.exists()
    assert fresh_top.exists() and fresh_deep.exists() and reused.exists()
    # The emptied branch is gone up to the folder still holding a file.
    assert not (root / 'reports' / '2026-10' / 'a').exists()
    assert (root / 'reports' / '2026-10').is_dir()
    assert root.is_dir()


def test_emptied_folders_go_and_the_store_folder_stays(tmp_path):
    root = tmp_path / 'acme'
    _file(root / 'reviews.prev' / 'amazon' / 'us' / 'B0EXAMPLE1.json', 60)
    _file(root / 'only' / 'one.md', 60)

    sweep_stale(root, time.time() - 30 * DAY)

    assert root.is_dir()
    assert list(root.iterdir()) == []


def test_a_new_empty_folder_is_kept(tmp_path):
    """A task may have just made it and be about to write into it."""
    root = tmp_path / 'acme'
    (root / 'just-made').mkdir(parents=True)

    sweep_stale(root, time.time() - 30 * DAY)

    assert (root / 'just-made').is_dir()


def test_an_old_empty_folder_is_removed(tmp_path):
    root = tmp_path / 'acme'
    (root / 'abandoned').mkdir(parents=True)
    _age(root / 'abandoned', 60)

    sweep_stale(root, time.time() - 30 * DAY)

    assert not (root / 'abandoned').exists()


def test_many_files_in_one_folder(tmp_path):
    root = tmp_path / 'acme'
    folder = root / 'email-alerts'
    for i in range(300):
        _file(folder / f'ALERT_{i:03}.md', 60 if i % 3 else 5)

    removed = sweep_stale(root, time.time() - 30 * DAY)

    assert removed == 200
    left = sorted(p.name for p in folder.iterdir())
    assert left == [f'ALERT_{i:03}.md' for i in range(0, 300, 3)]


@pytest.mark.skipif(os.name != 'posix', reason='symlinks')
def test_links_are_judged_as_links_and_never_followed(tmp_path):
    outside = tmp_path / 'outside'
    target_file = _file(outside / 'precious.csv', 400)
    root = tmp_path / 'acme'
    root.mkdir()
    old_link = root / 'old-link'
    old_link.symlink_to(outside)
    _age(old_link, 60)
    fresh_link = root / 'fresh-link'
    fresh_link.symlink_to(outside)

    sweep_stale(root, time.time() - 30 * DAY)

    assert not old_link.is_symlink()
    assert fresh_link.is_symlink()
    # Neither link led the sweep into the folder it points at.
    assert target_file.exists()


def test_a_missing_root_is_nothing_to_do(tmp_path):
    assert sweep_stale(tmp_path / 'nope', time.time()) == 0


def test_the_sweep_covers_store_data_and_archived_downloads_only(
    tmp_path, monkeypatch
):
    home = tmp_path / 'home'
    downloads = home / 'downloads'
    monkeypatch.setattr(rdc, 'VIBE_SELLER_DIR', home)
    monkeypatch.setattr(rdc, 'DOWNLOADS_DIR', downloads)
    run_old = _file(home / 'store-data' / 'acme' / 'sales' / 'x.csv', 60)
    run_new = _file(home / 'store-data' / 'acme' / 'sales' / 'y.csv', 1)
    archived = _file(downloads / 'acme' / '_prev' / '20261001' / 'r.csv', 60)
    # The live download dir belongs to the running browser session.
    live = _file(downloads / 'acme' / 'in-progress.csv', 60)
    knowledge = _file(home / 'stores' / 'acme' / 'notes.md', 400)
    task_file = _file(home / 'tasks' / 'some-task' / 'out.csv', 400)

    assert sweep_run_data(30) == 2

    assert not run_old.exists() and not archived.exists()
    assert run_new.exists() and live.exists()
    assert knowledge.exists() and task_file.exists()
