"""A release tests the installer it ships, before anything is published.

release.yml builds one installer. The Windows upgrade gate installs that
file, no publishing job runs without it, and the release page gets the
file the gate hashed.
"""

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[2] / '.github' / 'workflows'
BUILD = 'build-windows-installer'
GATE = 'windows-upgrade-test'
VERIFY = 'installer-verified'
_OWN_BUILD = '${{ !inputs.installer_artifact }}'


def _load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding='utf-8'))


def _needs(jobs, name):
    needs = jobs[name].get('needs') or []
    return {needs} if isinstance(needs, str) else set(needs)


def _ancestors(jobs, name):
    seen = set()
    for need in _needs(jobs, name):
        seen |= {need} | _ancestors(jobs, need)
    return seen


def _text(job):
    return yaml.safe_dump(job, width=10_000)


def _steps(job):
    """A job's steps, through the reusable workflow it calls."""
    if 'uses' not in job:
        return job['steps']
    called = _load(job['uses'].rsplit('/', 1)[1])['jobs'].values()
    return [step for inner in called for step in inner['steps']]


def _publishing(jobs):
    marks = ('gh-action-pypi-publish', 'r2_publish.sh', 'gh release create')
    return {n for n, job in jobs.items() if any(m in _text(job) for m in marks)}


def test_the_gate_upgrades_to_the_installer_the_release_builds():
    jobs = _load('release.yml')['jobs']
    given = jobs[GATE]['with']
    assert {BUILD, 'plan'} <= _needs(jobs, GATE)
    uploads = {
        step['with']['name']: step['with']['path']
        for step in _steps(jobs[BUILD])
        if step.get('uses', '').startswith('actions/upload-artifact@')
    }
    assert uploads[given['installer_artifact']].endswith('VibeSeller-Setup.exe')
    assert given['test_inputs_artifact'] in uploads
    assert given['new_version'] == '${{ needs.plan.outputs.version }}'


def test_the_gate_builds_only_when_it_is_given_no_installer():
    steps = _load('windows-upgrade.yml')['jobs']['upgrade']['steps']
    builds = [s for s in steps if r'windows\build.ps1' in str(s.get('run', ''))]
    assert builds
    assert all(s.get('if') == _OWN_BUILD for s in builds)


def test_every_publishing_job_waits_for_the_verified_installer():
    jobs = _load('release.yml')['jobs']
    publishing = _publishing(jobs)
    assert {'publish-testpypi', 'publish-pypi', 'github-release'} <= publishing
    for name in publishing - {'publish-testpypi'}:
        assert 'publish-testpypi' in _ancestors(jobs, name), name
    first = jobs['publish-testpypi']
    assert {VERIFY, GATE} <= _needs(jobs, 'publish-testpypi')
    # skip_gates tolerates skipped gates, never a skipped installer check.
    assert f"needs.{VERIFY}.result == 'success'" in first['if']
    assert {BUILD, GATE} <= _needs(jobs, VERIFY)
    assert 'check_installer_version.py' in yaml.safe_dump(
        _steps(jobs[BUILD]), width=10_000
    )
    assert 'if' not in jobs[BUILD]


def test_the_release_ships_the_file_the_gate_hashed():
    jobs = _load('release.yml')['jobs']
    gate = _load('windows-upgrade.yml')
    # PyYAML reads the bare key ``on`` as True.
    outputs = gate[True]['workflow_call']['outputs']
    assert outputs['installer_sha256']['value'] == (
        '${{ jobs.upgrade.outputs.installer_sha256 }}'
    )
    for name in (VERIFY, 'github-release'):
        assert f'needs.{GATE}.outputs.installer_sha256' in _text(jobs[name])
    checked = yaml.safe_dump(_steps(jobs[VERIFY]), width=10_000)
    assert 'verify_tested_installer.sh' in checked
    steps = [_text(s) for s in jobs['github-release']['steps']]
    verified = next(
        i for i, s in enumerate(steps) if 'verify_tested_installer.sh' in s
    )
    shipped = [
        i
        for i, s in enumerate(steps)
        if 'r2_publish.sh' in s or 'gh release create' in s
    ]
    assert shipped and verified < min(shipped)
