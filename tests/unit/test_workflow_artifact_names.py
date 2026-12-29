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
_INPUT = re.compile(r'\$\{\{\s*inputs\.(\w+)\s*\}\}')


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
    # Its own jobs and those of the workflows it calls.
    uploaded = {
        re.sub(r'\$\{\{.*?\}\}', '*', n)
        for called in _files_of_run(name)
        for n in _artifact_names(called, 'upload')
    }
    downloads = set(_artifact_names(name, 'download'))
    handed = {n for n in downloads if _INPUT.fullmatch(n)}
    missing = downloads - handed - uploaded
    assert not missing, f'{name}: downloads {sorted(missing)} from elsewhere'


@pytest.mark.parametrize('caller', sorted(set(_files_of_run('release.yml'))))
def test_a_name_handed_to_a_callee_is_uploaded_by_the_caller(caller):
    """A reusable workflow may download ``${{ inputs.x }}``; the caller
    must pass a name it uploads in a job that finished before the call."""
    doc = yaml.safe_load((WORKFLOWS / caller).read_text(encoding='utf-8'))
    for call in doc['jobs'].values():
        uses = call.get('uses', '')
        if not uses.startswith(_LOCAL):
            continue
        needs = call.get('needs') or []
        needs = [needs] if isinstance(needs, str) else needs
        ready = set()
        for job in needs:
            need = doc['jobs'][job]
            if need.get('uses', '').startswith(_LOCAL):
                callee = need['uses'].removeprefix(_LOCAL)
                ready |= set(_artifact_names(callee, 'upload'))
            ready |= {
                (step.get('with') or {}).get('name')
                for step in need.get('steps') or []
                if step.get('uses', '').startswith('actions/upload-artifact@')
            }
        for wanted in _artifact_names(uses.removeprefix(_LOCAL), 'download'):
            handed = _INPUT.fullmatch(wanted)
            passed = handed and (call.get('with') or {}).get(handed[1])
            if passed:
                assert passed in ready, f'{caller}: {passed} is not there'
