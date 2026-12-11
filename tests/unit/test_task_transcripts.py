"""Claude Code's per-task transcripts go with the task."""

import os
from pathlib import Path
import time

import pytest

from app.workspace.claude_memory_cleanup import sanitize_path
from app.workspace.task_transcripts import (
    remove_task_transcripts,
    sweep_orphan_transcripts,
)

pytestmark = pytest.mark.unit

LIVE = 'aaaaaaaa-0000-0000-0000-000000000001'
GONE = 'bbbbbbbb-0000-0000-0000-000000000002'


def _transcript(config: Path, home: Path, tid: str, age_s: float = 0) -> Path:
    # Claude Code's naming: every non-alphanumeric character is '-'.
    project = config / 'projects' / sanitize_path(str(home / 'tasks' / tid))
    project.mkdir(parents=True)
    (project / 'session.jsonl').write_text('{}', encoding='utf-8')
    lst = config / 'tasks' / f'vibe-{tid[:8]}'
    lst.mkdir(parents=True)
    t = time.time() - age_s
    for p in (project, lst):
        os.utime(p, (t, t))
    return project


@pytest.fixture
def home(tmp_path):
    # An underscore and a dot, as in real homes ('/Users/a_b/.vibe-seller').
    return tmp_path / 'user_x' / '.vibe-seller'


def test_removing_a_task_removes_its_transcripts_in_every_config_dir(
    tmp_path, home
):
    configs = {tmp_path / 'claude', tmp_path / 'profile-claude'}
    projects = [_transcript(c, home, GONE) for c in configs]
    keep = _transcript(tmp_path / 'claude', home, LIVE)

    remove_task_transcripts(GONE, dirs=configs, home=home)

    for c, project in zip(configs, projects):
        assert not project.exists()
        assert not (c / 'tasks' / f'vibe-{GONE[:8]}').exists()
    assert keep.exists()


def test_the_sweep_takes_only_old_transcripts_of_deleted_tasks(tmp_path, home):
    config = tmp_path / 'claude'
    live = _transcript(config, home, LIVE, age_s=10 * 86400)
    gone = _transcript(config, home, GONE, age_s=10 * 86400)
    young = 'cccccccc-0000-0000-0000-000000000003'
    young_dir = _transcript(config, home, young)
    # Someone's own Claude Code project, and the runtime home itself.
    mine = config / 'projects' / '-Users-someone-code-project'
    mine.mkdir()
    assistant = config / 'projects' / sanitize_path(str(home))
    assistant.mkdir()
    for p in (mine, assistant):
        os.utime(p, (0, 0))

    removed = sweep_orphan_transcripts(
        {LIVE}, min_age_s=86400, dirs={config}, home=home
    )

    assert removed == 2  # the project and the task list of GONE
    assert not gone.exists()
    assert not (config / 'tasks' / f'vibe-{GONE[:8]}').exists()
    assert live.exists() and (config / 'tasks' / f'vibe-{LIVE[:8]}').exists()
    assert young_dir.exists()
    assert mine.exists() and assistant.exists()
