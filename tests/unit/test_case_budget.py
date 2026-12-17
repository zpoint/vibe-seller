"""The e2e case budget is pinned: one hard 10-minute deadline per case.

The user's rule (JOB e2e-budget-cap): a case past 10 minutes FAILS
loudly with the budget phrase, its case id and its task ids, and every
agent log it produced is exported to ``logs/agent-dumps/<case-id>/``
before its tasks are stopped through the normal stop API. These pins
hold the mechanism itself — the cap arithmetic, the loud failure, the
poll integration, and the export-then-stop order — so no later change
can quietly turn the budget into a soft suggestion.
"""

import json
from types import SimpleNamespace
import uuid

import httpx
import pytest

from tests.e2e import (
    case_budget,
    e2e_helpers,
    test_catalog_sync as catalog_sync_mod,
)

pytestmark = pytest.mark.unit

_FAKE_BASE = 'http://budgetpin.test'


@pytest.fixture(autouse=True)
def _no_case_leaks(monkeypatch):
    """Every test leaves the module with no case running, and the fake
    server's hostname stays OFF any ambient proxy (a dev box behind
    ClashX otherwise 502s the fake domain before the handler sees it —
    the loopback servers the real harness talks to are exempt)."""
    monkeypatch.setenv('NO_PROXY', 'budgetpin.test')
    yield
    case_budget.end()


def _api(requests):
    """A MockTransport standing in for the e2e server, recording every
    request it sees in *requests* as ``(method, path)``."""

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.url.path == '/api/auth/login':
            return httpx.Response(200, json={'ok': True})
        if request.url.path.endswith('/agent/stop'):
            return httpx.Response(200, json={'ok': True})
        if request.method == 'GET' and '/api/tasks/' in request.url.path:
            if request.url.path.endswith('/messages'):
                return httpx.Response(
                    200, json=[{'role': 'user', 'content': 'hi'}]
                )
            return httpx.Response(
                200,
                json={
                    'id': request.url.path.rsplit('/', 1)[-1],
                    'status': 'running',
                    'result': None,
                },
            )
        return httpx.Response(404, json={'detail': 'no such route'})

    return httpx.MockTransport(handler)


# ── the cap ─────────────────────────────────────────────────────────


def test_the_budget_is_ten_minutes():
    assert case_budget.E2E_CASE_BUDGET_S == 600.0


def test_cap_timeout_without_a_case_is_the_callers_own():
    assert case_budget.cap_timeout(123.0) == 123.0


def test_cap_timeout_caps_to_the_remaining_budget():
    case_budget.begin('tests/e2e/test_x.py::test_y', budget_s=5.0)
    capped = case_budget.cap_timeout(600.0)
    assert 0 < capped <= 5.0
    # The caller's tighter timeout still wins.
    assert case_budget.cap_timeout(1.0) <= 1.0


def test_cap_timeout_never_goes_negative_past_the_deadline():
    case_budget.begin('tests/e2e/test_x.py::test_overrun', budget_s=-1.0)
    assert case_budget.cap_timeout(600.0) == 0.0


def test_exceeded_only_with_a_running_overrun_case():
    assert case_budget.exceeded() is False  # no case at all
    case_budget.begin('tests/e2e/test_x.py::test_a', budget_s=60.0)
    assert case_budget.exceeded() is False
    case_budget.end()
    case_budget.begin('tests/e2e/test_x.py::test_b', budget_s=-1.0)
    assert case_budget.exceeded() is True


# ── the registry and the loud failure ───────────────────────────────


def test_register_task_without_a_case_is_a_noop():
    case_budget.register_task('t-1', _FAKE_BASE)  # must not raise
    case_budget.begin('tests/e2e/test_x.py::test_y')
    assert case_budget.current().task_ids() == []


def test_budget_failure_names_the_case_and_its_tasks():
    case = case_budget.begin('tests/e2e/test_x.py::test_y', budget_s=-1.0)
    case.tasks.append(('a' * 36, _FAKE_BASE))
    case.tasks.append(('b' * 36, _FAKE_BASE))
    err = case_budget.budget_failure('poll gave up')
    assert isinstance(err, AssertionError)  # fails the case, loudly
    message = str(err)
    assert 'exceeded the 10-minute e2e budget' in message
    assert 'test_x.py::test_y' in message
    assert 'aaaaaaaa' in message and 'bbbbbbbb' in message
    assert 'poll gave up' in message


def test_task_ids_are_deduplicated_in_first_seen_order():
    case = case_budget.begin('tests/e2e/test_x.py::test_y')
    case.tasks.extend([
        ('a' * 36, _FAKE_BASE),
        ('b' * 36, _FAKE_BASE),
        ('a' * 36, 'other'),
    ])
    assert case.task_ids() == ['a' * 36, 'b' * 36]


# ── poll_task_status honours the deadline ───────────────────────────


def test_a_poll_past_the_budget_fails_on_the_budget(monkeypatch):
    requests: list[tuple[str, str]] = []
    monkeypatch.setattr(e2e_helpers, 'BASE_URL', _FAKE_BASE)
    client = httpx.Client(transport=_api(requests))
    task_id = str(uuid.uuid4())
    case_budget.begin('tests/e2e/test_x.py::test_stalled', budget_s=0.3)
    with pytest.raises(
        case_budget.E2EBudgetExceeded, match='10-minute e2e budget'
    ):
        # timeout=5: the caller's own bound is loose enough that only
        # the case budget (0.3s here) can decide — and a pre-fix poll
        # fails on its own timeout in seconds, not minutes.
        e2e_helpers.poll_task_status(client, task_id, {'completed'}, timeout=5)
    # Export FIRST, stop after: the budget failure does not stop the
    # task itself — the conftest fixture dumps the case's evidence and
    # then stops it. No stop request may have left this poll.
    assert not [r for r in requests if r[1].endswith('/agent/stop')]
    # The stalled task is attributed to its case for that dump.
    assert task_id in case_budget.current().task_ids()
    client.close()


def test_a_polls_own_timeout_still_stops_and_raises_timeout(monkeypatch):
    """The caller's own, tighter timeout keeps its existing behaviour:
    stop the agent, then raise TimeoutError."""
    requests: list[tuple[str, str]] = []
    monkeypatch.setattr(e2e_helpers, 'BASE_URL', _FAKE_BASE)
    client = httpx.Client(transport=_api(requests))
    task_id = str(uuid.uuid4())
    with pytest.raises(TimeoutError, match='did not reach'):
        e2e_helpers.poll_task_status(client, task_id, {'completed'}, timeout=1)
    assert [r for r in requests if r[1].endswith('/agent/stop')]
    client.close()


# ── the failure dump: export every task, THEN stop ──────────────────


def test_export_and_stop_writes_the_case_evidence(tmp_path, monkeypatch):
    requests: list[tuple[str, str]] = []
    transport = _api(requests)
    monkeypatch.setenv('E2E_AGENT_DUMP_DIR', str(tmp_path))
    monkeypatch.setattr(e2e_helpers, 'BASE_URL', _FAKE_BASE)
    # _login normally opens a real connection; the fake server here is
    # a MockTransport, so hand the export a client bound to it (the
    # login-failure half of _login is pinned by the unreachable-server
    # test below).
    monkeypatch.setattr(
        case_budget,
        '_login',
        lambda base_url: httpx.Client(transport=transport),
    )

    task_id = str(uuid.uuid4())

    # A server log with this task's AGENT_DEBUG line.
    log_path = tmp_path / 'backend_1234.log'
    log_path.write_text(
        f'noise\nAGENT_DEBUG [{task_id[:8]}] event={{"a": 1}}\nunrelated\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(
        e2e_helpers, 'server_log_candidates', lambda base_url=None: (log_path,)
    )

    # A Claude transcript for this task under a fake config dir.
    config = tmp_path / 'claude-config'
    project = config / 'projects' / f'home-tasks-{task_id}'
    project.mkdir(parents=True)
    (project / f'{uuid.uuid4()}.jsonl').write_text(
        '{"type":"assistant","message":{"content":'
        '[{"type":"thinking","thinking":"why"}]}}\n',
        encoding='utf-8',
    )
    import app.workspace.task_transcripts as tt  # noqa: PLC0415

    monkeypatch.setattr(tt, 'claude_config_dirs', lambda: {config})

    case = case_budget.begin('tests/e2e/test_x.py::test_failed')
    case.tasks.append((task_id, _FAKE_BASE))
    try:
        case_dir = case_budget.export_and_stop(case, outcome='failed: boom')
    finally:
        case_budget.end()

    assert case_dir is not None
    task_dir = case_dir / task_id
    row = json.loads((task_dir / 'task.json').read_text(encoding='utf-8'))
    assert row['status'] == 'running'
    msgs = json.loads((task_dir / 'messages.json').read_text('utf-8'))
    assert msgs[0]['content'] == 'hi'
    debug = (task_dir / 'agent_debug_backend_1234.log').read_text('utf-8')
    assert task_id[:8] in debug and 'unrelated' not in debug
    transcripts = list((task_dir / 'transcripts').glob('*.jsonl'))
    assert len(transcripts) == 1
    assert 'thinking' in transcripts[0].read_text(encoding='utf-8')
    meta = json.loads((case_dir / 'case.json').read_text('utf-8'))
    assert meta['case'] == 'tests/e2e/test_x.py::test_failed'
    assert meta['outcome'].startswith('failed')
    assert meta['tasks'] == [{'id': task_id, 'base_url': _FAKE_BASE}]
    assert meta['stops'] == {task_id[:8]: 'HTTP 200'}

    # Export first, stop last: the stop POST is the final request the
    # fake server saw, after every export read.
    assert requests[-1] == ('POST', f'/api/tasks/{task_id}/agent/stop')
    export_reads = [r for r in requests if r[0] == 'GET']
    assert export_reads, 'the export must read the task before stopping'


def test_export_and_stop_survives_an_unreachable_server(tmp_path, monkeypatch):
    """An owned server a failing case already stopped is not an error:
    the dump records it and ships whatever disk evidence exists."""
    monkeypatch.setenv('E2E_AGENT_DUMP_DIR', str(tmp_path))

    def _dead_login(client, base_url):
        raise httpx.ConnectError('server down', request=None)

    monkeypatch.setattr(e2e_helpers, 'login_client', _dead_login)
    monkeypatch.setattr(
        e2e_helpers, 'server_log_candidates', lambda base_url=None: ()
    )
    import app.workspace.task_transcripts as tt  # noqa: PLC0415

    monkeypatch.setattr(tt, 'claude_config_dirs', lambda: set())

    case = case_budget.begin('tests/e2e/test_x.py::test_dead_server')
    case.tasks.append((str(uuid.uuid4()), 'http://127.0.0.1:9'))
    try:
        case_dir = case_budget.export_and_stop(case, outcome='failed')
    finally:
        case_budget.end()

    assert case_dir is not None
    meta = json.loads((case_dir / 'case.json').read_text(encoding='utf-8'))
    assert 'server unreachable' in ' '.join(meta['stops'].values())


def test_dump_root_honours_its_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv('E2E_AGENT_DUMP_DIR', str(tmp_path / 'dumps'))
    assert case_budget.dump_root() == tmp_path / 'dumps'
    monkeypatch.delenv('E2E_AGENT_DUMP_DIR')
    assert case_budget.dump_root().name == 'agent-dumps'
    assert case_budget.dump_root().parent.name == 'logs'


def test_case_ids_slug_to_one_directory_name():
    slug = case_budget._slug('tests/e2e/test_a.py::test_b[chromium]')
    assert slug == 'tests_e2e_test_a.py_test_b_chromium_'
    assert '/' not in slug


# ── teardown overrun: the closed case is still named ────────────────


def test_budget_failure_names_a_closed_case_after_end():
    """The fixture's teardown checks the overrun after ``end()``
    cleared the running case; the failure must still name the case,
    its tasks and the overrun detail — not "(no case running)"."""
    case = case_budget.begin(
        'tests/e2e/test_x.py::test_overrun', budget_s=600.0
    )
    case.tasks.append(('c' * 36, _FAKE_BASE))
    closed = case_budget.end()
    assert closed is case
    err = case_budget.budget_failure('case finished after 740s', case=closed)
    message = str(err)
    assert 'exceeded the 10-minute e2e budget' in message
    assert 'test_x.py::test_overrun' in message
    assert 'cccccccc' in message
    assert 'case finished after 740s' in message
    assert 'no case running' not in message
    # With neither a passed case nor a running one: the generic message.
    assert 'no case running' in str(case_budget.budget_failure())


# ── trigger_catalog_sync honours the case budget and registers tasks ─


class _Clock:
    """A wall clock whose 3-second poll sleep jumps far past the
    budget, so the sync loop exercises the budget path in no real
    time (and a pre-fix loop still terminates on its own 900 s cap)."""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def monotonic(self):
        return self.now

    def sleep(self, _seconds):
        self.now += 300.0


def _sync_api(task_id: str, requests: list[tuple[str, str]]):
    triggered = [False]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.method == 'GET' and request.url.path.endswith('/tasks'):
            tasks = (
                [
                    {
                        'id': task_id,
                        'batch_id': 'batch-1',
                        'store_id': 'store-a',
                        'status': 'running',
                        'created_at': '2026-12-17T06:44:54+00:00',
                    }
                ]
                if triggered[0]
                else []
            )
            return httpx.Response(200, json=tasks)
        if request.method == 'PUT':
            body = json.loads(request.content or b'{}')
            return httpx.Response(
                200, json={'ai_profile_id': body.get('ai_profile_id')}
            )
        if request.method == 'POST' and request.url.path.endswith('/trigger'):
            triggered[0] = True
            return httpx.Response(200, json={'ok': True})
        return httpx.Response(404, json={'detail': 'no such route'})

    return httpx.MockTransport(handler)


def test_trigger_catalog_sync_fails_on_the_budget_and_registers_tasks(
    monkeypatch,
):
    task_id = str(uuid.uuid4())
    requests: list[tuple[str, str]] = []
    client = httpx.Client(transport=_sync_api(task_id, requests))
    clock = _Clock()
    monkeypatch.setattr(case_budget, 'time', clock)
    monkeypatch.setattr(catalog_sync_mod, 'time', clock)
    case = case_budget.begin(
        'tests/e2e/test_knowledge_mixed_notes_e2e.py::test_tidy',
        budget_s=5.0,
    )
    # Case.started's default factory bound the original monotonic at
    # class definition; align the fake clock with it so elapsed() and
    # wait_deadline() share one timeline.
    clock.now = case.started
    with pytest.raises(case_budget.E2EBudgetExceeded) as exc:
        catalog_sync_mod.trigger_catalog_sync(client, {'store-a'}, _FAKE_BASE)
    message = str(exc.value)
    assert 'no case running' not in message
    assert 'test_knowledge_mixed_notes_e2e.py::test_tidy' in message
    assert task_id[:8] in message
    assert 'catalog sync did not complete' in message
    # The fan-out task was attributed to the case for the dump.
    assert task_id in case.task_ids()
    client.close()


# ── per-case budget marker ──────────────────────────────────────────


class _MarkedItem:
    def __init__(self, marker=None):
        self._marker = marker

    def get_closest_marker(self, name):
        return self._marker if name == 'case_budget' else None


def test_budget_for_defaults_to_the_ten_minute_cap():
    assert case_budget.budget_for(_MarkedItem()) == 600.0
    assert case_budget.budget_for(_MarkedItem(SimpleNamespace(args=()))) == (
        600.0
    )
    assert case_budget.budget_for(object()) == 600.0


def test_budget_for_reads_its_case_budget_marker():
    marker = SimpleNamespace(args=(1200.0,), kwargs={})
    assert case_budget.budget_for(_MarkedItem(marker)) == 1200.0
