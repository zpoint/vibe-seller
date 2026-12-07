"""Path rules for writing a file into a skill directory."""

from __future__ import annotations

from pathlib import Path


def _check_skill_file_path(rel: str) -> Path:
    """Validate one relative skill-file path; return its ``Path``.

    Safe-relative only: no absolute paths, no ``..``, no backslashes,
    nothing empty, and never the skill ROOT ``SKILL.md``
    (case-insensitively — the save path takes that file as its own
    ``skill_md`` argument). A NESTED ``SKILL.md`` (e.g.
    ``wecom/message/SKILL.md``) is an ordinary file: integration
    skills ship one per sub-tool, and ``vibe_seller_edit_skill`` must
    be able to fix it.
    """
    if not isinstance(rel, str) or not rel.strip():
        raise ValueError(f'Invalid skill file path: {rel!r}')
    p = Path(rel)
    if (
        p.is_absolute()
        or not p.parts
        or rel.startswith('/')
        or '\\' in rel
        or any(part == '..' for part in p.parts)
        or (len(p.parts) == 1 and p.name.lower() == 'skill.md')
    ):
        raise ValueError(f'Invalid skill file path: {rel!r}')
    return p


def _refuse_symlink_escape(skill_dir: Path, dest: Path, rel: str) -> Path:
    """Refuse a write that would follow a symlink out of the skill.

    Custom skill directories may themselves be symlinks (a skill kept
    in its own repo) — that is fine: ``skill_dir`` is resolved as the
    base. What must NOT happen is a write through a symlinked
    COMPONENT (a subdir link) or onto a symlinked FILE that points
    outside the skill — ``write_bytes`` would follow it and clobber
    an unrelated file. So: no existing symlink between the skill dir
    and the destination, and the resolved destination must stay
    inside the resolved skill dir.
    """
    base = skill_dir.resolve()
    current = skill_dir
    for part in dest.relative_to(skill_dir).parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError(f'Skill file path crosses a symlink: {rel!r}')
    if not dest.resolve().is_relative_to(base):
        raise ValueError(f'Skill file path escapes the skill: {rel!r}')
    return dest
