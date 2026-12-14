"""The LLM a workflow run uses comes from a variable, its secrets
from generic slots — never a provider name in YAML.

The provider an agent e2e / AI-integration / doc-review run uses is
repository configuration (``E2E_PROVIDER_MAP`` / ``E2E_SMOKE_PROVIDER``
/ ``AI_TEST_PROVIDERS`` / ``DOC_REVIEW_PROVIDERS``), changed in
Settings without a code change.
GitHub Actions expressions cannot split a comma-separated variable
and a step's ``env`` cannot loop, so each consuming job resolves the
distinct names once (``scripts/llm_provider_env.sh resolve`` → a
padded JSON array step output) and then passes the named providers'
secrets through a fixed set of generic slots
(``LLM_SLOT<i>_<FIELD>``, each a ``secrets[format(...)]`` lookup
keyed on the resolved name — the slot lines are the only place
secrets are touched, and they name no provider).

This test pins that design from the workflow files:

* no workflow references a provider's secrets by name (a literal
  ``secrets.<NAME>_API_KEY`` would put the provider choice back in
  code, and silently stop following the variable);
* every job that reads a provider variable has, in order, a resolve
  step and an export step carrying the full slot set with the exact
  dynamic lookups, and no pytest step with the provider env runs
  before the export.

``doc-check.yml`` used to be excluded: the doc-review bot named its
LLM (GLM) in workflow config. Since 2026-12-14 it drives Claude Code
headless through the same pinned install and the same
``DOC_REVIEW_PROVIDERS`` variable, so the exclusion is gone.
"""

from pathlib import Path
import re
import subprocess

import pytest
import yaml

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / '.github' / 'workflows'
SCRIPT = REPO / 'scripts' / 'llm_provider_env.sh'

RESOLVE_ID = 'llm_providers'
FIELDS = ('API_KEY', 'BASE_URL', 'MODEL')
EXCLUDED: set[str] = set()
PROVIDER_VARS = (
    'E2E_PROVIDER_MAP',
    'E2E_SMOKE_PROVIDER',
    'AI_TEST_PROVIDERS',
    'DOC_REVIEW_PROVIDERS',
)

_LITERAL_SECRET = re.compile(
    r'secrets\.[A-Z][A-Z0-9_]*_(?:API_KEY|BASE_URL|MODEL)\b'
    r"|secrets\[['\"]"
)


def _slot_count() -> int:
    """SLOT_COUNT from the script — the workflows' slot lines must
    cover exactly this many slots."""
    text = SCRIPT.read_text(encoding='utf-8')
    found = re.search(r'^SLOT_COUNT=(\d+)$', text, re.MULTILINE)
    assert found, 'SLOT_COUNT not found in scripts/llm_provider_env.sh'
    return int(found.group(1))


def _bash_ok() -> bool:
    return (
        subprocess.run(
            ['bash', '-n', str(SCRIPT)], capture_output=True
        ).returncode
        == 0
    )


def _jobs():
    """``(workflow_name, job_name, job_doc, steps)`` for every job of
    every workflow (steps = the raw step dicts, in order)."""
    for path in sorted(WORKFLOWS.glob('*.yml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8'))
        for job_name, job in (doc.get('jobs') or {}).items():
            yield path.name, job_name, job, job.get('steps') or []


def _uses_provider_variable(job) -> bool:
    """Whether the job reads any provider variable, at job or step
    level."""
    envs = [job.get('env') or {}] + [
        s.get('env') or {} for s in job.get('steps') or []
    ]
    blob = ' '.join(str(v) for e in envs for v in e.values())
    return any(f'vars.{name}' in blob for name in PROVIDER_VARS)


def _slot_expr(i: int, field: str) -> str:
    """The exact dynamic lookup a slot line must carry."""
    return (
        "${{ secrets[format('{0}_" + field + "', "
        'fromJSON(steps.' + RESOLVE_ID + '.outputs.slots)[' + str(i) + '])] '
        '}}'
    )


def _resolve_step(steps):
    for i, step in enumerate(steps):
        run = str(step.get('run', ''))
        if step.get('id') == RESOLVE_ID and re.search(
            r'llm_provider_env\.sh\s+resolve', run
        ):
            return i, step
    return None, None


def _resolve_failures(step) -> list[str]:
    """The resolve step must propagate the script's exit code.

    ``echo "slots=$(...)"`` would swallow it: a resolve failure (an
    unset variable, a malformed name) would leave the step green with
    an empty output. The assignment form fails the step under the
    runner's ``bash -e``.
    """
    run = str(step.get('run', ''))
    problems = []
    if not re.search(r'slots=\$\(bash', run):
        problems.append('resolve run is not the assignment form')
    if re.search(r'echo "slots=\$\(', run):
        problems.append('resolve run swallows the exit code in echo "$(...)"')
    return problems


def _export_step(steps):
    for i, step in enumerate(steps):
        if re.search(
            r'llm_provider_env\.sh\s+export', str(step.get('run', ''))
        ):
            return i, step
    return None, None


def test_no_workflow_names_a_providers_secrets():
    hits = []
    for path in sorted(WORKFLOWS.glob('*.yml')):
        if path.name in EXCLUDED:
            continue
        for m in _LITERAL_SECRET.finditer(path.read_text(encoding='utf-8')):
            hits.append(f'{path.name}: {m.group(0)}')
    assert not hits, '\n'.join(hits)


def test_every_provider_job_resolves_and_exports_the_named_secrets():
    problems = []
    slots = _slot_count()
    for wf, job_name, job, steps in _jobs():
        if not _uses_provider_variable(job):
            continue
        where = f'{wf} job {job_name}'
        ri, resolve = _resolve_step(steps)
        if resolve is None:
            problems.append(f'{where}: no resolve step (id {RESOLVE_ID})')
            continue
        for problem in _resolve_failures(resolve):
            problems.append(f'{where}: {problem}')
        xi, export = _export_step(steps)
        if export is None:
            problems.append(f'{where}: no export step')
            continue
        if xi < ri:
            problems.append(f'{where}: export step before resolve step')
        env = export.get('env') or {}
        for i in range(slots):
            for field in FIELDS:
                var = f'LLM_SLOT{i}_{field}'
                if env.get(var) != _slot_expr(i, field):
                    problems.append(f'{where}: {var} is not the dynamic lookup')
        # Every pytest step that runs with the provider env must come
        # after the export (its secrets are in the job's env by then).
        for i, step in enumerate(steps):
            run = str(step.get('run', ''))
            if 'pytest' not in run or i > xi:
                continue
            step_env = {**(job.get('env') or {}), **(step.get('env') or {})}
            if any(
                v in step_env for v in ('E2E_PROVIDER_MAP', 'AI_TEST_PROVIDERS')
            ):
                problems.append(
                    f'{where}: step {i + 1} runs pytest with the provider '
                    f'env before the secrets export'
                )
    assert not problems, '\n'.join(problems)


def test_the_slot_script_parses():
    # Cheap syntactic gate so a broken script cannot pass silently
    # alongside the workflow checks above.
    if not _bash_ok():
        pytest.fail('bash -n scripts/llm_provider_env.sh failed')
