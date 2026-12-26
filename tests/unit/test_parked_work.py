"""The parked-wait lifecycle (claude_backend_turns).

A turn whose result is held because tracked background work is still
pending must stay parked while that work is genuinely running, and must
settle successfully once the work is gone — whether the CLI reported
the end (task_updated / task_notification / TaskStop / snapshot) or the
parked bound releases an entry it can no longer verify. The heartbeat
never extends the parked clock.
"""

import json
import time
from unittest.mock import AsyncMock

import pytest

from app.ai.claude_backend import AgentSession
import app.ai.claude_backend_turns as turns
from app.env_options import Options

pytestmark = pytest.mark.unit


def _session() -> AgentSession:
    return AgentSession(task_id='parked-task', prompt='p', mode='execute')


def _tool_result(text: str, tool_use_id: str = 'call_x') -> dict:
    return {
        'type': 'user',
        'message': {
            'role': 'user',
            'content': [
                {
                    'type': 'tool_result',
                    'tool_use_id': tool_use_id,
                    'content': text,
                }
            ],
        },
    }


def _result(text: str, subtype: str = 'success') -> dict:
    return {
        'type': 'result',
        'subtype': subtype,
        'is_error': False,
        'result': text,
    }


def _task_updated(status: str, task_id: str = 'bg-1') -> dict:
    return {
        'type': 'system',
        'subtype': 'task_updated',
        'task_id': task_id,
        'patch': {'status': status},
    }


def _live_snapshot(tasks=(), waiting=()) -> dict:
    return {
        'type': 'system',
        'subtype': 'background_tasks_changed',
        'tasks': [{'task_id': t} for t in tasks],
        'waiting_task_ids': list(waiting),
    }


def _launch(s: AgentSession, bg_id: str = 'bg-1'):
    s._track_async_agents(
        _tool_result(
            f'Command running in background with ID: {bg_id}. '
            'Output is being written to: /tmp/out'
        )
    )


class _Wire:
    def __init__(self, s: AgentSession):
        self.s = s
        self.emitted: list[tuple[str, str]] = []
        self.sent: list[str] = []

    async def emit(self, role: str, content: str):
        self.emitted.append((role, content))

    async def send(self, message: str) -> bool:
        self.sent.append(message)
        return True

    def result_cards(self) -> list[str]:
        return [c for r, c in self.emitted if r == 'result']

    def events(self, name: str) -> list[dict]:
        out = []
        for role, content in self.emitted:
            if role != 'agent_event':
                continue
            try:
                doc = json.loads(content)
            except ValueError:
                continue
            if doc.get('event') == name:
                out.append(doc)
        return out


def _wire(s: AgentSession) -> _Wire:
    wire = _Wire(s)
    s._emit_message = wire.emit
    s.send_user_message = wire.send
    return wire


@pytest.fixture(autouse=True)
def _park_env(monkeypatch):
    monkeypatch.setenv(Options.PARKED_WORK_MAX_S.env_var, '60')
    monkeypatch.setenv(Options.TURN_LINGER_S.env_var, '10')
    monkeypatch.setenv(Options.TURN_LINGER_QUIET_S.env_var, '5')
    monkeypatch.setenv(Options.TURN_HARD_IDLE_S.env_var, '600')


class TestReleaseOnProof:
    async def test_task_updated_completion_settles_parked_turn_successfully(
        self, monkeypatch
    ):
        """(a)+(c): the CLI's terminal record (the task_updated event
        that was the ONLY completion signal in the stuck install)
        releases the entry; the held result settles the turn as a
        success — never FAILED — and the process closes."""
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        await s._handle_result_event(_result('the job finished, nothing runs'))

        # Parked: no result card yet, nothing accepted.
        assert s._parked_with_open_work is True
        assert s._turn_result_seen is False
        assert wire.result_cards() == []
        assert wire.events('open_work_parked')

        s._track_async_agents(_task_updated('completed'))
        assert s._async_agents == {}
        assert s._work_released_at is not None
        # Settling window (one heartbeat cadence) before promoting.
        s._work_released_at -= 2
        s._last_activity_at = time.monotonic() - 11
        await s._maybe_close_idle_turn()

        assert wire.result_cards() == ['the job finished, nothing runs']
        assert s._turn_result_seen is True
        assert s._last_result_is_error is False
        assert s._is_error_result is False
        assert s._result_text == 'the job finished, nothing runs'
        assert s._parked_with_open_work is False
        # Soft linger (10s) elapsed: the process closed cleanly.
        assert s._input_closed is True
        assert s._is_error_result is False

    async def test_live_snapshot_release_settles_the_parked_result(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        await s._handle_result_event(_result('done after snapshot'))
        assert s._parked_with_open_work is True
        s._track_async_agents(_live_snapshot([]))
        await s._maybe_close_idle_turn()
        assert s._async_agents == {}
        released = wire.events('open_work_released')
        assert released and released[0]['reason'] == 'not_running'
        assert wire.result_cards() == []
        # Settling window elapsed -> the held result is promoted.
        s._work_released_at -= 2
        await s._maybe_close_idle_turn()
        assert wire.result_cards() == ['done after snapshot']
        assert s._is_error_result is False
        assert s._turn_result_seen is True


class TestBoundedPark:
    async def test_heartbeat_does_not_extend_the_park_clock(self, monkeypatch):
        """(b): _parked_since is the bound's clock and a heartbeat
        only refreshes _last_activity_at."""
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        s._parked_with_open_work = True
        s._parked_since = time.monotonic() - 5
        parked_since = s._parked_since
        s._parked_result = {
            'text': 'waiting on the job',
            'is_error': False,
            'subtype': 'success',
            'recorded': None,
            'files': [],
        }
        s._turn_result_seen = False
        s._last_activity_at = time.monotonic() - 2

        await s._maybe_close_idle_turn()
        assert s._parked_heartbeats == 1
        assert wire.sent and 'still running' in wire.sent[0]
        assert s._parked_since == parked_since
        assert s._last_activity_at > parked_since + 4

        # Past 60s since the park began (only a moment after the
        # heartbeat): the bound fires even though activity was reset.
        s._parked_since = time.monotonic() - 61
        await s._maybe_close_idle_turn()
        assert s._async_agents == {}
        released = wire.events('open_work_released')
        assert released and released[0]['reason'] == 'park_bound'
        assert wire.result_cards() == ['waiting on the job']
        assert s._last_result_is_error is False
        assert s._parked_with_open_work is False

    async def test_unverified_work_is_released_at_the_park_bound(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        await s._handle_result_event(_result('the sync finished'))
        assert s._parked_since is not None
        s._parked_since -= 61
        s._last_activity_at = time.monotonic()
        await s._maybe_close_idle_turn()
        assert s._async_agents == {}
        assert wire.result_cards() == ['the sync finished']
        assert s._turn_result_seen is True
        assert s._last_result_is_error is False
        assert s._is_error_result is False


class TestHeartbeatNamesTheWork:
    async def test_heartbeat_names_only_the_work_still_running(
        self, monkeypatch
    ):
        """A wake names the work it is about and says no completion
        notice for it arrived; work that ended is no longer named."""
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s, 'bg-1')
        _launch(s, 'bg-2')
        await s._handle_result_event(_result('waiting on both'))
        assert s._parked_with_open_work is True

        s._last_activity_at = time.monotonic() - 2
        await s._maybe_close_idle_turn()
        assert len(wire.sent) == 1
        assert 'shell bg-1' in wire.sent[0]
        assert 'shell bg-2' in wire.sent[0]
        assert 'no completion notice' in wire.sent[0]

        s._track_async_agents(_task_updated('completed', 'bg-2'))
        s._last_activity_at = time.monotonic() - 2
        await s._maybe_close_idle_turn()
        assert len(wire.sent) == 2
        assert 'shell bg-1' in wire.sent[1]
        assert 'bg-2' not in wire.sent[1]


class TestResultWithNoLiveWork:
    async def test_result_is_held_while_work_is_verified_alive(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 10000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        s._track_async_agents(_live_snapshot(['bg-1']))
        await s._handle_result_event(_result('still waiting'))
        assert s._parked_with_open_work is True
        assert wire.result_cards() == []

        s._last_activity_at = time.monotonic() - 11
        await s._maybe_close_idle_turn()
        assert s._parked_heartbeats == 1
        assert s._async_agents == {'bg-1': 'shell bg-1'}
        assert wire.result_cards() == []
        assert s._parked_with_open_work is True

        # Still tracked and listed later: keeps parking.
        s._last_activity_at = time.monotonic() - 11
        await s._maybe_close_idle_turn()
        assert s._parked_heartbeats == 2
        assert s._async_agents == {'bg-1': 'shell bg-1'}
        assert wire.result_cards() == []

    async def test_result_completes_successfully_when_tracked_work_ended(
        self, monkeypatch
    ):
        """(c): the turn ends with a valid result while the CLI's live
        snapshot already dropped the tracked work — accepted at once,
        no park, no failure."""
        s = _session()
        wire = _wire(s)
        _launch(s)
        s._track_async_agents(_live_snapshot([]))
        await s._handle_result_event(_result('all done, nothing running'))
        assert s._async_agents == {}
        assert wire.result_cards() == ['all done, nothing running']
        assert s._turn_result_seen is True
        assert s._last_result_is_error is False
        assert s._parked_with_open_work is False
        assert wire.events('open_work_parked') == []

    async def test_result_after_park_bound_completes_successfully(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        await s._handle_result_event(_result('old parked text'))
        assert s._parked_with_open_work is True
        s._parked_since = time.monotonic() - 120
        await s._handle_result_event(_result('final valid result'))
        assert s._async_agents == {}
        assert wire.result_cards()[-1] == 'final valid result'
        assert s._last_result_is_error is False
        assert s._parked_with_open_work is False

    async def test_recorded_deliverable_survives_heartbeat_and_settles(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        s.note_recorded_result('FILE REPORT', [{'name': 'report.md'}])
        _launch(s)
        await s._handle_result_event(_result('waiting (1)'))
        assert s._parked_with_open_work is True
        # A heartbeat's send_user_message resets the per-turn recorded
        # slot; the parked snapshot carries it across.
        s._recorded_result = None
        s._recorded_files = []
        await s._handle_result_event(_result('waiting (2)'))
        s._track_async_agents(_task_updated('completed'))
        s._work_released_at -= 2
        s._last_activity_at = time.monotonic()
        await s._maybe_close_idle_turn()
        assert wire.result_cards() == ['FILE REPORT']
        files_rows = [json.loads(c) for r, c in wire.emitted if r == 'files']
        assert files_rows and files_rows[0][0]['name'] == 'report.md'
        assert s._last_result_is_error is False


def _interrupted() -> dict:
    """The result the pinned CLI emits for an SDK-interrupted turn."""
    return {
        'type': 'result',
        'subtype': 'error_during_execution',
        'is_error': True,
        'result': None,
        'stop_reason': 'tool_use',
    }


class TestLoopBreakerParks:
    """A looping agent with background work running: the breaker's
    second firing ends the turn (SDK interrupt) and the interrupted
    result parks through the same branch a self-ended turn takes."""

    async def _fire_park(self, s: AgentSession) -> list[str]:
        denied: list[str] = []

        async def deny(reason):
            denied.append(reason)

        s._send_interrupt = AsyncMock()
        s.stop = AsyncMock()
        s._loop_taught_task = True  # the first firing already taught
        s._recent_tool_calls.append({'id': 'x', 'sig': 's', 'result': 'r'})
        await s._answer_tool_loop('Bash', {'command': 'cat log'}, deny)
        return denied

    async def test_second_firing_interrupts_and_parks_on_the_work(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        denied = await self._fire_park(s)
        assert denied and 'pausing this turn' in denied[0]
        s._send_interrupt.assert_awaited_once()
        s.stop.assert_not_awaited()
        assert s._is_error_result is False
        assert s._recent_tool_calls == []

        await s._handle_result_event(_interrupted())
        # Parked on the open work, exactly like a self-ended turn.
        assert s._parked_with_open_work is True
        assert s._parked_since is not None
        assert wire.result_cards() == []
        assert s._last_result_is_error is False
        assert wire.events('open_work_parked')

        # The system check-in wakes it like any park.
        s._last_activity_at = time.monotonic() - 2
        await s._maybe_close_idle_turn()
        assert s._parked_heartbeats == 1
        assert wire.sent and 'shell bg-1' in wire.sent[-1]

        # The work completes; the agent's next turn delivers.
        s._track_async_agents(_task_updated('completed'))
        assert s._async_agents == {}
        await s._handle_result_event(_result('report delivered'))
        assert wire.result_cards() == ['report delivered']
        assert s._is_error_result is False

    async def test_interrupt_after_the_work_ended_continues_the_task(self):
        s = _session()
        wire = _wire(s)
        _launch(s)
        await self._fire_park(s)
        s._track_async_agents(_task_updated('completed'))
        await s._handle_result_event(_interrupted())
        assert wire.sent == [turns.LOOP_PARK_WORK_DONE]
        assert wire.result_cards() == []
        assert s._last_result_is_error is False
        assert s._parked_with_open_work is False

    async def test_park_bound_still_applies_after_the_interrupt(
        self, monkeypatch
    ):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire = _wire(s)
        _launch(s)
        await self._fire_park(s)
        await s._handle_result_event(_interrupted())
        assert s._parked_with_open_work is True
        s._parked_since -= 61
        s._last_activity_at = time.monotonic()
        await s._maybe_close_idle_turn()
        released = wire.events('open_work_released')
        assert released and released[0]['reason'] == 'park_bound'
        assert s._is_error_result is False

    async def _breaker_parked(self, monkeypatch, wire_box: list):
        monkeypatch.setattr(turns, 'heartbeat_ms', lambda: 1000)
        s = _session()
        wire_box.append(_wire(s))
        _launch(s)
        await self._fire_park(s)
        await s._handle_result_event(_interrupted())
        assert s._parked_with_open_work is True
        return s

    async def test_a_resumed_loop_is_parked_again_then_succeeds(
        self, monkeypatch
    ):
        """Woken, the agent loops again: it is parked again (never
        killed) while the job runs, and delivers on its completion."""
        box: list = []
        s = await self._breaker_parked(monkeypatch, box)
        wire = box[0]
        s._last_activity_at = time.monotonic() - 2
        await s._maybe_close_idle_turn()  # check-in wakes it
        assert s._parked_heartbeats == 1
        s._parked_with_open_work = False  # the woken turn runs
        denied = await self._fire_park(s)
        assert 'pausing this turn again' in denied[0]
        s.stop.assert_not_awaited()
        assert s._is_error_result is False
        await s._handle_result_event(_interrupted())
        assert s._parked_with_open_work is True
        s._track_async_agents(_task_updated('completed'))
        await s._handle_result_event(_result('delivered after two parks'))
        assert wire.result_cards() == ['delivered after two parks']
        assert s._is_error_result is False

    async def test_hard_idle_holds_a_breaker_parked_session(self, monkeypatch):
        """The turn hard-idle never closes a breaker-parked session
        while its work is tracked (unchanged rule for any park)."""
        monkeypatch.setenv(Options.TURN_HARD_IDLE_S.env_var, '5')
        box: list = []
        s = await self._breaker_parked(monkeypatch, box)
        s._last_activity_at = time.monotonic() - 30
        await s._maybe_close_idle_turn()
        assert s._input_closed is False
        assert s._parked_heartbeats == 1

    async def test_post_close_escalation_still_kills_a_wedged_cli(
        self, monkeypatch
    ):
        """Stdin closed but the CLI will not die: the escalation runs
        regardless of the breaker's park state."""
        box: list = []
        s = await self._breaker_parked(monkeypatch, box)
        s._input_closed = True
        s._stdin_closed_at = time.monotonic() - 500
        s._force_kill = AsyncMock()
        await s._maybe_close_idle_turn()
        s._force_kill.assert_awaited_once()

    async def test_user_stop_of_a_breaker_parked_session(self, monkeypatch):
        """The user's stop reaches a breaker-parked session through the
        same stop(): interrupt, then the signal escalation."""
        box: list = []
        s = await self._breaker_parked(monkeypatch, box)
        s.stop = AgentSession.stop.__get__(s)
        s._proc = type('P', (), {'returncode': None, 'pid': 1})()
        s._send_interrupt = AsyncMock()
        s._force_kill = AsyncMock()
        s._cleanup_browser_daemons = AsyncMock()
        s._task = None
        await s.stop()
        s._send_interrupt.assert_awaited_once()
        s._force_kill.assert_awaited_once()

    async def test_no_heartbeat_while_a_question_is_pending(self, monkeypatch):
        """Waiting on the user is not touched by the breaker's park:
        the check-in never pokes a pending question."""
        box: list = []
        s = await self._breaker_parked(monkeypatch, box)
        s._pending_questions['q1'] = {'q': 'which store?'}
        s._last_activity_at = time.monotonic() - 2
        await s._maybe_close_idle_turn()
        assert s._parked_heartbeats == 0
        assert box[0].sent == []

    async def test_a_plain_interrupted_result_is_still_an_error(self):
        """Only the breaker's own interrupt is the system's turn end."""
        s = _session()
        wire = _wire(s)
        _launch(s)
        await s._handle_result_event(_interrupted())
        assert s._parked_with_open_work is False
        assert s._last_result_is_error is True
        assert wire.events('open_work_parked') == []


async def test_a_turn_that_ended_on_its_own_before_the_interrupt_is_kept():
    """The deny may land after the agent already ended its turn with a
    real answer: that success result is the deliverable, not a note."""
    s = _session()
    wire = _wire(s)
    _launch(s)
    s._interrupted_for_park = True
    s._track_async_agents(_task_updated('completed'))
    await s._handle_result_event(_result('the real answer'))
    assert wire.sent == []
    assert wire.result_cards() == ['the real answer']
    assert s._interrupted_for_park is False


def _listed(*tasks: dict) -> dict:
    return {
        'type': 'system',
        'subtype': 'background_tasks_changed',
        'tasks': list(tasks),
    }


_MONITOR = {'task_id': 'mon-1', 'description': 'Watch the case'}


async def test_a_listed_monitor_holds_the_turn():
    """A Monitor's ack matches no launch pattern; the CLI's live list is
    what says it is running."""
    s = _session()
    wire = _wire(s)
    s._track_async_agents(_listed(_MONITOR))
    s._track_async_agents(
        _tool_result('Monitor started (task mon-1, expires in 30m)')
    )

    await s._handle_result_event(_result('I will keep watching'))

    assert wire.result_cards() == []
    assert s._parked_with_open_work
    s._track_async_agents(_task_updated('completed', 'mon-1'))
    assert not s._async_agents


async def test_work_the_cli_does_not_stay_up_for_is_not_held():
    s = _session()
    s._track_async_agents(
        _listed(
            {'task_id': 'a', 'ambient': True},
            {'task_id': 'r', 'off_host': True},
        )
    )
    assert not s._async_agents


async def test_a_subagent_listed_and_acked_is_one_entry():
    s = _session()
    s._agent_spawn_ids.add('call_agent')
    s._track_async_agents(_listed({'task_id': 'ag1'}))
    s._track_async_agents(
        _tool_result(
            'Async agent launched successfully.\nagentId: ag1', 'call_agent'
        )
    )
    assert s._async_agents == {'call_agent': 'ag1'}


@pytest.mark.parametrize('when', ['watchdog', 'result'])
async def test_listed_work_at_the_bound_is_reported_unfinished(when):
    """Still listed as running when the bound ends the run: the card and
    the task's caveats say so, the control channel closes, and a later
    list does not hold the run again."""
    s = _session()
    wire = _wire(s)
    notes: list[str] = []
    closed: list[str] = []

    async def record(note):
        notes.append(note)

    async def close(reason, emit=True):
        closed.append(reason)

    s._record_unfinished = record
    s._close_stdin = close
    s._track_async_agents(_listed(_MONITOR))
    await s._handle_result_event(_result('I will keep watching'))
    s._parked_since = time.monotonic() - 61

    if when == 'watchdog':
        await s._maintain_parked_turn(time.monotonic())
    else:
        await s._handle_result_event(_result('I will keep watching'))

    [card] = wire.result_cards()
    assert card.startswith('> ⚠️ **Ended with open work.**')
    assert 'I will keep watching' in card
    [note] = notes
    assert 'Watch the case' in note
    assert closed == ['park_bound']
    s._track_async_agents(_listed(_MONITOR))
    assert not s._async_agents


def _capture_stdin(s: AgentSession) -> list[dict]:
    sent: list[dict] = []

    async def send(msg, label='stdin'):
        sent.append(msg)
        return True

    s._send_stdin = send
    return sent


def _stop_task_ids(sent: list[dict]) -> list[str]:
    return [
        m['request']['task_id']
        for m in sent
        if m.get('type') == 'control_request'
        and m.get('request', {}).get('subtype') == 'stop_task'
    ]


@pytest.mark.parametrize(
    ('tasks', 'expected'),
    [
        ([_MONITOR], ['mon-1']),
        (
            [
                {'task_id': 'bg-1', 'description': 'Mock background job'},
                _MONITOR,
            ],
            ['bg-1', 'mon-1'],
        ),
        ([{'task_id': 'ag-1'}], ['ag-1']),
    ],
)
async def test_park_bound_stops_listed_tasks_before_closing_stdin(
    tasks, expected
):
    """Closing stdin alone does not stop a background shell within the
    post-close ceiling; each task the CLI's live list still names gets a
    ``stop_task`` control request first. A subagent is stopped by its
    CLI task id (its agentId), not the tool_use id."""
    s = _session()
    _wire(s)
    sent: list[dict] = []
    order: list[str] = []

    async def send(msg, label='stdin'):
        sent.append(msg)
        if msg.get('request', {}).get('subtype') == 'stop_task':
            order.append(f'stop:{msg["request"]["task_id"]}')
        return True

    async def close(reason, emit=True):
        order.append(f'close:{reason}')

    s._send_stdin = send
    s._close_stdin = close
    s._record_unfinished = AsyncMock()
    if expected == ['ag-1']:
        s._agent_spawn_ids.add('call_agent')
        s._track_async_agents(
            _tool_result(
                'Async agent launched successfully.\nagentId: ag-1',
                'call_agent',
            )
        )
    else:
        _launch(s)
    s._track_async_agents(_listed(*tasks))
    await s._handle_result_event(_result('I will keep watching'))
    s._parked_since = time.monotonic() - 61

    await s._maintain_parked_turn(time.monotonic())

    assert _stop_task_ids(sent) == expected
    # Every stop request precedes the stdin close that ends the run.
    assert order[-1] == 'close:park_bound'
    assert all(item.startswith('stop:') for item in order[:-1])
    assert len(order) == len(expected) + 1


async def test_park_bound_without_a_live_list_sends_no_stop_task():
    """An older CLI that never sends ``background_tasks_changed`` names
    no live task to stop; closing stdin stays the only terminator."""
    s = _session()
    _wire(s)
    sent = _capture_stdin(s)
    s._record_unfinished = AsyncMock()
    _launch(s)
    await s._handle_result_event(_result('I will keep watching'))
    s._parked_since = time.monotonic() - 61

    await s._maintain_parked_turn(time.monotonic())

    assert _stop_task_ids(sent) == []
    assert s._async_agents == {}


async def test_a_keep_alive_is_not_turn_activity():
    """A CLI waiting out background work after stdin closed sends one
    every 30s; it must tick the watchdog, not reset it."""
    s = _session()
    ticks: list[int] = []
    s._maybe_close_idle_turn = AsyncMock(side_effect=lambda: ticks.append(1))
    s._maybe_bump_updated_at = AsyncMock()
    s._handle_event = AsyncMock()
    s._wait_process_exit_after_close = AsyncMock(return_value=0)
    s._settle_missing_plan = AsyncMock()
    s._save_result = AsyncMock()
    s._emit_message = AsyncMock()
    s._proc = AsyncMock()
    s._proc.stdout.readline.side_effect = [b'{"type":"keep_alive"}\n', b'']
    s._proc.stdin = None
    before = s._last_activity_at

    await s._stream_output()

    assert ticks == [1]
    assert s._last_activity_at == before
    s._handle_event.assert_not_called()
