"""The wrapper's typed browser-start failure behaviour, executed.

The generated wrapper runs for real against a stub curl that answers
the start API from a queue, pinning the contract at the layer the
agent actually reads:

- the whole start phase of one invocation fits ONE budget under the
  agent's 120 s Bash ceiling: each POST's ``--max-time`` is what is
  left of it (and names it in ``X-Vibe-Start-Budget``);
- a typed failure prints the typed line (code + hint + "report this to
  the user") and exits 1 — never a bare ``HTTP 500``;
- busy (503) / no answer (HTTP 000) are re-POSTed inside the budget, a
  TRANSIENT code is retried ONCE;
- a phase that ends still busy / transient / unanswered says "run the
  same command once more" and does NOT report anything; the SECOND
  such phase in a row reports it (``X-Vibe-Start-Gave-Up``) and prints
  the typed line; a success resets the count;
- the start POST names the task it serves (``X-Vibe-Task``).
"""

import json
import os
from pathlib import Path
import re
import subprocess
import time
from unittest import mock

import pytest

from app.browser import wrapper_start as wrapper_start_mod
from app.browser.manager import write_browser_use_wrapper
from app.browser.ziniao import ZINIAO_START_BROWSER_TIMEOUT_S

pytestmark = pytest.mark.unit

_CURL_STUB = '''#!/usr/bin/env python3
"""curl stand-in: records argv, answers /browser/start from a queue.

A queued ``''`` means "no answer" (exit 7, no output); any other entry
is ``<body>\\n<http code>`` — printed exactly like
``curl -s -w '\\n%{http_code}'`` (body, then the code, exit 0: an HTTP
error is not a curl error). Past the queue the LAST entry repeats when
``repeat`` is set (else: no answer). A ``hang`` entry sleeps for the
call's ``--max-time`` (at most ``CURL_HANG_CAP``) and gives up like
curl (exit 28). A 2xx start
marks the store's CDP proxy healthy, so the health checks pass from
then on.
"""
import json
import os
import sys
import time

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
    queue = state['responses']
    if i < len(queue):
        resp = queue[i]
    elif state.get('repeat') and queue:
        resp = queue[-1]
    else:
        resp = ''
    if resp not in ('', 'hang'):
        code = resp.rsplit('\\n', 1)[1]
        if 200 <= int(code) < 300:
            state['healthy'] = True
    with open(os.environ['CURL_STATE'], 'w', encoding='utf-8') as fh:
        json.dump(state, fh)
    if resp == 'hang':
        wait = float(argv[argv.index('--max-time') + 1])
        time.sleep(min(wait, float(os.environ.get('CURL_HANG_CAP', wait))))
        sys.exit(28)
    if resp == '':
        sys.exit(7)
    # What ``curl -s -w '\\n%{http_code}'`` writes: body, newline, code.
    print(resp)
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

BUSY = 'Ziniao is starting\n503'
OK = '{"ok": true}\n200'


def _stub_real_bu(tmp_path: Path) -> str:
    stub = tmp_path / 'fake_bu.sh'
    stub.write_text(
        '#!/usr/bin/env bash\necho WRAP_EXEC_OK\n', encoding='utf-8'
    )
    stub.chmod(0o755)
    return str(stub)


#: A POST window with room for the re-POSTs a test expects. The default
#: window (``phase_s - reserve_s`` = 2 s) equals the retry floor
#: (``START_MIN_CALL_S`` + the pause, rounded up = 2 s), and the
#: wrapper counts whole seconds (bash ``SECONDS``): a retry fits only
#: while the clock has not ticked since the phase began, which a slow
#: runner misses. A test that expects re-POSTs to happen inside the
#: budget gets a budget they fit in; the run still ends at the 2xx.
ROOMY_PHASE_S = 40


def _generate(
    tmp_path: Path,
    responses: list[str],
    *,
    repeat: bool = False,
    phase_s: int = 12,
    reserve_s: int = 10,
) -> tuple[Path, dict]:
    """Wrapper + its env; curl stubbed to ``responses`` per start POST.

    The pre-start health probe fails (so the auto-start arm runs) and
    turns healthy once a 2xx start response has been answered — the
    stub tracks that in its state file. The phase budget is shrunk
    (``phase_s - reserve_s`` seconds of POSTs) so a busy store runs
    out of it quickly; the runtime dir (the start-failure count) is
    this test's own.
    """
    bin_dir = tmp_path / 'bin'
    runtime = tmp_path / 'runtime'
    with (
        mock.patch('app.browser.wrapper._BIN_DIR', bin_dir),
        mock.patch('app.browser.wrapper.BH_RUNTIME_DIR', runtime),
        mock.patch.object(wrapper_start_mod, 'START_RETRY_SLEEP_S', '0.01'),
        mock.patch.object(wrapper_start_mod, 'START_PHASE_BUDGET_S', phase_s),
        mock.patch.object(wrapper_start_mod, 'START_TAIL_RESERVE_S', reserve_s),
        mock.patch.object(wrapper_start_mod, 'START_MIN_CALL_S', 1),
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
    log = tmp_path / 'curl-calls.log'
    env = {k: v for k, v in os.environ.items() if k != 'VIBE_TASK_ID'}
    env['VIBE_TASK_ID'] = '0123456789abcdef'
    env['CURL_STATE'] = str(tmp_path / 'curl-state.json')
    env['CURL_LOG'] = str(log)
    env['RUNTIME'] = str(runtime)
    _queue(env, responses, repeat=repeat)
    return wrapper, env


def _queue(env: dict, responses: list[str], *, repeat: bool = False):
    """(Re)load the stub's answers for the next invocation; the store
    is unhealthy again, and the call log starts over."""
    Path(env['CURL_STATE']).write_text(
        json.dumps({
            'i': 0,
            'responses': responses,
            'repeat': repeat,
            'healthy': False,
        }),
        encoding='utf-8',
    )
    Path(env['CURL_LOG']).unlink(missing_ok=True)


def _run(wrapper: Path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(wrapper)],
        capture_output=True,
        text=True,
        timeout=60,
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


def _fail_counts(env: dict) -> list[str]:
    runtime = Path(env['RUNTIME'])
    return [
        p.read_text(encoding='utf-8')
        for p in sorted(runtime.glob('start-fail-*.n'))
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

    def test_terminal_code_is_one_attempt_and_no_retry_line(self, tmp_path):
        wrapper, env = _generate(tmp_path, [_typed_500('NEEDS_HUMAN_LOGIN')])
        result = _run(wrapper, env)
        assert result.returncode == 1
        assert len(_start_calls(Path(env['CURL_LOG']))) == 1
        assert 'ERROR: [NEEDS_HUMAN_LOGIN]' in result.stderr
        assert 'NOT READY YET' not in result.stderr


class TestStartPhaseBudget:
    """One invocation's start phase stays under the agent's 120 s Bash
    ceiling, whatever the server does."""

    def test_budget_fits_under_the_bash_ceiling(self):
        phase = wrapper_start_mod.START_PHASE_BUDGET_S
        assert phase < 120
        # What follows the POSTs — the ownership probe (two 2 s curls)
        # and the report call — fits in the reserve.
        assert (
            2 * 2 + wrapper_start_mod.START_REPORT_MAX_TIME_S
            <= wrapper_start_mod.START_TAIL_RESERVE_S
        )
        # One Ziniao startBrowser call fits inside one phase.
        assert ZINIAO_START_BROWSER_TIMEOUT_S == 100
        assert ZINIAO_START_BROWSER_TIMEOUT_S < phase

    def test_max_time_is_what_is_left_and_shrinks(self, tmp_path):
        # Each answer takes ~1 s; the POST window is 4 s.
        wrapper, env = _generate(
            tmp_path, ['hang'], repeat=True, phase_s=14, reserve_s=10
        )
        env['CURL_HANG_CAP'] = '1'
        result = _run(wrapper, env)
        assert result.returncode == 1
        calls = _start_calls(Path(env['CURL_LOG']))
        budgets = [
            int(re.search(r'--max-time (\d+)', c).group(1)) for c in calls
        ]
        assert budgets, result.stderr
        assert budgets[0] <= 4
        assert budgets == sorted(budgets, reverse=True)
        assert budgets[-1] < budgets[0]
        # The server is told each call's wait, to cap its own.
        for call, budget in zip(calls, budgets, strict=True):
            assert f'X-Vibe-Start-Budget: {budget} ' in call

    def test_a_server_that_never_answers_still_ends_in_budget(self, tmp_path):
        wrapper, env = _generate(
            tmp_path, ['hang'], repeat=True, phase_s=6, reserve_s=2
        )
        t0 = time.monotonic()
        result = _run(wrapper, env)
        elapsed = time.monotonic() - t0
        assert result.returncode == 1
        assert 'NOT READY YET' in result.stderr
        # The phase budget, plus the integer-second clock's slack.
        assert elapsed < 6 + 2, elapsed


class TestFirstFailureAsksForOneMoreRun:
    """A phase that ends still busy / transient / unanswered does not
    end the task: the agent is told to run the same command once more,
    and nothing is reported to the server."""

    @pytest.mark.parametrize(
        ('responses', 'last'),
        [
            ([BUSY], 'BROWSER_BUSY'),
            (['hang'], 'BROWSER_START_FAILED'),
            (
                [_typed_500('CLIENT_NOT_RUNNING')] * 2,
                'CLIENT_NOT_RUNNING',
            ),
        ],
        ids=['busy', 'no-answer', 'transient'],
    )
    def test_retry_line_no_report(self, tmp_path, responses, last):
        wrapper, env = _generate(tmp_path, responses, repeat=True)
        result = _run(wrapper, env)
        assert result.returncode == 1
        assert f'BROWSER NOT READY YET [{last}]' in result.stderr
        assert 'Run the' in result.stderr
        assert 'same command once more' in result.stderr
        # Not the end-of-task line, and the server is told nothing.
        assert 'ERROR: [' not in result.stderr
        assert 'Report this' not in result.stderr
        calls = _start_calls(Path(env['CURL_LOG']))
        assert calls
        assert not any('X-Vibe-Start-Gave-Up' in c for c in calls)
        assert _fail_counts(env) == ['1']

    def test_transient_is_retried_once_per_phase(self, tmp_path):
        wrapper, env = _generate(
            tmp_path,
            [_typed_500('CDP_UNREACHABLE')],
            repeat=True,
            phase_s=ROOMY_PHASE_S,
        )
        result = _run(wrapper, env)
        assert 'retrying once' in result.stderr
        assert len(_start_calls(Path(env['CURL_LOG']))) == 2

    def test_busy_is_re_posted_inside_the_budget(self, tmp_path):
        wrapper, env = _generate(
            tmp_path, [BUSY, BUSY, OK], phase_s=ROOMY_PHASE_S
        )
        result = _run(wrapper, env)
        assert result.returncode == 0, result.stderr
        assert 'WRAP_EXEC_OK' in result.stdout
        assert len(_start_calls(Path(env['CURL_LOG']))) == 3


class TestRefusedConnectionFailsAtOnce:
    """No server listening (connection refused, curl exit 7) cannot
    recover by waiting: the first call prints the typed ERROR line at
    once — no re-POSTs, no "not ready yet", no retry count."""

    def test_refused_is_typed_error_on_the_first_call(self, tmp_path):
        wrapper, env = _generate(tmp_path, [''], repeat=True)
        started = time.monotonic()
        result = _run(wrapper, env)
        assert result.returncode == 1
        assert 'ERROR: [BROWSER_START_FAILED]' in result.stderr
        assert 'did not accept the connection' in result.stderr
        assert 'NOT READY YET' not in result.stderr
        assert len(_start_calls(Path(env['CURL_LOG']))) == 1
        assert _fail_counts(env) == []
        assert time.monotonic() - started < 10


class TestSecondFailureInARowEndsTheTask:
    @pytest.mark.parametrize(
        ('responses', 'last'),
        [
            ([BUSY], 'BROWSER_BUSY'),
            (['hang'], 'BROWSER_START_FAILED'),
            ([_typed_500('CLIENT_NOT_RUNNING')], 'CLIENT_NOT_RUNNING'),
        ],
        ids=['busy', 'no-answer', 'transient'],
    )
    def test_second_phase_reports_and_prints_typed(
        self, tmp_path, responses, last
    ):
        wrapper, env = _generate(tmp_path, responses, repeat=True)
        first = _run(wrapper, env)
        assert 'NOT READY YET' in first.stderr

        _queue(env, responses, repeat=True)
        second = _run(wrapper, env)
        assert second.returncode == 1
        calls = _start_calls(Path(env['CURL_LOG']))
        # The report is the LAST call, names the task and the last code.
        assert f'X-Vibe-Start-Gave-Up: {last}' in calls[-1]
        assert 'X-Vibe-Task: 0123456789abcdef' in calls[-1]
        assert not any('X-Vibe-Start-Gave-Up' in c for c in calls[:-1])
        assert f'ERROR: [{last}]' in second.stderr
        assert 'Report this' in second.stderr
        assert 'NOT READY YET' not in second.stderr
        # The count starts over for whatever comes next.
        assert _fail_counts(env) == []

    def test_a_success_resets_the_count(self, tmp_path):
        wrapper, env = _generate(tmp_path, [BUSY], repeat=True)
        assert 'NOT READY YET' in _run(wrapper, env).stderr
        assert _fail_counts(env) == ['1']

        _queue(env, [OK])
        ok = _run(wrapper, env)
        assert ok.returncode == 0, ok.stderr
        assert 'WRAP_EXEC_OK' in ok.stdout
        assert _fail_counts(env) == []

        # So the next busy phase is a FIRST one again: no report.
        _queue(env, [BUSY], repeat=True)
        again = _run(wrapper, env)
        assert 'NOT READY YET' in again.stderr
        calls = _start_calls(Path(env['CURL_LOG']))
        assert not any('X-Vibe-Start-Gave-Up' in c for c in calls)


class TestNoCodeBodyIsStillTyped:
    """A body without a code still prints a typed line and the stop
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
