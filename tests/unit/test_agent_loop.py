"""Unit tests for agent tool call loop detection.

A loop is an identical call AND an identical answer: legitimate
polling (``sleep 20; browser-use state`` while a report generates)
repeats the call while the answer keeps changing, and must not be
killed; six identical answers to one identical call is the degenerate
loop the breaker is for.
"""

import asyncio
import hashlib
from unittest.mock import AsyncMock

import pytest

from app.ai.claude_backend import AgentSession
import app.ai.claude_backend_utils as _mod
from app.ai.claude_backend_utils import (
    AUTO_APPROVE_CALLBACK,
    check_tool_loop,
    record_tool_result,
)

# ``_note_tool_results`` is a _HookMixin method, merged into the public
# AgentSession; the stream calls it there.
_note_tool_results = AgentSession._note_tool_results

pytestmark = pytest.mark.unit

THRESHOLD = 6
CMD = {'command': 'sleep 20; browser-use state'}


@pytest.fixture(autouse=True)
def _pin_threshold(monkeypatch):
    """Pin MAX_REPEAT_TOOL_CALLS so env overrides don't flake."""
    monkeypatch.setattr(_mod, 'MAX_REPEAT_TOOL_CALLS', THRESHOLD)


def call(recent, i, cmd=CMD):
    """Pre-approve the i-th call; returns the kill decision."""
    return check_tool_loop(recent, f'tu-{i}', 'Bash', cmd)


def answer(recent, i, text):
    record_tool_result(recent, f'tu-{i}', text)


class TestCheckToolLoop:
    """check_tool_loop mutates the session's rolling window in place —
    each test uses its own list, mirroring
    ``AgentSession._recent_tool_calls``."""

    def test_no_loop_below_threshold(self):
        """5 identical calls with identical answers → not yet a loop."""
        recent = []
        for i in range(THRESHOLD - 1):
            assert call(recent, i) is False
            answer(recent, i, 'still running')

    def test_loop_at_threshold(self):
        """6 identical calls with one repeated answer → loop."""
        recent = []
        for i in range(THRESHOLD - 1):
            assert call(recent, i) is False
            answer(recent, i, 'still running')
        assert call(recent, THRESHOLD - 1) is True

    def test_polling_with_moving_output_is_not_a_loop(self):
        """The real thing the old breaker killed: the same poll, but
        the report is progressing — the answer changes every round."""
        recent = []
        for i in range(THRESHOLD + 6):
            assert call(recent, i) is False
            answer(recent, i, f'{i}% processed')

    def test_unanswered_repeats_are_not_yet_evidence(self):
        """Parallel identical calls: results of siblings are still in
        flight, so nothing is proved — no kill."""
        recent = []
        for i in range(THRESHOLD + 3):
            assert call(recent, i) is False

    def test_different_call_resets(self):
        """5 identical + 1 different → no loop."""
        recent = []
        for i in range(THRESHOLD - 1):
            call(recent, i)
            answer(recent, i, 'same')
        assert check_tool_loop(recent, 'tu-x', 'Read', {'file': 'x'}) is False

    def test_loop_after_different_calls(self):
        """Different calls then a full answered streak → loop."""
        recent = []
        check_tool_loop(recent, 'tu-r', 'Read', {'file': 'a'})
        answer(recent, 'tu-r', 'text')
        check_tool_loop(recent, 'tu-w', 'Write', {'file': 'b'})
        answer(recent, 'tu-w', 'ok')
        for i in range(THRESHOLD - 1):
            assert call(recent, i) is False
            answer(recent, i, 'still running')
        assert call(recent, THRESHOLD - 1) is True

    def test_different_inputs_no_loop(self):
        """Same tool, different inputs, same answers → no loop."""
        recent = []
        for i in range(12):
            result = check_tool_loop(
                recent, f'tu-{i}', 'Bash', {'command': f'cmd{i}'}
            )
            assert result is False
            answer(recent, i, 'done')

    def test_window_slides(self):
        """After a streak is broken, a full new answered streak is
        needed to trigger again."""
        recent = []
        for i in range(THRESHOLD - 1):
            call(recent, i)
            answer(recent, i, 'same')
        check_tool_loop(recent, 'tu-x', 'Read', {'file': 'x'})  # breaks it
        for i in range(THRESHOLD - 1):
            assert (
                check_tool_loop(recent, f'w-{i}', 'Write', {'f': '0'}) is False
            )
            record_tool_result(recent, f'w-{i}', 'ok')
        assert check_tool_loop(recent, 'w-final', 'Write', {'f': '0'}) is True


class TestRecordToolResult:
    def test_fills_the_matching_pending_entry(self):
        recent = []
        check_tool_loop(recent, 'tu-1', 'Bash', {'command': 'x'})
        record_tool_result(recent, 'tu-1', 'out')
        assert recent[0]['result'] is not None

    def test_unknown_id_is_ignored(self):
        """A result for a call the breaker never saw (subagent, or a
        trimmed entry) proves nothing about this window."""
        recent = []
        check_tool_loop(recent, 'tu-1', 'Bash', {'command': 'x'})
        record_tool_result(recent, 'tu-other', 'out')
        assert recent[0]['result'] is None

    def test_missing_id_is_ignored(self):
        recent = []
        check_tool_loop(recent, None, 'Bash', {'command': 'x'})
        record_tool_result(recent, None, 'out')
        assert recent[0]['result'] is None

    def test_digest_not_bytes(self):
        recent = []
        check_tool_loop(recent, 'tu-1', 'Bash', {'command': 'x'})
        record_tool_result(recent, 'tu-1', 'x' * 100_000)
        assert len(recent[0]['result']) < 200

    def test_second_fill_does_not_overwrite(self):
        recent = []
        check_tool_loop(recent, 'tu-1', 'Bash', {'command': 'x'})
        record_tool_result(recent, 'tu-1', 'first')
        record_tool_result(recent, 'tu-1', 'second')
        assert recent[0]['result'] == hashlib.sha256(b'first').hexdigest()


class _WindowOnly:
    """The minimal self ``_note_tool_results`` needs (the stream calls
    it on the AgentSession, whose only other input is the window)."""

    def __init__(self):
        self._recent_tool_calls = []


class TestStreamFeedsTheBreaker:
    """Results arrive as ``tool_result`` blocks in user messages; the
    session method must land them on the matching window entry."""

    def test_tool_result_blocks_fill_entries(self):
        w = _WindowOnly()
        check_tool_loop(w._recent_tool_calls, 'tu-1', 'Bash', {'command': 'x'})
        _note_tool_results(
            w,
            {
                'message': {
                    'content': [
                        {
                            'type': 'tool_result',
                            'tool_use_id': 'tu-1',
                            'content': [
                                {'type': 'text', 'text': 'still running'}
                            ],
                        }
                    ]
                }
            },
        )
        assert w._recent_tool_calls[0]['result'] is not None

    def test_answered_repeats_kill_through_the_real_path(self):
        """Same call, same answer, six times — the breaker must fire
        with nothing but stream events filling it in."""
        w = _WindowOnly()
        for i in range(THRESHOLD - 1):
            assert call(w._recent_tool_calls, i) is False
            _note_tool_results(
                w,
                {
                    'message': {
                        'content': [
                            {
                                'type': 'tool_result',
                                'tool_use_id': f'tu-{i}',
                                'content': 'still running',
                            }
                        ]
                    }
                },
            )
        assert call(w._recent_tool_calls, THRESHOLD - 1) is True


class TestBreakerWithBackgroundWork:
    """The kill takes running background work down with the session.

    Observed in CI (2bcb2696, glm-5.3-flash): an agent backgrounded a
    20-store reconciliation and polled ``tail -1 reconcile.log`` about
    once a second; one slow store held the log's last line still long
    enough for six identical answers, and the breaker killed the
    session — and with it the three-quarters-done job. Identical
    answers while launched work is still pending are ambiguous
    evidence, so the first firing teaches (deny with the wait rule)
    instead of killing; only a loop that continues after being
    told stops the session. The teaching is once per task — shape
    hopping must not buy a fresh "once" (observed: 9bf45a21's
    job_error, four teachings before the kill)."""

    TAIL = {'command': 'tail -1 reconcile.log'}

    def _session(self, pending: dict | None):
        s = AgentSession(task_id='loop-task', prompt='t', mode='auto')
        sent = []
        s._send_hook_response = AsyncMock(
            side_effect=lambda rid, out: sent.append(out)
        )
        s.stop = AsyncMock()
        if pending is not None:
            s._async_agents = pending
        for i in range(THRESHOLD - 1):
            check_tool_loop(s._recent_tool_calls, f'tu-{i}', 'Bash', self.TAIL)
            record_tool_result(s._recent_tool_calls, f'tu-{i}', 'store 11/20')
        return s, sent

    def _hook(self, i):
        return {
            'callback_id': AUTO_APPROVE_CALLBACK,
            'input': {
                'tool_name': 'Bash',
                'tool_input': self.TAIL,
                'tool_use_id': f'tu-{i}',
            },
        }

    def test_first_firing_with_work_pending_teaches(self):
        s, sent = self._session({'bash-1': 'reconcile'})
        asyncio.run(s._handle_hook_callback('req', self._hook(THRESHOLD - 1)))
        out = sent[0]['hookSpecificOutput']
        assert out['permissionDecision'] == 'deny'
        reason = out['permissionDecisionReason']
        # D4: positive, short, names no tool — the state and the
        # consequence, that is all.
        assert 'still running' in reason
        assert 'TaskStop' not in reason
        assert not s._is_error_result
        s.stop.assert_not_awaited()

    def test_continued_loop_is_parked_every_time_never_killed(self):
        s, _ = self._session({'bash-1': 'reconcile'})
        action1, teach = s._tool_loop_breaker_action('Bash', self.TAIL)
        assert action1 == 'teach' and 'background' in teach
        # The deny changes the denied call's answer, so the window
        # needs a fresh streak of identical answers to fire again —
        # the agent has that long to change its polling. When it does
        # not, the next firing ends the turn and parks it on the work
        # (the job keeps running) instead of killing it.
        action2, reason2 = s._tool_loop_breaker_action('Bash', self.TAIL)
        assert action2 == 'park' and 'pausing this turn so' in reason2
        # A loop that resumes after the park is parked again, and says
        # so: the work is still pending, so nothing is killed.
        action3, reason3 = s._tool_loop_breaker_action('Bash', self.TAIL)
        assert action3 == 'park' and 'pausing this turn again' in reason3
        # Once nothing is pending, a loop is killed on its next firing.
        s._async_agents = {}
        action4, reason4 = s._tool_loop_breaker_action('Bash', self.TAIL)
        assert action4 == 'kill' and reason4 is None

    def test_no_pending_work_stops_immediately(self):
        s, sent = self._session({})
        asyncio.run(s._handle_hook_callback('req', self._hook(THRESHOLD - 1)))
        assert s._is_error_result
        assert (
            'degenerate'
            in sent[0]['hookSpecificOutput']['permissionDecisionReason']
        )

    def test_shape_hopping_gets_one_teaching_total(self):
        """The observed 9bf45a21 job_error run: each rewritten command
        (``pwd && …``, a ``sleep 40`` variant, ``cat``, a bare
        ``true``) got its own "once" — four teachings before the kill
        landed on a session whose reconciliation still ran. The
        teaching is once per TASK: the wait rule needs to be understood
        once; every later firing with work pending parks."""
        s, _ = self._session({'bash-1': 'reconcile'})
        shapes = [
            {'command': 'pwd && python3 reconcile_week.py'},
            {'command': 'sleep 40; tail -5 reconcile.log'},
            {'command': 'cat reconcile.log'},
            {'command': 'true'},
        ]
        action, teach = s._tool_loop_breaker_action('Bash', shapes[0])
        assert action == 'teach' and teach, 'the first firing teaches'
        for shape in shapes[1:]:
            action_n, reason_n = s._tool_loop_breaker_action('Bash', shape)
            assert action_n == 'park' and 'Teach' not in (reason_n or ''), (
                f'shape {shape!r} got its own teaching — one per task'
            )
            assert 'Your background work is still running, and' not in (
                reason_n or ''
            )
