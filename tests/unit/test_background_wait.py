"""No long foreground ``sleep`` while background work is pending.

Pins ``app/ai/background_wait.py`` and its wiring into the live Bash
PreToolUse hook (``claude_backend_hooks._handle_hook_callback``).
"""

import asyncio
import importlib
import subprocess
import time
from unittest.mock import AsyncMock, patch

import pytest

import app.ai.background_wait as bw
from app.ai.background_wait import (
    DEFAULT_FOREGROUND_TIMEOUT_MS,
    HEARTBEAT_TIMEOUT_MS,
    WAIT_FOR_BACKGROUND,
    bash_timeout_deny,
    check_blocking_sleep,
    heartbeat_ms,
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


def _timeout_hook(command, pending, timeout=None, background=False, refused=()):
    """Run one Bash call through the deny guard directly."""
    s = AgentSession(task_id='test-task', prompt='test', mode='auto')
    s._async_agents = dict(pending)
    tool_input = {'command': command}
    if timeout is not None:
        tool_input['timeout'] = timeout
    if background:
        tool_input['run_in_background'] = True
    return bash_timeout_deny(tool_input, s._async_agents, set(refused))


def test_over_cadence_foreground_timeout_refused_once_while_bg_pending():
    """The declared bound is the ONLY thing judged — never the command."""
    deny = _timeout_hook(
        'python3 build_step.py', {'tu1': 'agent-a'}, timeout=360000
    )
    assert deny is not None
    label, reason = deny
    assert label == 'wait-cadence'
    assert '360000' in reason and WAIT_FOR_BACKGROUND in reason
    assert 'declared timeout' in reason  # the teaching line
    # One round: resubmitting the SAME command passes.
    assert (
        _timeout_hook(
            'python3 build_step.py',
            {'tu1': 'agent-a'},
            timeout=360000,
            refused=('python3 build_step.py',),
        )
        is None
    )


def test_a_different_over_cadence_call_is_refused_again():
    """The refusal is per call shape, not one per session: a refusal
    spent early must not open the door to a later blocking wait."""
    first = _timeout_hook('tail -f build.log', {}, timeout=600000)
    assert first is not None
    second = _timeout_hook(
        'until grep -q done out.log; do sleep 5; done',
        {},
        timeout=400000,
        refused=('tail -f build.log',),
    )
    assert second is not None and second[0] == 'wait-cadence'


def test_cadence_or_default_bound_allowed_while_bg_pending():
    """At most the cadence passes — and an ABSENT timeout always
    passes: the agent declared no wait, so the CLI's own default is
    not its declared bound."""
    assert _timeout_hook('x', {'tu1': 'a'}, timeout=120000) is None
    assert _timeout_hook('x', {'tu1': 'a'}, timeout=45000) is None
    assert _timeout_hook('x', {'tu1': 'a'}) is None  # absent passes


def test_absent_timeout_passes_at_any_cadence(monkeypatch):
    """A shrunk cadence (test server) never makes the CLI default a
    refusal: the guard judges only the DECLARED bound, so a trivial
    command with no timeout passes even at 45s — the behaviour
    production has at 120s by construction."""
    monkeypatch.setattr(bw, 'HEARTBEAT_TIMEOUT_MS', 45000)
    assert _timeout_hook('cat reconcile.log', {'tu1': 'a'}) is None
    deny = _timeout_hook('x', {'tu1': 'a'}, timeout=46000)
    assert deny is not None and deny[0] == 'wait-cadence'


def test_cli_default_foreground_bound_stays_within_the_cadence():
    """An absent timeout always passes, so the pinned CLI default
    must never exceed the production cadence — a future CLI default
    above 120s would let an undeclared call outlive the heartbeat.
    When this pin breaks, re-examine the CLI contract (do not make
    the guard refuse undeclared calls)."""
    assert bw.HEARTBEAT_TIMEOUT_MS == 120000  # production default
    assert DEFAULT_FOREGROUND_TIMEOUT_MS <= bw.HEARTBEAT_TIMEOUT_MS


def test_over_cadence_timeout_refused_even_with_nothing_pending():
    """Unconditional: inside a foreground call neither the user's
    message nor the system heartbeat can reach the agent, so an
    over-cadence foreground bound is refused wherever it appears."""
    deny = _timeout_hook('x', {}, timeout=360000)
    assert deny is not None and deny[0] == 'wait-cadence'
    assert (
        _timeout_hook('x', {'tu1': 'a'}, timeout=360000, background=True)
        is None
    )
    assert _timeout_hook('x', {}, timeout=360000, refused=('x',)) is None


def test_a_step_within_the_cadence_is_told_to_stay_in_the_foreground():
    """The over-cadence refusal names where a step belongs — foreground
    (no declared timeout, or one no larger than the cadence) for a step
    that ends within it, background only for work that may outlive it —
    so a short step is not pushed into a background wait. The wait rule
    says ending the turn is a wait that needs nothing from the user."""
    deny = _timeout_hook(
        'curl -s --max-time 120 http://127.0.0.1/sales/collect',
        {},
        timeout=130000,
    )
    assert deny is not None and deny[0] == 'wait-cadence'
    _, reason = deny
    assert (
        'runs in the foreground with no declared timeout, or one no '
        'larger than 120000ms' in reason
    )
    assert 'Only work that may outlive the cadence goes to the background' in (
        reason
    )
    assert 'it needs nothing from the user' in WAIT_FOR_BACKGROUND


class TestParkedHeartbeat:
    """The system heartbeat: one wake per cadence while parked with
    tracked open work, never during a question wait, never for a
    session that isn't parked."""

    def _session(self):
        s = AgentSession(task_id='test-task', prompt='test', mode='auto')
        s._async_agents = {'tu1': 'shell x'}
        s._parked_with_open_work = True
        return s

    def _tick(self, s, idle_s):
        async def _run():
            s._last_activity_at = time.monotonic() - idle_s
            await s._maybe_close_idle_turn()

        asyncio.run(_run())

    def test_fires_only_when_parked_with_pending_work(self):
        s = self._session()
        sent = []

        async def _mock(msg):
            sent.append(msg)

        with patch.object(s, 'send_user_message', _mock):
            self._tick(s, heartbeat_ms() / 1000 + 1)
        assert len(sent) == 1 and 'still running' in sent[0]

        # Not parked → silence (a live turn has its own wakes).
        s2 = AgentSession(task_id='t2', prompt='t', mode='auto')
        s2._async_agents = {'tu1': 'shell x'}
        with patch.object(s2, 'send_user_message', _mock):
            self._tick(s2, heartbeat_ms() / 1000 + 1)
        assert len(sent) == 1

        # Parked but no pending work → silence.
        s3 = self._session()
        s3._async_agents = {}
        with patch.object(s3, 'send_user_message', _mock):
            self._tick(s3, heartbeat_ms() / 1000 + 1)
        assert len(sent) == 1

    def test_a_question_wait_is_never_poked(self):
        s = self._session()
        s._pending_questions = {'q1': {'question': 'which?'}}
        sent = []

        async def _mock(msg):
            sent.append(msg)

        with patch.object(s, 'send_user_message', _mock):
            self._tick(s, heartbeat_ms() / 1000 + 1)
        assert sent == []

    def test_other_wakes_reset_the_timer(self):
        s = self._session()
        sent = []

        async def _mock(msg):
            sent.append(msg)

        with patch.object(s, 'send_user_message', _mock):
            # A recent wake (idle under the cadence) → no heartbeat.
            self._tick(s, heartbeat_ms() / 1000 - 10)
            assert sent == []
            # Silence past the cadence → exactly one.
            self._tick(s, heartbeat_ms() / 1000 + 1)
            assert len(sent) == 1


def test_no_stray_cadence_literals_outside_background_wait():
    """The cadence lives in ONE place: every other module derives from
    the accessor, so no literal 120000/120_000 for this concept may
    appear elsewhere in app/."""
    out = subprocess.run(
        ['grep', '-rn', '-I', '-E', r'\b120[_]?000\b', 'app/ai/'],
        capture_output=True,
        text=True,
        encoding='utf-8',
    ).stdout
    stray = [
        line for line in out.splitlines() if 'background_wait.py' not in line
    ]
    assert not stray, f'stray cadence literals: {stray}'


def test_stop_refusal_is_once_per_wait_episode():
    """The Stop gate refuses once per EPISODE, not per wake.

    A heartbeat wake is part of the same wait episode: refusing again
    after every heartbeat forced one extra model call per wake
    (measured live — a third of a parked Qwen run's calls were
    stop-refusal echoes). The session-level unit pins the mixin's
    memory directly: deny once, then approve until the work set
    empties; new work re-arms the refusal.
    """
    s = AgentSession(task_id='t-ep', prompt='t', mode='auto')
    s._async_agents = {'tu1': 'shell x'}
    sent: list[dict] = []

    async def _mock_send(rid, out):
        sent.append(out)

    async def _run():
        with patch.object(s, '_send_hook_response', _mock_send):
            first = await s._deny_stop_if_async_agents_running('r1')
            second = await s._deny_stop_if_async_agents_running('r2')
            return first, second

    first, second = asyncio.run(_run())
    assert first is True and len(sent) == 1
    assert second is False, 'a heartbeat wake must not re-arm the refusal'
    # Episode over (the release empties the set) → the flag clears;
    # a new episode may refuse once.
    s._release_async({'tu1'})
    assert not s._async_agents
    assert s._wait_taught_episode is False


def _launch_bg(s: AgentSession, bg_id: str) -> None:
    """A background-shell launch ack, as the CLI streams it."""
    s._track_async_agents({
        'type': 'user',
        'message': {
            'role': 'user',
            'content': [
                {
                    'type': 'tool_result',
                    'tool_use_id': f'call-{bg_id}',
                    'content': f'Command running in background with ID: '
                    f'{bg_id}. Output is being written to: /tmp/out',
                }
            ],
        },
    })


def _stop_refused(s: AgentSession, rid: str) -> bool:
    async def _mock_send(_rid, _out):
        return None

    async def _run():
        with patch.object(s, '_send_hook_response', _mock_send):
            return await s._deny_stop_if_async_agents_running(rid)

    return asyncio.run(_run())


def test_work_launched_mid_wait_does_not_re_teach():
    """1a: a launch while a wait already runs joins THAT episode.

    Observed: a foreground sleep the CLI auto-backgrounded, then a
    timer of the agent's own, each re-armed the Stop refusal — two
    extra refusals (and model calls) for a rule already given.
    """
    s = AgentSession(task_id='t-1a', prompt='t', mode='auto')
    _launch_bg(s, 'job')
    assert _stop_refused(s, 'r1') is True
    _launch_bg(s, 'timer')  # launched while the job is still pending
    assert _stop_refused(s, 'r2') is False
    # The wait ends; a launch from nothing pending is a new episode.
    s._release_async({'job', 'timer'})
    _launch_bg(s, 'next')
    assert _stop_refused(s, 'r3') is True


def _hook_once(s: AgentSession, command: str) -> dict:
    sent = []
    s._send_hook_response = AsyncMock(
        side_effect=lambda rid, out: sent.append(out)
    )
    request = {
        'callback_id': AUTO_APPROVE_CALLBACK,
        'input': {'tool_name': 'Bash', 'tool_input': {'command': command}},
    }
    asyncio.run(s._handle_hook_callback('req-1', request))
    return sent[0].get('hookSpecificOutput', {})


@pytest.mark.parametrize(
    'cmd',
    [
        'sleep 15; tail -3 reconcile.log',
        'sleep 2',
        'until grep -q finished: reconcile.log; do sleep 2; done',
    ],
)
def test_wait_inside_the_turn_is_refused_once_per_episode(cmd):
    """1b: any foreground wait while work is pending, at or under the
    cadence too, is refused once with the rule that ending the turn
    is the wait; then the agent decides."""
    s = AgentSession(task_id='t-1b', prompt='t', mode='auto')
    _launch_bg(s, 'job')
    first = _hook_once(s, cmd)
    assert first.get('permissionDecision') == 'deny'
    reason = first['permissionDecisionReason']
    assert 'end your turn' in reason and 'shell job' in reason
    assert _hook_once(s, cmd).get('permissionDecision') != 'deny'
    # One teaching per episode: the Stop gate does not repeat it.
    assert _stop_refused(s, 'r1') is False


def test_wait_inside_the_turn_passes_with_nothing_pending():
    s = AgentSession(task_id='t-1b0', prompt='t', mode='auto')
    out = _hook_once(s, 'sleep 15; tail -3 reconcile.log')
    assert out.get('permissionDecision') != 'deny'


def test_the_wait_rule_says_ending_the_turn_is_the_wait():
    """1b: the rule no longer permits a wait of the agent's own at the
    cadence (the CLI auto-backgrounds a foreground sleep at its own
    timeout); it says the turn end is the wait."""
    assert 'end your turn' in WAIT_FOR_BACKGROUND
    assert 'settle into' not in WAIT_FOR_BACKGROUND
