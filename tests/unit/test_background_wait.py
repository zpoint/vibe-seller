"""No long foreground ``sleep`` while background work is pending.

Pins ``app/ai/background_wait.py`` and its wiring into the live Bash
PreToolUse hook (``claude_backend_hooks._handle_hook_callback``).
"""

import asyncio
import importlib
from unittest.mock import AsyncMock

import pytest

import app.ai.background_wait as bw
from app.ai.background_wait import (
    HEARTBEAT_TIMEOUT_MS,
    WAIT_FOR_BACKGROUND,
    bash_timeout_deny,
    check_blocking_sleep,
)
from app.ai.claude_backend import AgentSession
from app.ai.claude_backend_utils import AUTO_APPROVE_CALLBACK
from app.ai.profiles import (
    DEFAULT_STREAM_IDLE_TIMEOUT_MS,
    effective_stream_idle_timeout_ms,
)
from app.env_options import Options
from app.scheduler import stall_reaper

pytestmark = pytest.mark.unit

PENDING = 'research-agent'


@pytest.mark.parametrize(
    'cmd',
    [
        'sleep 200; ls report.md',
        'sleep 121',
        'sleep 3m',
        'sleep 0.5h',
    ],
)
def test_long_sleep_denied_while_work_pending(cmd):
    deny = check_blocking_sleep(cmd, PENDING)
    assert deny is not None
    assert WAIT_FOR_BACKGROUND in deny and PENDING in deny


@pytest.mark.parametrize(
    'cmd',
    [
        'sleep 20',  # a short poll between page checks
        'sleep 60',  # a wait at the cadence, not an unbounded sleep
        'sleep 115',
        'sleep 2m',  # exactly the cadence: a delay up to it is by design
        'echo "sleep 300"',  # not in command position
        'grep sleep notes.md',
        'until test -f x; do sleep 5; done',
    ],
)
def test_short_or_quoted_sleep_allowed(cmd):
    assert check_blocking_sleep(cmd, PENDING) is None


def test_long_sleep_allowed_with_nothing_pending():
    assert check_blocking_sleep('sleep 300', '') is None
    assert check_blocking_sleep('sleep 300', None) is None


def _bash_hook(command, pending, background=False):
    """Run one Bash call through the live PreToolUse hook."""
    s = AgentSession(task_id='test-task', prompt='test', mode='auto')
    s._async_agents = dict(pending)
    sent = []
    s._send_hook_response = AsyncMock(
        side_effect=lambda rid, out: sent.append(out)
    )
    tool_input = {'command': command}
    if background:
        tool_input['run_in_background'] = True
    request = {
        'callback_id': AUTO_APPROVE_CALLBACK,
        'input': {'tool_name': 'Bash', 'tool_input': tool_input},
    }
    asyncio.run(s._handle_hook_callback('req-1', request))
    return sent[0].get('hookSpecificOutput', {})


def test_hook_denies_foreground_sleep_while_a_subagent_runs():
    out = _bash_hook('sleep 200; ls report.md', {'tu1': 'agent-a'})
    assert out.get('permissionDecision') == 'deny'
    assert WAIT_FOR_BACKGROUND in out['permissionDecisionReason']
    assert 'agent-a' in out['permissionDecisionReason']


def test_hook_lets_a_backgrounded_sleep_through():
    out = _bash_hook('sleep 200', {'tu1': 'agent-a'}, background=True)
    assert out.get('permissionDecision') != 'deny'


def test_hook_lets_sleep_through_once_nothing_is_pending():
    out = _bash_hook('sleep 200', {})
    assert out.get('permissionDecision') != 'deny'


def test_wait_rule_states_cadence_and_judgement_not_a_tool():
    """The wait rule names the cadence and the judgement, never a tool.

    Pins the shipped text the Bash deny and the Stop gate hand every
    agent: it renders the configured cadence, tells the agent to judge
    real progress from evidence, and neither names a mechanism (the
    agent picks whatever its runtime offers) nor advises short-step
    checks — that advice was the polling this rule exists to prevent
    (measured on real runs: a per-minute model call for the whole
    duration of a background job). Prompt-snapshot precedent: shipped
    guidance text is product behaviour.
    """
    assert str(HEARTBEAT_TIMEOUT_MS // 1000) in WAIT_FOR_BACKGROUND
    assert 'never spend a model call every few seconds' in WAIT_FOR_BACKGROUND
    assert 'its return IS the wait' in WAIT_FOR_BACKGROUND
    assert 'short steps' not in WAIT_FOR_BACKGROUND
    assert 'TaskOutput' not in WAIT_FOR_BACKGROUND
    assert 'run_in_background' not in WAIT_FOR_BACKGROUND


def test_heartbeat_default_and_test_override(monkeypatch):
    """Production cap 2 minutes; ``VIBE_BG_WAIT_HEARTBEAT_MS`` shrinks it
    for a test server (timing only — the rule text follows the value)."""
    assert bw.HEARTBEAT_TIMEOUT_MS == 120000
    monkeypatch.setenv('VIBE_BG_WAIT_HEARTBEAT_MS', '45000')
    reloaded = importlib.reload(bw)
    try:
        assert reloaded.HEARTBEAT_TIMEOUT_MS == 45000
        assert str(45000 // 1000) in reloaded.WAIT_FOR_BACKGROUND
    finally:
        monkeypatch.delenv('VIBE_BG_WAIT_HEARTBEAT_MS')
        importlib.reload(bw)


def test_heartbeat_stays_under_every_silence_bound():
    """Production invariant: the heartbeat must never outlive a bound
    that would reap a parked-but-healthy session.

    The bounds, in firing order for a session parked on a bounded
    background wait:

    1. the CLI stream-idle watchdog — ``CLAUDE_STREAM_IDLE_TIMEOUT_MS``
       as ``ensure_stream_liveness_env`` defaults it (420s);
    2. the quiescence watchdog's hard idle — ``VIBE_TURN_HARD_IDLE_S``
       (600s of total stream silence closes stdin,
       ``claude_backend_turns._maybe_close_idle_turn``);
    3. the stall reaper's silence bound — the watchdog value plus
       ``_RECOVERY_HEADROOM`` (360s) = 780s
       (``scheduler.stall_reaper._stream_silence_bound``).

    Each heartbeat return is stream activity, so the requirement is
    heartbeat + one agent turn < every bound; pinned here with a 2x
    margin on the tightest bound. A regression that raises the
    heartbeat past a bound fails here before it can wedge a real task.
    """
    heartbeat_s = HEARTBEAT_TIMEOUT_MS / 1000
    stream_idle_s = effective_stream_idle_timeout_ms({}) / 1000
    assert stream_idle_s == DEFAULT_STREAM_IDLE_TIMEOUT_MS / 1000
    hard_idle_s = Options.TURN_HARD_IDLE_S.get_float()
    reaper_s = stream_idle_s + stall_reaper._RECOVERY_HEADROOM.total_seconds()

    assert heartbeat_s * 2 <= stream_idle_s, (
        f'heartbeat {heartbeat_s}s x2 exceeds the stream-idle watchdog '
        f'{stream_idle_s}s'
    )
    assert heartbeat_s * 2 <= hard_idle_s, (
        f'heartbeat {heartbeat_s}s x2 exceeds the hard-idle close '
        f'{hard_idle_s}s'
    )
    assert heartbeat_s * 2 <= reaper_s, (
        f'heartbeat {heartbeat_s}s x2 exceeds the stall reaper bound '
        f'{reaper_s}s'
    )


def _timeout_hook(
    command, pending, timeout=None, background=False, already_refused=False
):
    """Run one Bash call through the deny guard directly."""
    s = AgentSession(task_id='test-task', prompt='test', mode='auto')
    s._async_agents = dict(pending)
    tool_input = {'command': command}
    if timeout is not None:
        tool_input['timeout'] = timeout
    if background:
        tool_input['run_in_background'] = True
    return bash_timeout_deny(tool_input, s._async_agents, already_refused)


def test_over_cadence_foreground_timeout_refused_once_while_bg_pending():
    """The declared bound is the ONLY thing judged — never the command."""
    deny = _timeout_hook(
        'python3 build_step.py', {'tu1': 'agent-a'}, timeout=360000
    )
    assert deny is not None
    label, reason = deny
    assert label == 'wait-cadence'
    assert '360000' in reason and WAIT_FOR_BACKGROUND in reason
    # One round: the same call shape passes after the first refusal.
    assert (
        _timeout_hook(
            'python3 build_step.py',
            {'tu1': 'agent-a'},
            timeout=360000,
            already_refused=True,
        )
        is None
    )


def test_cadence_or_default_bound_allowed_while_bg_pending():
    """At most the cadence passes; an absent timeout means the CLI's
    own default, which sits exactly at the production cadence."""
    assert _timeout_hook('x', {'tu1': 'a'}, timeout=120000) is None
    assert _timeout_hook('x', {'tu1': 'a'}, timeout=45000) is None
    assert _timeout_hook('x', {'tu1': 'a'}) is None  # absent = default


def test_over_cadence_timeout_allowed_without_bg_work_or_in_background():
    assert _timeout_hook('x', {}, timeout=360000) is None
    assert (
        _timeout_hook('x', {'tu1': 'a'}, timeout=360000, background=True)
        is None
    )
