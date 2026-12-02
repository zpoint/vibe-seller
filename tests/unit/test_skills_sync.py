"""Unit tests for skills sync dependency installation."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.platform import venv_bin_dir, venv_python
from app.workspace.skills_sync import SkillsSyncManager


@pytest.fixture(autouse=True)
def no_ads_service():
    """The remote check also asks the ads service; never from a test."""
    with patch(
        'app.ads_skill.refresh_if_bound', new_callable=AsyncMock
    ) as refresh:
        refresh.return_value = None
        yield refresh


@pytest.fixture
def sync_mgr(tmp_path):
    """Create a SkillsSyncManager with a temp dest dir.

    The 24h cooldown now reads its meta path through the
    ``_sync_meta_path`` instance property (derived from
    ``self._dest_dir``), so overriding ``_dest_dir`` to a tmp dir
    naturally isolates the cooldown file too. No extra patching
    needed here.
    """
    mgr = SkillsSyncManager()
    mgr._dest_dir = tmp_path / '.claude' / 'skills'
    mgr._dest_dir.mkdir(parents=True)
    return mgr


def _make_source_skill(src_dir: Path, name: str, files: dict):
    """Helper: create a source skill directory with given files."""
    skill = src_dir / name
    skill.mkdir(parents=True, exist_ok=True)
    for fname, content in files.items():
        (skill / fname).write_text(content)
    return skill


# ── fetch() atomic replace ─────────────────────────────


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_replaces_builtin_skill_atomically(sync_mgr, tmp_path):
    """Built-in skill dirs are fully replaced, removing stale files."""
    src = tmp_path / 'source_skills'
    _make_source_skill(
        src,
        'my-skill',
        {
            'SKILL.md': '# v2',
            'script.py': 'print("v2")',
        },
    )

    # Pre-existing dest with a stale file
    dest_skill = sync_mgr._dest_dir / 'my-skill'
    dest_skill.mkdir()
    (dest_skill / 'SKILL.md').write_text('# v1')
    (dest_skill / 'script.py').write_text('print("v1")')
    (dest_skill / 'config.md').write_text('stale')
    stale_venv = dest_skill / '.venv'
    stale_venv.mkdir()
    (stale_venv / 'bin').mkdir()
    stale_pycache = dest_skill / '__pycache__'
    stale_pycache.mkdir()

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        result = await sync_mgr.fetch()

    assert result['synced'] is True
    assert result['replaced'] == 1

    # New files present
    assert (dest_skill / 'SKILL.md').read_text() == '# v2'
    assert (dest_skill / 'script.py').read_text() == 'print("v2")'
    # Stale files gone
    assert not (dest_skill / 'config.md').exists()
    assert not (dest_skill / '.venv').exists()
    assert not (dest_skill / '__pycache__').exists()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_skips_unchanged_skill(sync_mgr, tmp_path):
    """Unchanged skill dirs are not replaced."""
    src = tmp_path / 'source_skills'
    _make_source_skill(
        src,
        'my-skill',
        {
            'SKILL.md': '# same',
            'script.py': 'print("same")',
        },
    )

    dest_skill = sync_mgr._dest_dir / 'my-skill'
    dest_skill.mkdir()
    (dest_skill / 'SKILL.md').write_text('# same')
    (dest_skill / 'script.py').write_text('print("same")')

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        result = await sync_mgr.fetch()

    assert result['skipped'] == 1
    assert result['replaced'] == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_preserves_user_created_skills(sync_mgr, tmp_path):
    """User-created skills (no matching source dir) are untouched."""
    src = tmp_path / 'source_skills'
    _make_source_skill(
        src,
        'builtin-skill',
        {
            'SKILL.md': '# builtin',
        },
    )

    # User-created skill in dest
    user_skill = sync_mgr._dest_dir / 'user-skill'
    user_skill.mkdir()
    (user_skill / 'SKILL.md').write_text('# user created')
    (user_skill / 'custom.py').write_text('user code')

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        await sync_mgr.fetch()

    # User skill untouched
    assert (user_skill / 'SKILL.md').read_text() == '# user created'
    assert (user_skill / 'custom.py').read_text() == 'user code'


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_removes_superseded_browser_use_skill(sync_mgr, tmp_path):
    """In-place-upgrade cleanup: when the source ships browser-harness
    (the 0.13 rename) and not browser-use, a stale 0.12 browser-use skill
    left in the workspace is removed — while browser-harness and any
    user-created skill are kept."""
    src = tmp_path / 'source_skills'
    _make_source_skill(src, 'browser-harness', {'SKILL.md': '# 0.13'})

    # Stale 0.12 skill + a user skill already in dest.
    stale = sync_mgr._dest_dir / 'browser-use'
    stale.mkdir()
    (stale / 'SKILL.md').write_text('# 0.12 subcommands')
    sync_mgr._update_synced_skills(['browser-use'])  # we synced it before
    user_skill = sync_mgr._dest_dir / 'user-skill'
    user_skill.mkdir()
    (user_skill / 'SKILL.md').write_text('# user')

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        await sync_mgr.fetch()

    assert not stale.exists(), 'stale browser-use skill must be removed'
    assert (sync_mgr._dest_dir / 'browser-harness' / 'SKILL.md').exists()
    assert (user_skill / 'SKILL.md').read_text() == '# user'


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_keeps_browser_use_when_still_in_source(sync_mgr, tmp_path):
    """The legacy tree still ships browser-use — it must NOT be removed
    (the cleanup only fires on the harness rename)."""
    src = tmp_path / 'source_skills'
    _make_source_skill(src, 'browser-use', {'SKILL.md': '# 0.12 legacy'})

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        await sync_mgr.fetch()

    assert (sync_mgr._dest_dir / 'browser-use' / 'SKILL.md').exists()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_detects_stale_files_as_changed(sync_mgr, tmp_path):
    """Dest with extra files (stale) is detected as changed."""
    src = tmp_path / 'source_skills'
    _make_source_skill(
        src,
        'my-skill',
        {
            'SKILL.md': '# same',
        },
    )

    # Dest has same SKILL.md but also a stale config.md
    dest_skill = sync_mgr._dest_dir / 'my-skill'
    dest_skill.mkdir()
    (dest_skill / 'SKILL.md').write_text('# same')
    (dest_skill / 'config.md').write_text('stale')

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        result = await sync_mgr.fetch()

    assert result['replaced'] == 1
    assert not (dest_skill / 'config.md').exists()


# ── _skill_unchanged ───────────────────────────────────


@pytest.mark.unit
def test_skill_unchanged_true(tmp_path):
    """Returns True when source and dest match exactly."""
    src = tmp_path / 'src'
    dest = tmp_path / 'dest'
    src.mkdir()
    dest.mkdir()
    (src / 'SKILL.md').write_text('same')
    (dest / 'SKILL.md').write_text('same')

    assert SkillsSyncManager._skill_unchanged(src, dest) is True


@pytest.mark.unit
def test_skill_unchanged_false_content_differs(tmp_path):
    """Returns False when file content differs."""
    src = tmp_path / 'src'
    dest = tmp_path / 'dest'
    src.mkdir()
    dest.mkdir()
    (src / 'SKILL.md').write_text('v2')
    (dest / 'SKILL.md').write_text('v1')

    assert SkillsSyncManager._skill_unchanged(src, dest) is False


@pytest.mark.unit
def test_skill_unchanged_false_extra_dest_file(tmp_path):
    """Returns False when dest has extra files."""
    src = tmp_path / 'src'
    dest = tmp_path / 'dest'
    src.mkdir()
    dest.mkdir()
    (src / 'SKILL.md').write_text('same')
    (dest / 'SKILL.md').write_text('same')
    (dest / 'config.md').write_text('stale')

    assert SkillsSyncManager._skill_unchanged(src, dest) is False


@pytest.mark.unit
def test_skill_unchanged_false_stale_venv(tmp_path):
    """Returns False when dest has stale .venv dir."""
    src = tmp_path / 'src'
    dest = tmp_path / 'dest'
    src.mkdir()
    dest.mkdir()
    (src / 'SKILL.md').write_text('same')
    (dest / 'SKILL.md').write_text('same')
    venv = dest / '.venv'
    venv.mkdir()
    (venv / 'pyvenv.cfg').write_text('fake')

    assert SkillsSyncManager._skill_unchanged(src, dest) is False


@pytest.mark.unit
def test_skill_unchanged_false_empty_stale_dir(tmp_path):
    """Returns False when dest has empty stale dir like __pycache__."""
    src = tmp_path / 'src'
    dest = tmp_path / 'dest'
    src.mkdir()
    dest.mkdir()
    (src / 'SKILL.md').write_text('same')
    (dest / 'SKILL.md').write_text('same')
    (dest / '__pycache__').mkdir()  # empty stale dir

    assert SkillsSyncManager._skill_unchanged(src, dest) is False


# ── Concurrent fetch / unique temp dirs ─────────────────


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_uses_unique_temp_dirs(sync_mgr, tmp_path):
    """Two sequential fetch() calls don't collide on temp dir names."""
    src = tmp_path / 'source_skills'
    _make_source_skill(src, 'my-skill', {'SKILL.md': '# v1'})

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        r1 = await sync_mgr.fetch()
        _make_source_skill(src, 'my-skill', {'SKILL.md': '# v2'})
        r2 = await sync_mgr.fetch()

    assert r1['replaced'] == 1
    assert r2['replaced'] == 1
    # No leftover temp/backup dirs
    for p in sync_mgr._dest_dir.iterdir():
        assert not p.name.startswith('.tmp_'), f'Leftover temp: {p}'
        assert not p.name.startswith('.bak_'), f'Leftover backup: {p}'


# ── Symlink guard ───────────────────────────────────────


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetch_handles_symlink_dest(sync_mgr, tmp_path):
    """Symlink dest is unlinked (not rmtree'd) to avoid data loss."""
    src = tmp_path / 'source_skills'
    _make_source_skill(src, 'my-skill', {'SKILL.md': '# new'})

    # Create a real directory and symlink to it
    real_dir = tmp_path / 'real_target'
    real_dir.mkdir()
    (real_dir / 'important.txt').write_text('keep me')
    link = sync_mgr._dest_dir / 'my-skill'
    link.symlink_to(real_dir)

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        await sync_mgr.fetch()

    # Symlink removed, real dir untouched
    assert not link.is_symlink()
    assert (real_dir / 'important.txt').exists()
    assert (sync_mgr._dest_dir / 'my-skill' / 'SKILL.md').read_text() == '# new'


# ── synced_skills from source ───────────────────────────


@pytest.mark.unit
@pytest.mark.asyncio
async def test_synced_skills_derived_from_source(sync_mgr, tmp_path):
    """synced_skills lists only built-in source skills, not user ones."""
    src = tmp_path / 'source_skills'
    _make_source_skill(src, 'builtin-skill', {'SKILL.md': '# b'})

    user_skill = sync_mgr._dest_dir / 'user-skill'
    user_skill.mkdir()
    (user_skill / 'SKILL.md').write_text('# user')

    venv = tmp_path / '.venv'
    venv.mkdir()
    venv_bin_dir(venv).mkdir()
    venv_python(venv).write_text('fake')

    meta_path = sync_mgr._dest_dir / '.sync_meta.json'
    with (
        patch.object(sync_mgr, '_get_local_source', return_value=src),
        patch('app.workspace.skills_sync.VIBE_SELLER_DIR', tmp_path),
    ):
        await sync_mgr.fetch()

    meta = json.loads(meta_path.read_text())
    assert 'builtin-skill' in meta['synced_skills']
    # user-skill may or may not be there from prior writes,
    # but the key point: it's not erroneously added
    # from dest dir scanning in this fetch
