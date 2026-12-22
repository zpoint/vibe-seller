"""The wrapper's typed browser-start failure behaviour, executed.

The generated wrapper runs for real against a stub curl that answers
the start API with typed 500 bodies, pinning the C2 contract at the
layer the agent actually reads:

- a TERMINAL code prints the typed line (code + hint + "report this
  to the user") and exits 1 — never a bare ``HTTP 500``;
- a TRANSIENT code is retried exactly ONCE, then reported typed;
- busy (503) is re-POSTed, at most three attempts in all;
- the LAST attempt carries ``X-Vibe-Start-Final: 1`` (the server ends
  the task on a failure there, busy and transient included);
- even a body with NO code (the server never answered) prints a typed
  line — the agent never reads a bare ``HTTP 500``;
- the start POST names the task it serves (``X-Vibe-Task``) so the
  server can end that task.
"""

import json
import os
from pathlib import Path
import re
import subprocess
from unittest import mock

import pytest

from app.browser import wrapper_start as wrapper_start_mod
from app.browser.manager import write_browser_use_wrapper

pytestmark = pytest.mark.unit

_CURL_STUB = '''#!/usr/bin/env python3
"""curl stand-in: records argv, answers /browser/start from a queue.

A queued ``''`` means "connection refused" (exit 7, no output); any
other entry is ``<body>\\n<http code>`` — printed exactly like
``curl -s -w '\\n%{http_code}'`` (body, then the code, exit 0: an HTTP
error is not a curl error). A 2xx start marks the store's CDP proxy
healthy, so the post-start health checks pass from then on.
"""
import json
import os
import sys

argv = sys.argv[1:]
log = os.environ.get('CURL_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as fh:
        fh.write(' '.join(argv) + '\\n')
url = ' '.join(argv)
if 'browser/start' in url:
    with open(os.environ['CURL_STATE'], encoding='utf-8') as fh:
        state = json.load(fh)
    i = state['i']
    state['i'] = i + 1
    resp = state['responses'][i] if i < len(state['responses']) else ''
    if resp == '':
        sys.exit(7)
    body, code = resp.rsplit('\\n', 1)
    if 200 <= int(code) < 300:
        state['healthy'] = True
    with open(os.environ['CURL_STATE'], 'w', encoding='utf-8') as fh:
        json.dump(state, fh)
    # What ``curl -s -w '\\n%{http_code}'`` writes: body, newline, code.
    print(body + '\\n' + code)
    sys.exit(0)
if '/vibe/instance' in url:
    # The C1 ownership probe: serve the wrapper's baked instance id
    # once the store is healthy (same contract as the real mux).
    with open(os.environ['CURL_STATE'], encoding='utf-8') as fh:
        state = json.load(fh)
    if state.get('healthy'):
        print('"instance_id":"test-instance"')
    sys.exit(0 if state.get('healthy') else 1)
if '/json/version' in url:
    # Healthy only after a successful start (2xx) answered earlier.
    with open(os.environ['CURL_STATE'], encoding='utf-8') as fh:
        state = json.load(fh)
    sys.exit(0 if state.get('healthy') else 1)
sys.exit(0)
'''


def _stub_real_bu(tmp_path: Path) -> str:
    stub = tmp_path / 'fake_bu.sh'
    stub.write_text(
        '#!/usr/bin/env bash\necho WRAP_EXEC_OK\n', encoding='utf-8'
    )
    stub.chmod(0o755)
    return str(stub)


def _generate(
    tmp_path: Path,
    responses: list[str],
) -> tuple[Path, dict]:
    """Wrapper + its env; curl stubbed to ``responses`` per start POST.

    The pre-start health probe fails (so the auto-start arm runs) and
    turns healthy once a 2xx start response has been answered — the
    stub tracks that in its state file.
    """
    bin_dir = tmp_path / 'bin'
    with (
        mock.patch('app.browser.wrapper._BIN_DIR', bin_dir),
        mock.patch.object(
            wrapper_start_mod, 'START_TRANSIENT_RETRY_SLEEP_S', '0.01'
        ),
    ):
        write_browser_use_wrapper(
            'test-store',
            'yuehulian',
            9222,
            store_id='s1',
            slug='test-store',
            instance_id='test-instance',
        )
    wrapper = bin_dir / 'test-store' / 'browser-use'
    content = wrapper.read_text(encoding='utf-8')
    content = re.sub(
        r'REAL_BU="[^"]*"', f'REAL_BU="{_stub_real_bu(tmp_path)}"', content
    )
    stub = tmp_path / 'curl-stub'
    stub.write_text(_CURL_STUB, encoding='utf-8')
    stub.chmod(0o755)
    content = content.replace('curl ', f'"{stub}" ')
    wrapper.write_text(content, encoding='utf-8')
    state = tmp_path / 'curl-state.json'
    state.write_text(
        json.dumps({'i': 0, 'responses': responses, 'healthy': False}),
        encoding='utf-8',
    )
    log = tmp_path / 'curl-calls.log'
    env = {k: v for k, v in os.environ.items() if k != 'VIBE_TASK_ID'}
    env['VIBE_TASK_ID'] = '0123456789abcdef'
    env['CURL_STATE'] = str(state)
    env['CURL_LOG'] = str(log)
    return wrapper, env


def _run(wrapper: Path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(wrapper)],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        input='',
        encoding='utf-8',
    )


def _typed_500(code: str, hint: str = 'Switch the kernel to Chrome.') -> str:
    body = json.dumps({
        'detail': {
            'code': code,
            'message': f'{code} happened',
            'hint': hint,
        }
    })
    return f'{body}\n500'


def _start_calls(log: Path) -> list[str]:
    if not log.exists():
        return []
    return [
        line
        for line in log.read_text(encoding='utf-8').splitlines()
        if '/start' in line
    ]


class TestTerminalStartFailure:
    def test_typed_line_hint_and_report_instruction(self, tmp_path):
        wrapper, env = _generate(tmp_path, [_typed_500('UNSUPPORTED_KERNEL')])
        result = _run(wrapper, env)
        assert result.returncode == 1
        # The typed line: the CODE, never a bare HTTP 500.
        assert 'ERROR: [UNSUPPORTED_KERNEL]' in result.stderr
        assert 'HTTP 500' not in result.stderr
        # The plain-language hint from the taxonomy.
        assert 'Switch the kernel to Chrome.' in result.stderr
        # And the stop instruction (incident 97db66d2).
        assert 'Report this' in result.stderr
        assert 'do NOT' in result.stderr

    def test_start_post_names_the_task(self, tmp_path):
        wrapper, env = _generate(tmp_path, [_typed_500('LOGIN_REQUIRED')])
        result = _run(wrapper, env)
        assert result.returncode == 1
        calls = _start_calls(Path(env['CURL_LOG']))
        assert len(calls) == 1
        assert 'X-Vibe-Task: 0123456789abcdef' in calls[0]

    @pytest.mark.parametrize(
        'code',
        [
            'STORE_UNAVAILABLE',
            'STORE_NOT_FOUND',
            'PLAN_REQUIRED',
            'API_NOT_ENABLED',
            'ACCOUNT_MISMATCH',
            'LOGIN_REQUIRED',
            'NEEDS_HUMAN_LOGIN',
            'BROWSER_START_FAILED',
        ],
    )
    def test_every_terminal_code_prints_typed(self, tmp_path, code):
        wrapper, env = _generate(tmp_path, [_typed_500(code)])
        result = _run(wrapper, env)
        assert result.returncode == 1, code
        assert f'ERROR: [{code}]' in result.stderr, code


class TestTransientStartFailure:
    def test_retried_exactly_once_then_typed(self, tmp_path):
        wrapper, env = _generate(
            tmp_path,
            [
                _typed_500('CLIENT_NOT_RUNNING', 'Start the client.'),
                _typed_500('CLIENT_NOT_RUNNING', 'Start the client.'),
            ],
        )
        result = _run(wrapper, env)
        assert result.returncode == 1
        # Exactly two POSTs: the failed start and the ONE retry.
        assert len(_start_calls(Path(env['CURL_LOG']))) == 2
        assert 'retrying once' in result.stderr
        assert 'ERROR: [CLIENT_NOT_RUNNING]' in result.stderr
        assert 'Start the client.' in result.stderr
        # The second transient failure is the final attempt: the
        # server ends the task, and the line tells the agent to report
        # rather than investigate.
        assert 'Report this' in result.stderr

    def test_transient_then_success_reaches_browser_use(self, tmp_path):
        wrapper, env = _generate(
            tmp_path,
            [_typed_500('CDP_UNREACHABLE'), '{"ok": true}\n200'],
        )
        result = _run(wrapper, env)
        # The retry succeeded, the CDP health check passed and the
        # wrapper reached the real browser-use stub.
        assert result.returncode == 0, result.stderr
        assert 'WRAP_EXEC_OK' in result.stdout
        assert len(_start_calls(Path(env['CURL_LOG']))) == 2


class TestFinalAttemptHeader:
    def test_first_attempt_is_not_final_retry_is(self, tmp_path):
        wrapper, env = _generate(
            tmp_path,
            [
                _typed_500('CLIENT_NOT_RUNNING'),
                _typed_500('CLIENT_NOT_RUNNING'),
            ],
        )
        _run(wrapper, env)
        calls = _start_calls(Path(env['CURL_LOG']))
        assert len(calls) == 2
        assert 'X-Vibe-Start-Final: 0' in calls[0]
        assert 'X-Vibe-Start-Final: 1' in calls[1]

    def test_busy_is_retried_and_the_third_attempt_is_final(self, tmp_path):
        busy = 'Ziniao is starting\n503'
        wrapper, env = _generate(tmp_path, [busy, busy, busy])
        result = _run(wrapper, env)
        assert result.returncode == 1
        calls = _start_calls(Path(env['CURL_LOG']))
        assert len(calls) == 3
        assert ['X-Vibe-Start-Final: 1' in c for c in calls] == [
            False,
            False,
            True,
        ]
        assert 'ERROR: [' in result.stderr
        assert 'HTTP 503' not in result.stderr

    def test_terminal_code_is_one_attempt(self, tmp_path):
        wrapper, env = _generate(tmp_path, [_typed_500('NEEDS_HUMAN_LOGIN')])
        result = _run(wrapper, env)
        assert result.returncode == 1
        assert len(_start_calls(Path(env['CURL_LOG']))) == 1
        assert 'ERROR: [NEEDS_HUMAN_LOGIN]' in result.stderr


class TestNoAnswer:
    """The start call got no answer at all (HTTP 000): the wrapper
    reports it through the same start route so the server ends the
    task typed, and prints the typed line."""

    def test_reports_no_answer_through_the_start_route(self, tmp_path):
        wrapper, env = _generate(
            tmp_path,
            ['', _typed_500('BROWSER_START_FAILED', 'Restart Vibe Seller.')],
        )
        result = _run(wrapper, env)
        assert result.returncode == 1
        calls = _start_calls(Path(env['CURL_LOG']))
        assert len(calls) == 2
        assert 'X-Vibe-Start-No-Answer' not in calls[0]
        assert 'X-Vibe-Start-No-Answer: 1' in calls[1]
        assert 'X-Vibe-Task: 0123456789abcdef' in calls[1]
        assert 'ERROR: [BROWSER_START_FAILED]' in result.stderr
        assert 'Report this' in result.stderr

    def test_an_answered_failure_sends_no_report(self, tmp_path):
        wrapper, env = _generate(tmp_path, [_typed_500('STORE_NOT_FOUND')])
        _run(wrapper, env)
        calls = _start_calls(Path(env['CURL_LOG']))
        assert len(calls) == 1
        assert 'X-Vibe-Start-No-Answer' not in calls[0]


class TestNoCodeBodyIsStillTyped:
    """A body without a code (the server never typed it — a refused or
    timed-out call) still prints a typed line and the stop
    instruction: the agent never reads a bare ``HTTP 500``."""

    def test_plain_body_prints_a_typed_line(self, tmp_path):
        wrapper, env = _generate(
            tmp_path, ['Ziniao could not be launched\n500']
        )
        result = _run(wrapper, env)
        assert result.returncode == 1
        assert 'ERROR: [BROWSER_START_FAILED]' in result.stderr
        assert 'Ziniao could not be launched' in result.stderr
        assert 'HTTP 500' not in result.stderr
        assert 'Report this' in result.stderr

    def test_refused_connection_prints_a_typed_line(self, tmp_path):
        wrapper, env = _generate(tmp_path, [''])
        result = _run(wrapper, env)
        assert result.returncode == 1
        assert 'ERROR: [BROWSER_START_FAILED]' in result.stderr
        assert 'Report this' in result.stderr


class TestStartCallBudget:
    """The start call waits long enough for the route's own answer."""

    def test_curl_outlasts_the_routes_worst_case(self):
        # The route answers within its wait budget plus one bounded
        # launch; a curl that gives up first turns a real answer into
        # HTTP 000. Ziniao's WebDriver guide asks for >= 120 s.
        from app.env_options import Options  # noqa: PLC0415

        worst = float(Options.BROWSER_LOCK_WAIT_S.default) + float(
            Options.BROWSER_START_TIMEOUT_S.default
        )
        budget = wrapper_start_mod.START_CALL_MAX_TIME_S
        assert budget > worst
        assert budget >= 120

    def test_the_start_post_carries_that_budget(self, tmp_path):
        wrapper, env = _generate(tmp_path, [_typed_500('STORE_NOT_FOUND')])
        _run(wrapper, env)
        (call,) = _start_calls(Path(env['CURL_LOG']))
        budget = wrapper_start_mod.START_CALL_MAX_TIME_S
        assert f'--max-time {budget} ' in call
