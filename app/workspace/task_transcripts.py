"""Claude Code's per-task state outside the task dir.

Claude Code keeps two things per task under its config dir
(``$CLAUDE_CONFIG_DIR``, else ``~/.claude``; a profile may set its own):

* ``projects/<sanitized task cwd>/`` — the session transcripts, keyed by
  the task's cwd ``<home>/tasks/<id>``;
* ``tasks/vibe-<id8>/`` — the task/todo list, pinned per task by
  ``CLAUDE_CODE_TASK_LIST_ID`` (``claude_backend.py``).

Both outlive the task dir, so whatever removes a task's workspace (delete,
the retention cleanup, a retry's reset) removes them too, and the nightly
cleanup sweeps the ones whose task row is already gone.
"""

from __future__ import annotations

import logging
from pathlib import Path
import re
import shutil
import time

from app.ai.profiles import ProfileManager
from app.config import VIBE_SELLER_DIR
from app.workspace.claude_memory_cleanup import config_dirs, sanitize_path

logger = logging.getLogger(__name__)

_TASK_ID_RE = re.compile(r'[0-9a-fA-F-]{36}')
_TASK_LIST_RE = re.compile(r'vibe-([0-9a-fA-F]{8})')


def claude_config_dirs() -> set[Path]:
    """Every Claude config dir an agent may have run under; never raises."""
    try:
        profiles = ProfileManager.load().get('profiles', {})
        envs = [p.get('env', {}) or {} for p in profiles.values()]
    except Exception:  # noqa: BLE001 -- a broken profiles file
        logger.warning('Could not read profiles for config dirs', exc_info=True)
        envs = []
    return config_dirs(envs)


def _task_prefixes(home: Path) -> set[str]:
    """``<sanitized home>-tasks-`` for the home as given and resolved."""
    paths = {str(home / 'tasks')}
    try:
        paths.add(str((home / 'tasks').resolve()))
    except OSError:
        pass
    return {sanitize_path(p) + '-' for p in paths}


def remove_task_transcripts(
    task_id: str,
    dirs: set[Path] | None = None,
    home: Path | None = None,
) -> None:
    """Delete one task's transcripts and task list. Blocking; best-effort."""
    home = home or VIBE_SELLER_DIR
    for config in dirs if dirs is not None else claude_config_dirs():
        for prefix in _task_prefixes(home):
            shutil.rmtree(
                config / 'projects' / f'{prefix}{task_id}', ignore_errors=True
            )
        shutil.rmtree(
            config / 'tasks' / f'vibe-{task_id[:8]}', ignore_errors=True
        )


def _older_than(path: Path, cutoff: float) -> bool:
    try:
        return path.lstat().st_mtime < cutoff
    except OSError:
        return False


def sweep_orphan_transcripts(
    known_ids: set[str],
    min_age_s: float,
    dirs: set[Path] | None = None,
    home: Path | None = None,
) -> int:
    """Remove transcripts and task lists of tasks that no longer exist.

    Only names that are ours (``<home>/tasks/<uuid>``, ``vibe-<8 hex>``)
    and older than *min_age_s* — a task created after *known_ids* was read
    is young, and is never mistaken for a deleted one. Blocking.
    """
    cutoff = time.time() - min_age_s
    prefixes = _task_prefixes(home or VIBE_SELLER_DIR)
    id8s = {t[:8] for t in known_ids}
    removed = 0
    for config in dirs if dirs is not None else claude_config_dirs():
        projects = config / 'projects'
        if projects.is_dir():
            for project in projects.iterdir():
                name = project.name
                prefix = next((p for p in prefixes if name.startswith(p)), None)
                if prefix is None:
                    continue
                tid = name[len(prefix) :]
                if not _TASK_ID_RE.fullmatch(tid) or tid in known_ids:
                    continue
                if _older_than(project, cutoff):
                    shutil.rmtree(project, ignore_errors=True)
                    removed += 1
        lists = config / 'tasks'
        if lists.is_dir():
            for entry in lists.iterdir():
                m = _TASK_LIST_RE.fullmatch(entry.name)
                if not m or m.group(1) in id8s:
                    continue
                if _older_than(entry, cutoff):
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
    return removed
