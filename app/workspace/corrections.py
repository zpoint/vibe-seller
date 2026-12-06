"""Where this install's corrections to shipped content live.

Built-in skills and ``knowledge/project/`` are read-only: an upgrade
replaces them. When a task finds one describing a marketplace, site or
tool wrongly, the correction lives beside it, in ONE file per shipped
target, at a path only this module computes:

- skill ``noon-booking`` → ``knowledge/skills/noon-booking.md``
- ``knowledge/project/common/ziniao-browser.md`` →
  ``knowledge/skills/project-common-ziniao-browser.md``

Everything that needs the mapping goes through here: the store context
that names a task's correction files, the catalog staleness probe that
re-checks a correction after its skill changed, and the write rule that
refuses a correction file naming no shipped target. One function, so a
correction can always be found from its target and back.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import posixpath

CORRECTIONS_DIR = 'knowledge/skills'
PROJECT_DIR = 'knowledge/project'
_PROJECT_PREFIX = 'project-'


def for_skill(slug: str) -> str:
    """The correction file for built-in skill *slug*."""
    return f'{CORRECTIONS_DIR}/{slug}.md'


def for_project_file(rel: str) -> str:
    """The correction file for ``knowledge/project/<rel>``."""
    stem = rel[: -len('.md')] if rel.endswith('.md') else rel
    return f'{CORRECTIONS_DIR}/{_PROJECT_PREFIX}{stem.replace("/", "-")}.md'


def builtin_skills(root: Path) -> set[str]:
    """Slugs the skill sync shipped (``.sync_meta.json``)."""
    meta = root / '.claude' / 'skills' / '.sync_meta.json'
    try:
        data = json.loads(meta.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set()
    return {s for s in data.get('synced_skills', []) if isinstance(s, str)}


def project_files(root: Path) -> list[str]:
    """``knowledge/project/`` files, relative to it (no catalog)."""
    base = root / PROJECT_DIR
    if not base.is_dir():
        return []
    return sorted(
        f.relative_to(base).as_posix()
        for f in base.rglob('*.md')
        if f.is_file() and f.name != 'CATALOG.md'
    )


def targets(root: Path) -> dict[str, Path]:
    """Every correction path this install allows → the shipped target.

    The target is the skill directory or the project file a correction
    corrects. Filesystem walk: call off the event loop.
    """
    out: dict[str, Path] = {}
    skills = root / '.claude' / 'skills'
    for slug in builtin_skills(root):
        out[for_skill(slug)] = skills / slug
    for rel in project_files(root):
        out[for_project_file(rel)] = root / PROJECT_DIR / rel
    return out


def existing(root: Path) -> dict[str, Path]:
    """Correction files present on disk → their target."""
    return {
        path: target
        for path, target in targets(root).items()
        if (root / path).is_file()
    }


def is_correction_path(rel: str) -> bool:
    rel = posixpath.normpath(rel).lower()
    return rel.startswith(CORRECTIONS_DIR + '/')


def name_error(root: Path, rel: str) -> str | None:
    """Refuse a correction file that names no shipped skill or file.

    *rel* is workspace-relative and normalised. Filesystem access: call
    off the event loop.
    """
    if not is_correction_path(rel):
        return None
    allowed = targets(root)
    if rel in allowed:
        return None
    skills = ', '.join(sorted(builtin_skills(root))) or '(none installed)'
    return (
        f'`{rel}` names no built-in skill or knowledge/project/ file. A '
        'correction lives at knowledge/skills/<skill>.md for a built-in '
        'skill, or knowledge/skills/project-<path with / as ->.md for '
        f'knowledge/project/<path>.md. Built-in skills: {skills}.'
    )


SEEN_FILE = 'data/correction-targets.json'
_SKIP = {'__pycache__', '.venv', 'node_modules'}


def fingerprint(target: Path) -> str:
    """A content hash of a shipped skill directory or project file.

    Content, not modification time: a sync or a package upgrade can
    carry the source's old mtimes, and a changed skill must still be
    noticed."""
    h = hashlib.sha256()
    files = (
        [target]
        if target.is_file()
        else sorted(
            f
            for f in target.rglob('*')
            if f.is_file()
            and not _SKIP.intersection(f.relative_to(target).parts)
        )
        if target.is_dir()
        else []
    )
    for f in files:
        rel = f.name if f == target else f.relative_to(target).as_posix()
        try:
            h.update(rel.encode() + b'\0' + f.read_bytes() + b'\0')
        except OSError:
            continue
    return h.hexdigest()


def _seen(root: Path) -> dict[str, str]:
    try:
        data = json.loads((root / SEEN_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def changed_targets(root: Path) -> list[str]:
    """Correction files whose shipped target changed since the global
    tidy last checked them: an upgrade that changed a skill on the point
    a correction covers makes it obsolete, so the global tidy re-reads
    these. A correction never checked before is not listed — it is new,
    and the tidy that sees it records where its target stands."""
    seen = _seen(root)
    return sorted(
        path
        for path, target in existing(root).items()
        if path in seen and seen[path] != fingerprint(target)
    )


def record_checked(root: Path) -> None:
    """After a completed global tidy: where every correction's target
    stands now. Filesystem work: call off the event loop."""
    out = {path: fingerprint(t) for path, t in existing(root).items()}
    dest = root / SEEN_FILE
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=1, sort_keys=True), encoding='utf-8')
