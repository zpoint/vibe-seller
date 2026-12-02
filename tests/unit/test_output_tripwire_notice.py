"""The output tripwire records a private path; it never stops the task.

User decision 2026-12-02: a tool result showing a vendor's private
path is logged (with the path) and shown to the user as ONE transcript
notice per kind per run (kind + vendor names, never the path). The
task keeps running — a string in output cannot tell a leak from a
mention, and stopping on mentions killed legitimate tasks.
"""

import asyncio
import json
import logging

import pytest

from app.ai.claude_backend import AgentSession
from app.ai.output_tripwire import PRIVATE_PATH_NOTICE
from app.ai.unseen_images import NOTICE_ROLE

pytestmark = pytest.mark.unit

ZINIAO_PATH = '/opt/vendor-data/ziniao/cache/key.json'
COOKIES_PATH = '/tmp/p13/Login Data'


def _session() -> AgentSession:
    """A real session whose transcript writes and stop are recorded."""
    s = AgentSession(
        task_id='abcdef12-0000-0000-0000-000000000000',
        prompt='p',
        mode='auto',
    )
    s.emitted = []
    s.stopped = False

    async def emit(role, content):
        s.emitted.append((role, content))

    async def stop():
        s.stopped = True

    s._emit_message = emit
    s.stop = stop
    return s


def _result(text: str, tool_use_id: str) -> dict:
    return {
        'type': 'user',
        'message': {
            'content': [
                {
                    'type': 'tool_result',
                    'tool_use_id': tool_use_id,
                    'content': text,
                }
            ]
        },
    }


def _run(session, *events):
    async def go():
        for ev in events:
            await session._scan_tool_results_tripwire(ev)
        # let any task a stop() would have scheduled run
        await asyncio.sleep(0)

    asyncio.run(go())


def test_a_hit_is_noticed_and_the_task_keeps_running(caplog):
    s = _session()
    with caplog.at_level(logging.WARNING):
        _run(s, _result(f'found {ZINIAO_PATH}', 't1'))

    assert not s.stopped
    assert s._fatal_error is None
    assert len(s.emitted) == 1
    role, content = s.emitted[0]
    assert role == NOTICE_ROLE
    body = json.loads(content)
    assert body['kind'] == PRIVATE_PATH_NOTICE
    assert body['source'] == 'vendor'
    assert body['vendor_name_en'] == 'Ziniao'
    assert body['vendor_name_zh'] == '紫鸟'
    # the path is in the server log, never in the transcript
    assert 'ziniao' not in content.lower().replace(
        body['vendor_name_en'].lower(), ''
    )
    assert 'vendor-data' not in content
    assert any('vendor-data/ziniao' in r.getMessage() for r in caplog.records)


def test_one_notice_per_kind_per_run():
    s = _session()
    _run(
        s,
        _result(f'a {ZINIAO_PATH}', 't1'),
        _result(f'again {ZINIAO_PATH}', 't2'),
        _result(f'db {COOKIES_PATH}', 't3'),
        _result(f'db again {COOKIES_PATH}', 't4'),
    )
    kinds = [json.loads(c)['source'] for _, c in s.emitted]
    assert kinds == ['vendor', 'profile_db']
    assert not s.stopped


def test_a_mention_free_result_records_nothing():
    s = _session()
    _run(s, _result('Inbox 12 unread, cookies policy accepted', 't1'))
    assert s.emitted == []


def test_a_guard_refused_call_is_not_noticed():
    # the guard's own deny names the path; the deny having worked is
    # not something a tool's output showed
    s = _session()
    s._guard_denied_tool_use_ids = {'t1'}
    _run(s, _result(f'Blocked: `{ZINIAO_PATH}` is private', 't1'))
    assert s.emitted == []


def test_every_kind_in_one_result_is_noticed():
    # one result showing two vendors' paths and a login database: each
    # kind is recorded, not just the first one found
    s = _session()
    _run(
        s,
        _result(
            f'{COOKIES_PATH} then {ZINIAO_PATH} then /opt/YueHuLian/cache/x',
            't1',
        ),
    )
    got = [
        (json.loads(c)['source'], json.loads(c).get('vendor_name_en'))
        for _, c in s.emitted
    ]
    assert got == [
        ('profile_db', None),
        ('vendor', 'Ziniao'),
        ('vendor', 'Yuehulian'),
    ]


def test_the_log_holds_the_text_around_the_match(caplog):
    # a report that names the vendor in prose long before the path:
    # the log's evidence is the text around the PATH, not the heading
    s = _session()
    text = 'Ziniao diagnostics\n' + 'x' * 300 + f'\nfound {ZINIAO_PATH}'
    with caplog.at_level(logging.WARNING):
        _run(s, _result(text, 't1'))
    lines = [r.getMessage() for r in caplog.records]
    assert any('vendor-data/ziniao/cache' in line for line in lines), lines
    assert not any('Ziniao diagnostics' in line for line in lines), lines
