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
