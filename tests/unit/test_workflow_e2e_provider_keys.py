"""Every e2e step that picks its provider from a variable has every key.

The provider an agent e2e runs on is a repository variable
(``E2E_PROVIDER_MAP`` / ``E2E_SMOKE_PROVIDER``), changed in Settings
without a code change. The keys are named in each workflow. A step that
names only some providers' keys breaks the moment the variable names
another one (``Missing API key for provider 'deepseek'`` on both
Windows gates of a release), so each such step carries every provider's
``{NAME}_API_KEY`` / ``_BASE_URL`` / ``_MODEL``.
"""

from pathlib import Path
import re

import pytest
import yaml

pytestmark = pytest.mark.unit

WORKFLOWS = Path(__file__).resolve().parents[2] / '.github' / 'workflows'
_KEY = re.compile(r'^([A-Z][A-Z0-9_]*)_API_KEY$')
_FIELDS = ('API_KEY', 'BASE_URL', 'MODEL')


def _provider_steps():
    """``(where, env)`` for each step that runs with E2E_PROVIDER_MAP,
    its env merged from the workflow, the job and the step."""
    for path in sorted(WORKFLOWS.glob('*.yml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8'))
        top = doc.get('env') or {}
        for job_name, job in (doc.get('jobs') or {}).items():
            job_env = {**top, **(job.get('env') or {})}
            for step in job.get('steps') or []:
                env = {**job_env, **(step.get('env') or {})}
                if 'E2E_PROVIDER_MAP' in env:
                    yield f'{path.name} job {job_name}', env


def _providers(env):
    return {m.group(1) for k in env if (m := _KEY.match(k))}


def test_every_provider_step_carries_every_providers_keys():
    steps = list(_provider_steps())
    assert steps, 'no e2e step sets E2E_PROVIDER_MAP'
    known = set().union(*(_providers(env) for _, env in steps))
    missing = set()
    for where, env in steps:
        for name in sorted(known):
            for field in _FIELDS:
                var = f'{name}_{field}'
                want = f'${{{{ secrets.{var} }}}}'
                if env.get(var) != want:
                    missing.add(f'{where}: {var}')
    assert not missing, '\n'.join(sorted(missing))
