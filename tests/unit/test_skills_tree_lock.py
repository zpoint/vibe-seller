"""The skills tree has ONE mutation lock — writers and the copy both wait.

A task-workspace copy that catches a skill swap mid-flight gets a
partial ``.claude/skills`` dir, and the agent loads it that way. The
contract (``app.workspace.skills_tree``): every mutation of the tree
AND the copy into a task workspace run under the same lock. These
tests pin it — without the lock, the mutation/copy below completes
while the lock is "held" and the assertions fail.

One writer sits OUTSIDE that lock by design: the skills sync records
dep installs into ``.sync_meta.json`` from worker threads
(:func:`app.utils.json_file.update_json_file`, an atomic tmp + rename),
which cannot take the asyncio lock. The copy must therefore tolerate
that writer's transient tmp — pinned here too, after a release e2e's
first task (launched while a fresh boot's dep installs were still
recording) failed its whole launch on the vanished tmp.
"""

import asyncio
import builtins
import os

import pytest

from app.utils.json_file import is_atomic_write_tmp, update_json_file
from app.workspace import skills_tree
from app.workspace.manager import WorkspaceManager

pytestmark = pytest.mark.unit


def _make_skill(root, slug: str) -> None:
    skill_dir = root / '.claude' / 'skills' / slug
    skill_dir.mkdir(parents=True)
    (skill_dir / 'SKILL.md').write_text(f'# {slug}', encoding='utf-8')


async def _skip_init(self):
    return None


def _stall_one_replace(monkeypatch, meta_path) -> None:
    """Leave a genuine atomic-write tmp beside *meta_path*.

    ``os.replace`` is disabled for one ``update_json_file`` call, so its
    tmp stays behind — the same leftover a crash between write and
    replace leaves, named by the one implementation that writes it.
    """
    with monkeypatch.context() as m:
        m.setattr(os, 'replace', lambda src, dst: None)
        update_json_file(meta_path, lambda meta: meta.update({'a': 1}))


def _tmps(directory):
    return [p for p in directory.iterdir() if is_atomic_write_tmp(p.name)]


async def test_skill_delete_waits_for_the_tree_lock(tmp_path):
    manager = WorkspaceManager(root=tmp_path)
    _make_skill(tmp_path, 'demo')

    async with skills_tree.hold():
        task = asyncio.create_task(manager.delete_skill('demo'))
        await asyncio.sleep(0.05)
        assert not task.done(), (
            'delete_skill mutated the skills tree while the tree lock '
            'was held — a task-workspace copy could have caught it '
            'mid-swap'
        )
        assert (tmp_path / '.claude' / 'skills' / 'demo').exists()

    await task
    assert not (tmp_path / '.claude' / 'skills' / 'demo').exists()


async def test_task_workspace_copy_waits_for_the_tree_lock(
    tmp_path, monkeypatch
):
    manager = WorkspaceManager(root=tmp_path)
    _make_skill(tmp_path, 'demo')

    async def _skip_init(self):
        return None

    # The copy is the operation under test; the venv/git init around
    # it is not.
    monkeypatch.setattr(WorkspaceManager, 'ensure_init', _skip_init)

    async with skills_tree.hold():
        task = asyncio.create_task(manager.prepare_task_workspace('t' * 32))
        await asyncio.sleep(0.05)
        assert not task.done(), (
            'prepare_task_workspace copied the skills tree while the '
            'tree lock was held — it could have caught a writer '
            'mid-swap'
        )

    task_dir = await task
    assert (task_dir / '.claude' / 'skills' / 'demo' / 'SKILL.md').exists()


async def test_an_atomic_write_tmp_never_travels_into_a_task_workspace(
    tmp_path, monkeypatch
):
    manager = WorkspaceManager(root=tmp_path)
    _make_skill(tmp_path, 'demo')
    skills_dir = tmp_path / '.claude' / 'skills'

    _stall_one_replace(monkeypatch, skills_dir / '.sync_meta.json')
    assert _tmps(skills_dir), 'the stalled write left no tmp to pin'

    monkeypatch.setattr(WorkspaceManager, 'ensure_init', _skip_init)
    task_dir = await manager.prepare_task_workspace('t' * 32)
    assert (task_dir / '.claude' / 'skills' / 'demo' / 'SKILL.md').exists()
    assert not _tmps(task_dir / '.claude' / 'skills')


async def test_a_tmp_vanishing_mid_copy_does_not_fail_the_launch(
    tmp_path, monkeypatch
):
    """The race the release e2e hit, made deterministic.

    copytree lists the skills dir, then opens each entry; the atomic
    writer renames its tmp away in between. The open of THAT path
    fails — unless the copy never tries it. The hook below removes the
    tmp at the exact moment copytree would open it: with the ignore,
    that moment never comes and the launch copy succeeds.
    """
    manager = WorkspaceManager(root=tmp_path)
    _make_skill(tmp_path, 'demo')
    skills_dir = tmp_path / '.claude' / 'skills'

    _stall_one_replace(monkeypatch, skills_dir / '.sync_meta.json')
    (tmp,) = _tmps(skills_dir)

    monkeypatch.setattr(WorkspaceManager, 'ensure_init', _skip_init)

    real_open = builtins.open

    def _open_that_vanishes(file, *args, **kwargs):
        if isinstance(file, str | os.PathLike) and os.fspath(file) == str(tmp):
            tmp.unlink()
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, 'open', _open_that_vanishes)
    task_dir = await manager.prepare_task_workspace('t' * 32)
    assert (task_dir / '.claude' / 'skills' / 'demo' / 'SKILL.md').exists()
    # Never attempted, so never vanished: it is still in the source.
    assert tmp.exists()
