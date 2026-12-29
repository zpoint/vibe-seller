"""Artifact names are unique within one workflow run.

A reusable workflow uploads into its caller's run, and a download by
name takes whichever same-named artifact is newest. A gate that uploads
under the name of the release's own build therefore hands its test build
to the publishing job.
"""

from collections import Counter
from pathlib import Path
import re

import pytest
import yaml

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[2] / '.github' / 'workflows'
_LOCAL = './.github/workflows/'


def _jobs(name):
    doc = yaml.safe_load((WORKFLOWS / name).read_text(encoding='utf-8'))
    return doc['jobs'].values()


def _files_of_run(name):
    """Every workflow file of one run, once per call of it."""
    yield name
    for job in _jobs(name):
        uses = job.get('uses', '')
        if uses.startswith(_LOCAL):
            yield from _files_of_run(uses.removeprefix(_LOCAL))


def _artifact_names(name, action):
    for job in _jobs(name):
        for step in job.get('steps') or []:
            if step.get('uses', '').startswith(f'actions/{action}-artifact@'):
                named = (step.get('with') or {}).get('name')
                if named:
                    yield named
                elif action == 'upload':
                    yield 'artifact'


@pytest.mark.parametrize('root', ['release.yml', 'nightly.yml'])
def test_one_run_never_uploads_a_name_twice(root):
    uploads = Counter(
        artifact
        for name in _files_of_run(root)
        for artifact in _artifact_names(name, 'upload')
    )
    assert uploads
    twice = sorted(n for n, count in uploads.items() if count > 1)
    assert not twice, f'{root}: uploaded more than once in a run: {twice}'


@pytest.mark.parametrize('name', sorted(set(_files_of_run('release.yml'))))
def test_a_workflow_downloads_only_what_it_uploads(name):
    uploaded = {
        re.sub(r'\$\{\{.*?\}\}', '*', n)
        for n in _artifact_names(name, 'upload')
    }
    missing = set(_artifact_names(name, 'download')) - uploaded
    assert not missing, f'{name}: downloads {sorted(missing)} from elsewhere'
