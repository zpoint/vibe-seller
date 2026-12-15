"""The playbook tree the ``guide`` tool serves, mirrored for the wheel.

The single source a human edits is ``agent/skills/vibe-seller/`` —
the tree the Claude Code plugin ships. The wheel only packages
``app*`` (see ``pyproject.toml``), so an installed server cannot read
``agent/`` at runtime; this package carries a byte-identical copy
under ``app/agent_mcp/playbooks/`` and the ``guide`` tool reads THAT,
in every deployment — repo checkout and install alike, so the served
text is the same everywhere.

The two trees are pinned byte-equal by
``tests/unit/test_agent_mcp_guide.py``; a copy that drifts fails CI.
After editing the canonical tree, run
``python -m app.agent_mcp.playbooks`` to re-mirror it.
"""

from pathlib import Path
import shutil

#: The canonical tree (repo only; the plugin reads it in place).
SOURCE_TREE = Path('agent/skills/vibe-seller')

#: The mirrored tree this package ships (the ``guide`` tool's source):
#: the ``.md`` files sitting beside this ``__init__.py``.
MIRROR_DIR = Path(__file__).resolve().parent


def source_root(repo_root: Path | None = None) -> Path:
    """The repo root holding :data:`SOURCE_TREE`."""
    return repo_root or Path(__file__).resolve().parents[3]


def mirror(repo_root: Path | None = None) -> list[Path]:
    """Re-mirror the canonical skill tree into this package.

    Returns the files written (relative paths). The mirror is EXACTLY
    the source: files the source no longer carries are removed from
    the mirror, so a renamed playbook is never still served under its
    old name.

    Two guards make this safe to run anywhere:

    * a missing or empty SOURCE TREE is refused — an empty copy would
      silently serve nothing (and the stale-file sweep below must
      never run against a source that cannot vouch for anything);
    * the sweep only removes ``.md`` files — the package's own
      ``__init__.py`` / ``__main__.py`` are not mirror content and are
      never touched.
    """
    root = source_root(repo_root)
    source = root / SOURCE_TREE
    markdown = sorted(p for p in source.rglob('*.md') if p.is_file())
    if not markdown:
        raise RuntimeError(
            f'no playbook files under {source} — refusing to mirror '
            'an empty or missing tree'
        )
    for path in markdown:
        destination = MIRROR_DIR / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    # Drop mirrored .md files with no source counterpart. Only .md:
    # everything else in this directory is the package itself.
    for path in sorted(MIRROR_DIR.rglob('*.md')):
        if not (source / path.relative_to(MIRROR_DIR)).exists():
            path.unlink()
    return [p.relative_to(source) for p in markdown]
