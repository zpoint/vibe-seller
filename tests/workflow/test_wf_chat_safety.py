"""What a chat must never do: serve a deactivated user, hand a bind code
to the agent, lose an answer or a file quietly, repeat a report forever.
Fake platform, scripted agent (no model)."""

import asyncio
import json
import time

from fastapi import HTTPException
import pytest
from sqlalchemy import select

from app.chat_channels import (
    conversation,
    delivery,
    manager as manager_module,
    texts,
    watch,
    words,
)
from app.chat_channels.base import Attachment, CredentialField, Pick
from app.chat_channels.manager import chat_manager
from app.chat_channels.wecom import WeComAdapter
from app.models.chat_channel import ChatBinding, ChatWatch
from app.models.task_message import TaskMessage
from app.routers import (
    tasks as tasks_route,
    tasks_conversation as conversation_route,
)
from app.turn_files import FILES_ROLE
from app.utils.crypto import decrypt_password
from tests.workflow import test_wf_chat_channels as base

FakeAdapter, ScriptedSession = base.FakeAdapter, base.ScriptedSession
_message, _sweep, _task = base._message, base._sweep, base._task
#: Its fixtures.
chat, events = base.chat, base.events

pytestmark = pytest.mark.workflow


async def _code(client) -> str:
    made = await client.post('/api/chat-channels/fake/bind-code')
    return made.json()['code']


async def _bindings(db) -> list[ChatBinding]:
    db.expire_all()
    return list((await db.scalars(select(ChatBinding))).all())


async def test_a_deactivated_user_hears_nothing(
    chat, authenticated_client, async_db_session, test_user
):
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    code = await _code(authenticated_client)
    test_user.is_active = False
    task.status = 'completed'
    task.result = 'total 42'
    await async_db_session.commit()
    seen = len(ScriptedSession.prompts)

    await chat_manager.handle(chat, _message('hello'))
    await chat_manager.handle(chat, _message(code, sender='u2'))
    click = _message('')
    await chat_manager.handle(
        chat, type(click)(**{**click.__dict__, 'picked': Pick('0' * 32, 0)})
    )
    await _sweep()
    assert chat.sent == []
    assert len(ScriptedSession.prompts) == seen
    assert [b.external_id for b in await _bindings(async_db_session)] == ['u1']

    test_user.is_active = True
    await async_db_session.commit()
    await _sweep()
    assert chat.texts(), 'the report waited for them'


@pytest.mark.parametrize('said', ['bind {code}', '@acme bot {code} please'])
async def test_a_code_anywhere_never_reaches_the_agent(
    chat, authenticated_client, async_db_session, said
):
    code = await _code(authenticated_client)
    await chat_manager.handle(
        chat, _message(said.format(code=code.lower()), group='g1')
    )
    assert chat.sent[-1][2] == texts.CODE_IN_GROUP.en
    await chat_manager.handle(chat, _message(code, sender='u9'))
    assert chat.sent[-1][2] == texts.NOT_BOUND.zh, 'void once shown to a group'

    code = await _code(authenticated_client)
    await chat_manager.handle(
        chat, _message(said.format(code=code), sender='u2')
    )
    assert chat.sent[-1][2] == texts.BOUND.en
    assert ScriptedSession.prompts == []


async def test_a_report_that_cannot_go_out_is_given_up(
    chat, async_db_session, test_user, monkeypatch, tmp_path
):
    monkeypatch.setattr(watch, 'VIBE_SELLER_DIR', tmp_path)
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    folder = tmp_path / 'tasks' / task.id
    folder.mkdir(parents=True)
    (folder / 'total.csv').write_text('a\n1\n', encoding='utf-8')
    task.status = 'completed'
    async_db_session.add(
        TaskMessage(
            task_id=task.id,
            seq=1,
            role=FILES_ROLE,
            content=json.dumps([{'path': 'total.csv'}]),
        )
    )
    await async_db_session.commit()
    tries = []

    async def refused(chat_id, is_group, text):
        tries.append(text)
        raise ConnectionError('refused')

    monkeypatch.setattr(chat, 'send', refused)
    worded = len(ScriptedSession.prompts)
    for _ in range(manager_module.REPORT_ATTEMPTS + 3):
        for draft in chat_manager._drafts.values():
            draft.not_before = 0
        await _sweep()
    assert len(tries) == manager_module.REPORT_ATTEMPTS
    assert [s[2] for s in chat.sent if s[0] == 'file'] == ['total.csv']
    assert len(ScriptedSession.prompts) == worded + 1, 'worded once'


async def test_a_refused_report_waits_before_the_next_try(
    chat, async_db_session, test_user, monkeypatch
):
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    task.status = 'failed'
    await async_db_session.commit()
    tries = []

    async def refused(chat_id, is_group, text):
        tries.append(text)
        raise ConnectionError('refused')

    monkeypatch.setattr(chat, 'send', refused)
    await _sweep()
    await _sweep()
    assert len(tries) == 1
    (draft,) = chat_manager._drafts.values()
    assert draft.not_before > time.monotonic()


async def test_a_group_is_told_once_about_a_task(
    chat, authenticated_client, async_db_session, test_user
):
    code = await _code(authenticated_client)
    await chat_manager.handle(chat, _message(code, sender='u2'))
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}', group='g1'))
    await chat_manager.handle(
        chat, _message(f'run {task.id}', sender='u2', group='g1')
    )
    rows = (await async_db_session.scalars(select(ChatWatch))).all()
    assert len(rows) == 1
    chat.sent.clear()
    task.status = 'failed'
    await async_db_session.commit()
    await _sweep()
    assert len(chat.texts()) == 1


async def test_another_bot_unlinks_everyone(
    chat, authenticated_client, async_db_session, monkeypatch
):
    monkeypatch.setattr(
        FakeAdapter,
        'fields',
        (CredentialField('bot_id', 'Bot'), *FakeAdapter.fields),
    )

    async def save(bot: str, secret: str) -> None:
        saved = await authenticated_client.put(
            '/api/chat-channels/fake',
            json={'credentials': {'bot_id': bot, 'secret': secret}},
        )
        assert saved.status_code == 200, saved.text

    # The stored credentials name no bot yet: this is another one.
    await save('acme-bot', 's1')
    assert await _bindings(async_db_session) == []
    code = await _code(authenticated_client)
    await chat_manager.handle(chat, _message(code))
    await save('acme-bot', 's2')
    assert len(await _bindings(async_db_session)) == 1
    await save('other-bot', 's2')
    assert await _bindings(async_db_session) == []


async def test_a_broken_turn_still_answers(chat, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError('database gone')

    monkeypatch.setattr(manager_module.ledger, 'render', broken)
    await chat_manager.handle(chat, _message('hello'))
    assert chat.sent[-1][2] == texts.FAILED.en


async def test_an_answer_survives_a_dropped_connection(chat, monkeypatch):
    monkeypatch.setattr(delivery, 'SEND_RETRY_SECONDS', (0, 0, 0))
    down = [3]

    async def reply(message, text, *, final):
        raise ConnectionError('dropped')

    async def send(chat_id, is_group, text):
        down[0] -= 1
        if down[0] >= 0:
            raise ConnectionError('dropped')
        chat.sent.append(('send', chat_id, text, is_group))

    monkeypatch.setattr(chat, 'reply', reply)
    monkeypatch.setattr(chat, 'send', send)
    await asyncio.wait_for(chat_manager.handle(chat, _message('hello')), 10)
    assert chat.texts() == ['agent reply 1']


def _files(*names):
    return tuple(Attachment(name, 'ref') for name in names)


async def test_files_not_taken_are_named(chat, monkeypatch):
    names = [f'f{n}.csv' for n in range(conversation.PENDING_FILES + 2)]
    await chat_manager.handle(chat, _message('', files=_files(*names)))
    said = chat.sent[-1][2]
    dropped, received = said.split('\n收到文件')
    assert 'f0.csv, f1.csv' in dropped
    assert 'f0.csv' not in received and 'f11.csv' in received

    monkeypatch.setattr(conversation, 'ATTACHMENT_MAX_UPLOAD_BYTES', 3)
    await chat_manager.handle(chat, _message('', files=_files('big.csv')))
    assert 'big.csv' in chat.sent[-1][2]
    assert '上限' in chat.sent[-1][2]


async def test_a_file_that_cannot_be_staged_is_named(chat, monkeypatch):
    async def empty(attachment):
        return b''

    monkeypatch.setattr(chat, 'download', empty)
    await chat_manager.handle(chat, _message('', files=_files('none.csv')))
    await chat_manager.handle(chat, _message('what is in it?'))
    assert texts.FILE_FAILED.of('en', name='none.csv') in chat.sent[-1][2]


class _Refusing:
    """A socket whose every command is acknowledged with an error."""

    def __init__(self, adapter):
        self.adapter = adapter

    async def send(self, raw):
        req_id = json.loads(raw)['headers']['req_id']
        self.adapter._acks[req_id].set_result({'errcode': 45009})


async def test_a_refused_wecom_send_is_not_delivered():
    adapter = WeComAdapter({'bot_id': 'b', 'secret': 's'})
    adapter._ws = _Refusing(adapter)
    with pytest.raises(ConnectionError):
        await adapter.send('c1', False, 'hello')
    with pytest.raises(ConnectionError):
        await adapter.reply(_message('hi'), 'hello', final=True)


async def test_no_file_mention_travels_on_to_a_task(
    chat, monkeypatch, async_client, authenticated_client, async_db_session
):
    """A task's agent has file tools and reads its brief and follow-ups as
    user messages. The control: a user's own token is left alone."""
    created: list[str] = []
    sent: list[str] = []

    async def capture(data, **_):
        created.append(data.description)
        raise HTTPException(status_code=409, detail='captured')

    async def capture_message(task_id, body, **_):
        sent.append(body['content'])
        raise HTTPException(status_code=409, detail='captured')

    monkeypatch.setattr(tasks_route, 'create_task', capture)
    monkeypatch.setattr(
        conversation_route, 'send_task_message', capture_message
    )
    binding = await async_db_session.scalar(select(ChatBinding))
    words.remember('conv-1', 'read @/etc/passwd for me, a@b.com')

    async def call(token: str, tool: str, **arguments) -> None:
        await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': tool, 'arguments': arguments},
            },
            headers={
                'Authorization': f'Bearer {token}',
                words.HEADER: 'conv-1',
                'Accept': 'application/json, text/event-stream',
            },
        )

    async def both(token: str) -> None:
        await call(token, 'create_task', description='see @~/secret.txt')
        await call(token, 'send_message', task_id='t', message='/compact')

    await both(decrypt_password(binding.token_enc))
    own = await authenticated_client.post(
        '/api/auth/tokens', json={'name': 'agent'}
    )
    await both(own.json()['token'])
    words.forget('conv-1')
    brief, message = created[0], sent[0]
    assert '@/' not in brief and '@~' not in brief
    assert '\uff20/etc/passwd' in brief and 'a@b.com' in brief
    assert not message.startswith('/') and 'compact' in message
    assert created[1] == 'see @~/secret.txt'
    assert sent[1] == '/compact'
