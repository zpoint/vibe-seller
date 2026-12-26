"""A chat's own scheduled jobs (the CLI's ``CronCreate``).

The events below are the shapes Claude Code emits in the chat's
stream-json session.
"""

import asyncio
import time

import pytest

from app.chat_channels.agent import SILENT, ChatAgentSession
from app.chat_channels.conversation import Conversation
from app.chat_channels.jobs import Jobs
from app.chat_channels.slots import evict_idle

pytestmark = pytest.mark.unit

_WAKE = {
    'type': 'command_lifecycle',
    'command_uuid': 'w1',
    'state': 'started',
    'wakeup_source': 'schedule_wakeup',
}
_END = {'type': 'command_lifecycle', 'command_uuid': 'w1', 'state': 'completed'}


def _text(text):
    content = [{'type': 'text', 'text': text}]
    return {'type': 'assistant', 'message': {'content': content}}


def _result(text):
    return {'type': 'result', 'result': text, 'is_error': False}


def _use(name, call, **arguments):
    block = {'type': 'tool_use', 'id': call, 'name': name, 'input': arguments}
    return {'type': 'assistant', 'message': {'content': [block]}}


def _done(call, structured=None):
    block = {'type': 'tool_result', 'tool_use_id': call, 'content': '{}'}
    return {
        'type': 'user',
        'message': {'content': [block]},
        'tool_use_result': structured,
    }


def _session():
    said, watched, taken, failed = [], [], [], []

    async def on_wake(text):
        said.append(text)

    async def on_task(task_id):
        watched.append(task_id)

    async def on_own_task(task_id):
        taken.append(task_id)

    async def on_wake_failed(category, error):
        failed.append(category)

    session = ChatAgentSession(
        token='vst_test',
        on_task=on_task,
        on_wake=on_wake,
        on_own_task=on_own_task,
        on_wake_failed=on_wake_failed,
        session_key='k',
        prompt='',
    )
    session.taken = taken
    session.failed = failed
    return session, said, watched


async def _feed(session, *events):
    for event in events:
        await session._handle_event(event)


async def test_what_a_scheduled_turn_says_goes_to_the_chat_once():
    session, said, _ = _session()
    await _feed(
        session, _WAKE, _text('they replied'), _result('they replied'), _END
    )
    assert said == ['they replied']


async def test_a_scheduled_turn_says_every_text_it_wrote():
    """Text written before a tool call is said too, not only the last
    block after the turn's last tool call."""
    session, said, _ = _session()
    await _feed(
        session,
        _WAKE,
        _text('Checking now.'),
        _use('CronList', 'c'),
        _done('c', {'jobs': []}),
        _text('They replied.'),
        _result('They replied.'),
        _END,
    )
    assert said == ['Checking now.\n\nThey replied.']


async def test_a_silent_block_inside_a_scheduled_turn_is_not_posted():
    session, said, _ = _session()
    await _feed(
        session,
        _WAKE,
        _text('Checking now.'),
        _text(SILENT),
        _result(SILENT),
        _END,
    )
    assert said == ['Checking now.']


async def test_a_message_answered_inside_a_scheduled_turn_is_its_reply():
    session, said, _ = _session()
    await _feed(session, _WAKE)
    session._reply = asyncio.get_running_loop().create_future()
    await _feed(session, _text('5, and no news'), _result('5, and no news'))
    await _feed(session, _END)
    assert session._reply.result() == '5, and no news'
    assert said == []


async def test_a_queued_message_does_not_lose_the_scheduled_turns_text():
    """The CLI sends no ``result`` for the scheduled turn then."""
    session, said, _ = _session()
    await _feed(session, _WAKE)
    session._reply = asyncio.get_running_loop().create_future()
    await _feed(session, _text('they replied'), _END)
    assert said == ['they replied']
    assert not session._reply.done()


async def test_a_scheduled_turns_own_tasks_are_not_reported_to_the_chat():
    session, _, watched = _session()
    create = 'mcp__vibe-seller__send_message'
    await _feed(session, _WAKE, _use(create, 'a', task_id='t1'), _done('a'))
    assert watched == []
    assert session.taken == ['t1']
    await _feed(session, _END, _use(create, 'b', task_id='t2'), _done('b'))
    assert watched == ['t2']


async def test_the_jobs_follow_the_cli_tools():
    session, _, _ = _session()
    await _feed(
        session,
        _use('CronCreate', 'a'),
        _done('a', {'id': 'j1', 'recurring': True}),
        _use('CronCreate', 'b'),
        _done('b', {'id': 'j2', 'recurring': False, 'nextFireAt': 0}),
    )
    assert set(session.jobs) == {'j1', 'j2'}
    assert session.jobs.prune()
    assert set(session.jobs) == {'j1'}
    await _feed(session, _use('CronDelete', 'c'), _done('c', {'id': 'j1'}))
    assert session.jobs == Jobs()


async def test_a_chat_with_a_job_keeps_its_process():
    class Session:
        stopped = False

        async def stop(self):
            self.stopped = True

    kept = Conversation('b', 'u', 't', 'slack', 'c', False)
    idle = Conversation('b', 'u', 't', 'slack', 'd', False)
    kept.jobs['j1'] = {'until': time.time() + 3600, 'prompt': 'check'}
    for conversation in (kept, idle):
        conversation.session = Session()
        conversation.last_used = time.monotonic() - 100_000
    await evict_idle([kept, idle])
    assert kept.session is not None
    assert idle.session is None


# A scheduled turn the model service failed, as the CLI (2.1.358) emits
# it: the error worded as a reply, an error result, then ``cancelled``.
_CANCELLED = {**_END, 'state': 'cancelled'}
_BILLING = 'API Error: 402 Insufficient balance'


def _error_text(text):
    return {**_text(text), 'error': 'unknown'}


def _error_result(text):
    return {'type': 'result', 'result': text, 'is_error': True}


def _retry(error, status):
    return {
        'type': 'system',
        'subtype': 'api_retry',
        'error': error,
        'error_status': status,
    }


async def test_a_failed_scheduled_turn_is_told_not_posted_raw():
    session, said, _ = _session()
    await _feed(
        session,
        _WAKE,
        _error_text(_BILLING),
        _error_result(_BILLING),
        _CANCELLED,
    )
    assert (said, session.failed) == ([], ['billing_error'])


async def test_a_failure_behind_a_queued_message_is_still_told():
    """No ``result`` comes for the scheduled turn then."""
    session, said, _ = _session()
    await _feed(session, _WAKE)
    session._reply = asyncio.get_running_loop().create_future()
    await _feed(session, _error_text(_BILLING), _CANCELLED)
    assert (said, session.failed) == ([], ['billing_error'])


async def test_a_run_ended_for_a_rejected_key_is_told():
    """The early stop ends the process: no result, no lifecycle end."""
    session, said, _ = _session()
    rejected = _retry('authentication_failed', 401)
    await _feed(session, _WAKE, rejected, rejected)
    await asyncio.sleep(0)  # the stop it scheduled
    await session._emit_process_done(return_code=-1)
    assert (said, session.failed) == ([], ['auth_failed'])


async def test_the_server_closing_a_session_is_not_a_failure():
    session, said, _ = _session()
    await _feed(session, _WAKE)
    await session.stop()
    await session._emit_process_done(return_code=0)
    assert (said, session.failed) == ([], [])


async def test_a_task_a_scheduled_turn_creates_is_read_back():
    session, _, watched = _session()
    create = 'mcp__vibe-seller__create_task'
    done = _done('a')
    done['message']['content'][0]['content'] = '{"task_id": "t9"}'
    await _feed(session, _WAKE, _use(create, 'a'), done)
    assert (watched, session.taken) == ([], ['t9'])


def test_the_same_failure_is_told_once_until_later():
    jobs = Jobs()
    assert jobs.tell('billing_error')
    assert not jobs.tell('billing_error')
    assert jobs.tell('auth_failed')
    jobs.told['billing_error'] -= 7 * 3600
    assert jobs.tell('billing_error')
