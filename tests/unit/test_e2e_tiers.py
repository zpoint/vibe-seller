"""Every e2e test runs in exactly the tier its needs decide.

A test that needs a real model carries ``real_model`` and runs only in
the approval-gated ``e2e-test`` job (``-m real_model``). Every other e2e
test runs in a free ``e2e-mock-cli`` shard on every PR
(``-m "not real_model"``), whose file lists are spelled out in ci.yml.
A file in neither runs nowhere; a file wholly ``real_model`` listed in a
shard is deselected there and only looks covered.
"""

import ast
from pathlib import Path
import subprocess

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
E2E = ROOT / 'tests' / 'e2e'
CI = ROOT / '.github' / 'workflows' / 'ci.yml'
CHATBOT = ROOT / '.github' / 'workflows' / 'chatbot-e2e.yml'


def _ci() -> dict:
    return yaml.safe_load(CI.read_text(encoding='utf-8'))


def _shard_files() -> dict[str, list[int]]:
    """``test_x.py`` -> the mock shards that list it."""
    job = _ci()['jobs']['e2e-mock-cli-shards']
    listed: dict[str, list[int]] = {}
    for entry in job['strategy']['matrix']['include']:
        for path in entry['files'].split():
            listed.setdefault(Path(path).name, []).append(entry['shard'])
    return listed


def _names_real_model(node: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr == 'real_model'
        for n in ast.walk(node)
    )


def _tiers(path: Path) -> tuple[bool, int, int]:
    """(module marked, tests marked, tests) for one e2e module."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    module = False
    marked = total = 0
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == 'pytestmark'
            for t in node.targets
        ):
            module = module or _names_real_model(node.value)
        funcs = []
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            funcs = [(node, [])]
        elif isinstance(node, ast.ClassDef) and node.name.startswith('Test'):
            funcs = [
                (f, node.decorator_list)
                for f in node.body
                if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)
            ]
        for func, outer in funcs:
            if not func.name.startswith('test_'):
                continue
            total += 1
            if any(
                _names_real_model(d) for d in [*outer, *func.decorator_list]
            ):
                marked += 1
    return module, marked, total


def _wholly_real() -> dict[str, bool]:
    """``test_x.py`` -> whether every test in it is ``real_model``."""
    found = {}
    for path in sorted(E2E.glob('test_*.py')):
        module, marked, total = _tiers(path)
        found[path.name] = module or (total > 0 and marked == total)
    return found


def test_every_e2e_file_runs_in_a_tier():
    listed = _shard_files()
    nowhere = [
        name
        for name, real in _wholly_real().items()
        if not real and name not in listed
    ]
    assert not nowhere, (
        'these e2e files need no model (not marked real_model) but no '
        'e2e-mock-cli shard in ci.yml lists them, so no CI job runs '
        f'them: {nowhere}. Add each to a shard, or mark it '
        '`pytest.mark.real_model` if it needs a real model.'
    )


def test_no_shard_lists_a_wholly_real_model_file():
    real = _wholly_real()
    wasted = sorted(name for name in _shard_files() if real.get(name))
    assert not wasted, (
        f'{wasted} are wholly real_model, so the shard deselects every '
        'test in them (-m "not real_model"): drop them from the shard.'
    )


def test_shards_list_existing_files_once():
    real = _wholly_real()
    listed = _shard_files()
    missing = sorted(n for n in listed if n not in real)
    twice = sorted(n for n, shards in listed.items() if len(shards) > 1)
    assert not missing, f'shard lists name missing files: {missing}'
    assert not twice, f'files listed in more than one shard: {twice}'


def test_each_job_selects_its_tier():
    jobs = _ci()['jobs']
    mock = next(
        s['run']
        for s in jobs['e2e-mock-cli-shards']['steps']
        if s.get('name', '').startswith('Run mock CLI E2E tests')
    )
    real = next(
        s['run']
        for s in jobs['e2e-test']['steps']
        if s.get('name') == 'Run E2E tests'
    )
    assert '-m "not real_model"' in mock, mock
    assert '-m real_model' in real, real


def _step(job: dict, name: str) -> str:
    return next(s['run'] for s in job['steps'] if s.get('name') == name)


def _chat_files() -> set[str]:
    """What scripts/chat_e2e_files.sh names, as both workflows ask it."""
    listed = subprocess.run(
        ['bash', str(ROOT / 'scripts' / 'chat_e2e_files.sh')],
        capture_output=True,
        text=True,
        check=True,
        encoding='utf-8',
    ).stdout.split()
    return {Path(line).name for line in listed}


def _runs_in() -> dict[str, set[str]]:
    """workflow job -> the real_model files it runs."""
    real = {
        path.name for path in E2E.glob('test_*.py') if any(_tiers(path)[:2])
    }
    ci = _step(_ci()['jobs']['e2e-test'], 'Run E2E tests')
    jobs = yaml.safe_load(CHATBOT.read_text(encoding='utf-8'))['jobs']
    run = _step(jobs['chatbot-e2e'], 'Run the chat bot E2E')
    left_out, taken = set(), set()
    listed, _, pytest_line = ci.partition('uv run pytest')
    if 'scripts/chat_e2e_files.sh' in listed and '$CHAT_IGNORES' in pytest_line:
        left_out = _chat_files()
    if 'scripts/chat_e2e_files.sh' in run and '-m real_model' in run:
        taken = _chat_files()
    return {'ci': real - left_out, 'chatbot': real & taken}


def test_every_real_model_file_runs_in_exactly_one_workflow():
    runs = _runs_in()
    real = {
        path.name for path in E2E.glob('test_*.py') if any(_tiers(path)[:2])
    }
    assert runs['chatbot'], 'no chat file found'
    both = runs['ci'] & runs['chatbot']
    neither = real - runs['ci'] - runs['chatbot']
    assert not both and not neither, f'{both=} {neither=}'


def test_chatbot_workflow_is_approval_gated_and_gates_releases():
    jobs = yaml.safe_load(CHATBOT.read_text(encoding='utf-8'))['jobs']
    assert jobs['e2e-approval']['environment'] == 'e2e'
    assert 'e2e-approval' in jobs['chatbot-e2e']['needs']
    workflows = CI.parent
    release = yaml.safe_load(
        (workflows / 'release.yml').read_text(encoding='utf-8')
    )['jobs']
    nightly = yaml.safe_load(
        (workflows / 'nightly.yml').read_text(encoding='utf-8')
    )['jobs']
    assert 'chatbot-e2e-test' in release['publish-testpypi']['needs']
    for job in ('build', 'build-windows-installer'):
        assert 'chatbot-test' in nightly[job]['needs'], job


def _needs(job: dict) -> set[str]:
    needs = job.get('needs')
    if not needs:
        return set()
    return {needs} if isinstance(needs, str) else set(needs)


def test_the_real_model_gates_run_one_at_a_time():
    """The model-running gates share one set of provider keys, so they
    never run beside one another: the chat bot run is ONE leg (no
    matrix), and in release and nightly the later gates wait for the
    earlier ones instead of overlapping."""
    bot = yaml.safe_load(CHATBOT.read_text(encoding='utf-8'))['jobs']
    assert 'strategy' not in bot['chatbot-e2e'], 'one chat leg, no matrix'

    workflows = CI.parent
    release = yaml.safe_load(
        (workflows / 'release.yml').read_text(encoding='utf-8')
    )['jobs']
    # One chain: CI -> chat bots -> Windows installer -> Windows upgrade.
    assert 'ci-test' in _needs(release['chatbot-e2e-test'])
    assert 'chatbot-e2e-test' in _needs(release['windows-installer-test'])
    assert 'windows-installer-test' in _needs(release['windows-upgrade-test'])
    # skip_gates and the implicit success() gating are unchanged.
    for job in (
        'chatbot-e2e-test',
        'windows-installer-test',
        'windows-upgrade-test',
    ):
        assert release[job]['if'] == '${{ !inputs.skip_gates }}', job
    # A failed or cancelled gate still stops the publish.
    publish = release['publish-testpypi']
    assert {
        'ci-test',
        'chatbot-e2e-test',
        'windows-installer-test',
        'windows-upgrade-test',
    } <= _needs(publish)
    assert "!contains(needs.*.result, 'failure')" in publish['if']
    assert "!contains(needs.*.result, 'cancelled')" in publish['if']
    assert 'inputs.skip_gates ||' in publish['if']

    nightly = yaml.safe_load(
        (workflows / 'nightly.yml').read_text(encoding='utf-8')
    )['jobs']
    assert 'test' in _needs(nightly['chatbot-test'])
    for job in ('build', 'build-windows-installer'):
        assert {'test', 'chatbot-test'} <= _needs(nightly[job]), job


def _triggers(doc: dict) -> dict:
    return doc.get('on', doc.get(True)) or {}


def _caller(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def test_one_chat_e2e_workflow_runs_on_prs_behind_one_approval():
    """The chat bot's real-model run is ONE workflow — chatbot-e2e.yml —
    triggered directly on a PR and behind ONE `e2e` approval; there are
    no per-platform caller files. release.yml and nightly.yml call the
    same workflow."""
    assert list(CHATBOT.parent.glob('chatbot-e2e-*.yml')) == []
    shared = _caller(CHATBOT)
    triggers = _triggers(shared)
    assert set(triggers) == {
        'pull_request',
        'workflow_call',
        'workflow_dispatch',
    }
    request = triggers['pull_request']
    assert request.get('branches') == ['main']
    paths = request.get('paths') or []
    assert '.github/workflows/chatbot-e2e.yml' in paths
    assert 'tests/e2e/chat_*.py' in paths
    assert 'tests/e2e/test_chat_*.py' in paths
    jobs = shared['jobs']
    assert jobs['e2e-approval']['environment'] == 'e2e'
    assert jobs['e2e-approval']['if'] == "github.event_name == 'pull_request'"
    assert 'e2e-approval' in jobs['chatbot-e2e']['needs']


def test_chat_concurrency_keeps_caller_runs_apart():
    """A PR run, release, nightly and a manual dispatch never cancel
    each other on one ref."""
    shared = _caller(CHATBOT)
    conc = shared['concurrency']
    group = conc['group']
    assert conc['cancel-in-progress'] is True
    assert "inputs.lane || 'dispatch'" in group
    assert 'github.head_ref || github.ref' in group
    assert 'github.workflow' not in group
    # A manual dispatch declares no lane input: its group uses 'dispatch'.
    assert 'lane' not in _triggers(shared)['workflow_dispatch']['inputs']
    default_lane = 'dispatch'
    assert default_lane not in {'release', 'nightly'}

    workflows = CI.parent
    release = yaml.safe_load(
        (workflows / 'release.yml').read_text(encoding='utf-8')
    )['jobs']
    nightly = yaml.safe_load(
        (workflows / 'nightly.yml').read_text(encoding='utf-8')
    )['jobs']
    assert release['chatbot-e2e-test']['with']['lane'] == 'release'
    assert nightly['chatbot-test']['with']['lane'] == 'nightly'
    # release, nightly and the default (a PR run / dispatch) are distinct.
    assert len({'release', 'nightly', default_lane}) == 3


CHAT_MOCK = 'test_chatbot_platforms_mock.py'


def test_the_real_model_chat_tier_is_wecoms_full_scenario_set():
    """Real-model chat e2e runs on ONE platform — WeCom's whole scenario
    set; no other platform file carries chat_harness tests."""
    files = _chat_files()
    assert files == {'test_chat_wecom.py'}, files
    module, _marked, total = _tiers(E2E / 'test_chat_wecom.py')
    assert module and total > 1, 'module-level real_model, the full set'
    built = {
        path.name
        for path in E2E.glob('test_chat_*.py')
        if 'chat_harness' in path.read_text(encoding='utf-8')
    }
    assert built == {'test_chat_wecom.py'}, built


def test_every_platforms_chat_mechanics_run_free_with_the_scripted_agent():
    """Each platform's connect, store question, buttons, files and group
    chat run with the scripted fake agent (no real_model mark) in a free
    e2e-mock-cli shard; the mock module is no real-model chat file."""
    assert CHAT_MOCK not in _chat_files(), 'the mock tier is no chat e2e file'
    path = E2E / CHAT_MOCK
    assert path.is_file(), f'{CHAT_MOCK} is missing'
    module, marked, total = _tiers(path)
    assert not module and marked == 0 and total > 0, (
        'the chat mock tier spends no model'
    )
    assert CHAT_MOCK in _shard_files(), 'no e2e-mock-cli shard runs it'
    source = path.read_text(encoding='utf-8')
    assert 'STAND_INS' in source, 'it covers every platform stand-in'
    for case in (
        'case_connected',
        'case_store_question',
        'case_question_and_rerun',
        'case_report',
        'case_inbound_file',
        'case_group_chat',
    ):
        assert case in source, f'{case} is not run for the platforms'
