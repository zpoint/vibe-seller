"""A shell continuation in a workflow ``run:`` script stays a command.

A ``#`` comment line directly after a backslash continuation breaks
it: bash removes the backslash-newline first, so the ``#`` comments
out the rest of the same logical line and the command ends early — the
next option line then runs as a command of its own. ci.yml's e2e step
lost its second ``--ignore=`` that way (the last line exited 127 after
pytest had passed). Comments belong above the command, never inside
its continuation.
"""

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[2] / '.github' / 'workflows'


def _run_scripts():
    for path in sorted(WORKFLOWS.glob('*.yml')):
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        for job in (data.get('jobs') or {}).values():
            for step in job.get('steps') or []:
                run = step.get('run')
                if isinstance(run, str):
                    yield path.name, step.get('name', ''), run


def test_no_comment_inside_a_shell_line_continuation():
    offenders = []
    for workflow, name, run in _run_scripts():
        lines = run.splitlines()
        for i in range(len(lines) - 1):
            cur = lines[i]
            nxt = lines[i + 1].strip()
            if (
                cur.rstrip().endswith('\\')
                and not cur.lstrip().startswith('#')
                and nxt.startswith('#')
            ):
                offenders.append((workflow, name, cur.strip()))
    assert not offenders, offenders
