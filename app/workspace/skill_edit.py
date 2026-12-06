"""Replace one passage in a file of a non-built-in skill.

The core of ``SkillsMixin.edit_skill_file``: hosted in a thread inside
the skills-tree lock. Built-in skills are refused — their corrections
live in ``knowledge/skills/`` (app/workspace/corrections.py).
"""

from __future__ import annotations

from pathlib import Path
import re

from app.text_utils import sanitize_text
from app.workspace.skill_paths import (
    _check_skill_file_path,
    _refuse_symlink_escape,
)


def edit_skill_file_blocking(
    root: Path,
    synced: set[str],
    slug: str,
    path: str,
    old_text: str,
    new_text: str,
    task_id: str | None,
) -> str:
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', slug or ''):
        raise ValueError(f'Invalid skill slug: {slug!r}')
    skills_dir = root / '.claude' / 'skills'
    if slug in synced:
        raise ValueError(
            f'{slug!r} is a built-in skill: it is read-only and '
            'replaced on upgrade. Record what is wrong in '
            f'knowledge/skills/{slug}.md instead.'
        )
    skill_dir = skills_dir / slug
    if not skill_dir.is_dir():
        raise FileNotFoundError(f'No skill named {slug!r}.')
    # SKILL.md is the file most often fixed; the save path keeps it
    # out of ``files`` only because it has its own argument there.
    if (path or '').strip().lower() == 'skill.md':
        rel = 'SKILL.md'
    else:
        rel = _check_skill_file_path(path).as_posix()
    dest = _refuse_symlink_escape(skill_dir, skill_dir / rel, rel)
    if not dest.is_file():
        raise FileNotFoundError(f'{slug}/{rel} does not exist.')
    old = dest.read_text(encoding='utf-8')
    if not old_text:
        raise ValueError('old_text is required.')
    if old_text == new_text:
        raise ValueError('old_text and new_text are the same.')
    found = old.count(old_text)
    if found == 0:
        raise ValueError(
            f'The text to replace is not in {slug}/{rel}. Read the '
            'file again: old_text must match it exactly, spaces and '
            'line breaks included.'
        )
    if found > 1:
        raise ValueError(
            f'The text to replace appears {found} times in {slug}/'
            f'{rel}. Include more of the surrounding lines so it '
            'matches once.'
        )
    new = sanitize_text(old.replace(old_text, new_text))
    mode = dest.stat().st_mode
    dest.write_text(new, encoding='utf-8')
    if task_id and re.fullmatch(r'[0-9a-fA-F-]{8,64}', task_id):
        copy = root / 'tasks' / task_id / '.claude' / 'skills' / slug
        if copy.is_dir() and not copy.is_symlink():
            target = _refuse_symlink_escape(copy, copy / rel, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new, encoding='utf-8')
            target.chmod(mode & 0o777)
    return rel
