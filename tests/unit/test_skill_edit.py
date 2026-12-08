"""``edit_skill_file_blocking``: the agent fixes a skill that is not
built-in, one exact passage at a time; built-in skills stay read-only.
"""

from pathlib import Path

import pytest

from app.workspace.skill_edit import edit_skill_file_blocking

pytestmark = pytest.mark.unit

TASK = '0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b'


def _root(tmp_path: Path) -> Path:
    skill = tmp_path / '.claude' / 'skills' / 'my-export'
    (skill / 'scripts').mkdir(parents=True)
    (skill / 'SKILL.md').write_text(
        '# Export\n\nWait 5 s for the file.\n', encoding='utf-8'
    )
    script = skill / 'scripts' / 'export.py'
    script.write_text('TIMEOUT = 5\n', encoding='utf-8')
    script.chmod(0o755)
    (tmp_path / '.claude' / 'skills' / 'review-collect').mkdir()
    copy = tmp_path / 'tasks' / TASK / '.claude' / 'skills' / 'my-export'
    (copy / 'scripts').mkdir(parents=True)
    (copy / 'scripts' / 'export.py').write_text(
        'TIMEOUT = 5\n', encoding='utf-8'
    )
    return tmp_path


def _nested_root(tmp_path: Path) -> Path:
    """A skill that ships SKILL.md files of its own in subdirectories —
    the shape every workplace-CLI umbrella skill has."""
    skill = tmp_path / '.claude' / 'skills' / 'wecom'
    sub = skill / 'message'
    sub.mkdir(parents=True)
    (skill / 'SKILL.md').write_text(
        '# WeCom\n\nUmbrella skill.\n', encoding='utf-8'
    )
    (sub / 'SKILL.md').write_text(
        '# Messages\n\nWait 5 s before a send.\n', encoding='utf-8'
    )
    return tmp_path


def _edit(root, slug, path, old, new, task_id=None):
    return edit_skill_file_blocking(
        root, {'review-collect'}, slug, path, old, new, task_id
    )


def test_a_nested_skill_md_is_an_ordinary_file(tmp_path):
    """Only the skill ROOT SKILL.md is special (the save path takes it
    as its own argument); a nested one — wecom/message/SKILL.md, the
    shape every workplace-CLI umbrella skill has — is a file the agent
    must be able to fix."""
    root = _nested_root(tmp_path)
    assert (
        _edit(root, 'wecom', 'message/SKILL.md', '5 s', '30 s')
        == 'message/SKILL.md'
    )
    assert (root / '.claude/skills/wecom/message/SKILL.md').read_text(
        encoding='utf-8'
    ) == '# Messages\n\nWait 30 s before a send.\n'
    # The root SKILL.md keeps its special spelling.
    assert _edit(root, 'wecom', 'skill.md', 'Umbrella', 'WeCom umbrella') == (
        'SKILL.md'
    )


def test_a_passage_in_skill_md_is_replaced(tmp_path):
    root = _root(tmp_path)
    assert _edit(root, 'my-export', 'SKILL.md', '5 s', '20 s') == 'SKILL.md'
    md = root / '.claude/skills/my-export/SKILL.md'
    assert (
        md.read_text(encoding='utf-8')
        == '# Export\n\nWait 20 s for the file.\n'
    )


def test_a_script_changes_here_and_in_the_tasks_copy(tmp_path):
    """The agent runs the fix at once from its own copy of the skill."""
    root = _root(tmp_path)
    _edit(root, 'my-export', 'scripts/export.py', '= 5', '= 20', TASK)
    shared = root / '.claude/skills/my-export/scripts/export.py'
    copy = root / 'tasks' / TASK / '.claude/skills/my-export/scripts/export.py'
    assert shared.read_text(encoding='utf-8') == 'TIMEOUT = 20\n'
    assert copy.read_text(encoding='utf-8') == 'TIMEOUT = 20\n'
    assert shared.stat().st_mode & 0o111  # still executable
    assert copy.stat().st_mode & 0o111


def test_a_built_in_skill_is_refused_naming_the_correction_file(tmp_path):
    root = _root(tmp_path)
    with pytest.raises(ValueError, match='knowledge/skills/review-collect.md'):
        _edit(root, 'review-collect', 'SKILL.md', 'a', 'b')


def test_text_not_found_or_ambiguous_says_which(tmp_path):
    root = _root(tmp_path)
    with pytest.raises(ValueError, match='not in'):
        _edit(root, 'my-export', 'SKILL.md', 'Wait 9 s', 'x')
    with pytest.raises(ValueError, match='appears 2 times'):
        _edit(root, 'my-export', 'SKILL.md', 'e', 'E')


def test_paths_stay_inside_the_skill(tmp_path):
    root = _root(tmp_path)
    for bad in ('../review-collect/SKILL.md', '/etc/hosts', 'a\\b'):
        with pytest.raises(ValueError):
            _edit(root, 'my-export', bad, 'x', 'y')
    with pytest.raises(FileNotFoundError):
        _edit(root, 'my-export', 'scripts/missing.py', 'x', 'y')
    with pytest.raises(FileNotFoundError):
        _edit(root, 'no-such-skill', 'SKILL.md', 'x', 'y')
