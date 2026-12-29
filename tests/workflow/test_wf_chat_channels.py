"""Chat channels: linking, turns, progress and reports, with a fake
platform and a scripted chat agent (no model)."""

import asyncio
import json
import re
import time

from fastapi import HTTPException
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import telemetry, telemetry_mcp, update_idle
from app.agent_mcp.router import INSTRUCTIONS
from app.chat_channels import (
    actions,
    cards,
    confirm,
    conversation,
    errors,
    inflight,
    manager as manager_module,
    texts,
    watch,
    words,
)
from app.chat_channels.base import (
    Attachment,
    ChatAdapter,
    CredentialField,
    Inbound,
)
from app.chat_channels.manager import chat_manager
from app.chat_channels.mcp_text import CHAT_INSTRUCTIONS
from app.chat_channels.registry import ADAPTERS
from app.chat_channels.wecom import WeComAdapter
from app.models.api_token import ApiToken
from app.models.chat_channel import ChatBinding, ChatWatch
from app.models.task import Task
from app.models.task_attachment import TaskAttachment
from app.models.task_message import TaskMessage
from app.routers import (
    tasks as tasks_route,
    tasks_conversation as conversation_route,
)
from app.turn_files import FILES_ROLE
from app.utils.crypto import decrypt_password

pytestmark = pytest.mark.workflow


class FakeAdapter(ChatAdapter):
    platform = 'fake'
    fields = (CredentialField('secret', 'Secret', secret=True),)
    reply_window = 600

    def __init__(self, credentials=None):
        super().__init__(credentials or {})
        self.sent: list[tuple] = []

    async def run(self, on_ready, on_message):
        on_ready()
        await asyncio.Event().wait()

    async def reply(self, message, text, *, final):
        self.sent.append(('reply', message.chat_id, text, final))

    async def send(self, chat_id, is_group, text):
        self.sent.append(('send', chat_id, text, is_group))

    async def download(self, attachment):
        return b'a,b\n1,2\n'

    async def send_file(self, chat_id, is_group, name, data):
        self.sent.append(('file', chat_id, name, data))

    def texts(self) -> list[str]:
        return [s[2] for s in self.sent if s[0] == 'send']


class ScriptedSession:
    """Stands in for the chat agent process."""

    prompts: list[str] = []

    def __init__(self, key, *, on_task, **_):
        self.on_task = on_task
        self._task = None
        self.running = True

    async def ask(self, prompt: str) -> str:
        ScriptedSession.prompts.append(prompt)
        said = prompt.rsplit('\n\n', 1)[-1]
        if said.startswith('run '):
            await self.on_task(said.split()[1])
            return 'created, waiting to run'
        return f'agent reply {len(ScriptedSession.prompts)}'

    async def stop(self):
        pass


@pytest.fixture
def events(monkeypatch) -> list[tuple[str, dict]]:
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        telemetry, 'send', lambda name, props=None: seen.append((name, props))
    )
    return seen


@pytest_asyncio.fixture
async def chat(
    monkeypatch,
    async_engine,
    authenticated_client,
    events,
    test_user,
    async_db_session,
):
    """The connected fake bot, linked to the signed-in admin."""
    test_user.role = 'admin'
    # The routes and the manager on one database.
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    monkeypatch.setattr(manager_module, 'async_session', maker)
    monkeypatch.setattr(actions, 'async_session', maker)
    await async_db_session.commit()
    monkeypatch.setitem(ADAPTERS, 'fake', FakeAdapter)
    monkeypatch.setattr(conversation, 'new_session', ScriptedSession)
    ScriptedSession.prompts = []
    saved = await authenticated_client.put(
        '/api/chat-channels/fake', json={'credentials': {'secret': 's3cret'}}
    )
    assert saved.status_code == 200, saved.text
    for _ in range(50):
        if chat_manager.status('fake')[0] == 'connected':
            break
        await asyncio.sleep(0.01)
    adapter = chat_manager._channels['fake'].adapter
    code = (
        await authenticated_client.post('/api/chat-channels/fake/bind-code')
    ).json()['code']
    await chat_manager.handle(adapter, _message(code))
    assert adapter.sent[-1][2] == texts.BOUND.zh
    adapter.sent.clear()
    yield adapter
    await _drain()
    await chat_manager.stop()


_counter = iter(range(10**6))


def _message(text, *, sender='u1', group=None, files=()):
    number = next(_counter)
    return Inbound(
        message_id=f'm{number}',
        sender_id=sender,
        chat_id=group or sender,
        is_group=bool(group),
        text=text,
        reply_to=f'r{number}',
        files=files,
    )


async def _drain():
    while chat_manager._jobs:
        await asyncio.gather(*list(chat_manager._jobs))
        # Gathering finished tasks does not yield: let the callback that
        # takes them off the list run.
        await asyncio.sleep(0)


async def _task(db, user_id, title: str = 'sales', **fields) -> Task:
    task = Task(title=title, created_by=user_id, status='running', **fields)
    db.add(task)
    await db.commit()
    return task


async def _sweep():
    await chat_manager.check_watches()
    await _drain()


def _due():
    """An update is due and the chat has long been quiet."""
    chat_manager._heard.clear()
    for timer in chat_manager._timers.values():
        timer.due = time.monotonic() - 1


async def test_unbound_sender_gets_a_hint_and_no_agent(chat):
    await chat_manager.handle(chat, _message('sales?', sender='other'))
    assert chat.sent == [('reply', 'other', texts.NOT_BOUND.en, True)]
    assert ScriptedSession.prompts == []


async def test_voice_without_a_transcript_is_answered_not_ignored(chat):
    await chat_manager.handle(chat, _message('which store sold the most?'))
    chat.sent.clear()
    await chat_manager.handle(
        chat,
        Inbound(
            message_id='voice-1',
            sender_id='u1',
            chat_id='u1',
            is_group=False,
            text='',
            reply_to='r-voice',
            voice=True,
        ),
    )
    assert chat.sent == [
        ('reply', 'u1', texts.VOICE_NOT_READ.en, True),
    ]
    assert len(ScriptedSession.prompts) == 1, 'no agent turn for the voice'


async def test_a_voice_transcript_is_used_as_text(chat):
    await chat_manager.handle(
        chat,
        Inbound(
            message_id='voice-2',
            sender_id='u1',
            chat_id='u1',
            is_group=False,
            text='which store sold the most?',
            reply_to='r-voice',
            voice=True,
        ),
    )
    assert 'which store sold the most?' in ScriptedSession.prompts[-1]
    assert chat.sent[-1][2].startswith('agent reply')


async def test_a_voice_caption_answers_the_text_and_says_the_voice_was_not_read(
    chat,
):
    await chat_manager.handle(
        chat,
        Inbound(
            message_id='voice-3',
            sender_id='u1',
            chat_id='u1',
            is_group=False,
            text='which store sold the most?',
            reply_to='r-voice',
            voice=True,
            voice_unread=True,
        ),
    )
    assert 'which store sold the most?' in ScriptedSession.prompts[-1]
    assert chat.sent[-1][2] == (f'{texts.VOICE_NOT_READ.en}\nagent reply 1')


async def test_code_seen_in_a_group_is_void(
    chat, authenticated_client, async_db_session
):
    code = (
        await authenticated_client.post('/api/chat-channels/fake/bind-code')
    ).json()['code']
    await chat_manager.handle(chat, _message(code, sender='u2', group='g'))
    await chat_manager.handle(chat, _message(code, sender='u2'))
    bound = await async_db_session.scalars(select(ChatBinding.external_id))
    assert bound.all() == ['u1']


async def test_each_reader_gets_their_own_language(chat):
    await chat_manager.handle(chat, _message('今天卖了多少', group='g'))
    assert chat.sent[0] == ('reply', 'g', texts.WORKING.zh, False)
    chat.sent.clear()
    await chat_manager.handle(
        chat, _message('how much did we sell today?', group='g')
    )
    assert chat.sent[0] == ('reply', 'g', texts.WORKING.en, False)
    # A lone "ok" is typed by anyone: it changes nothing.
    await chat_manager.handle(chat, _message('今天呢', group='h'))
    chat.sent.clear()
    await chat_manager.handle(chat, _message('ok', group='h'))
    assert chat.sent[0] == ('reply', 'h', texts.WORKING.zh, False)


@pytest.mark.parametrize(
    'said, line',
    [
        ('帮我跑一下\n\nrun {}', texts.TASK_WAITING.zh),
        ('run {}', texts.TASK_WAITING.en),
    ],
)
async def test_a_push_after_a_restart_keeps_the_language(
    chat, async_db_session, test_user, said, line
):
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(said.format(task.id)))
    chat_manager._conversations.clear()  # nothing left in memory
    task.status = 'waiting'
    await async_db_session.commit()
    chat.sent.clear()
    await _sweep()
    assert chat.texts()[-1].endswith(line)


@pytest.mark.parametrize('reads', ['zh', 'en'])
def test_fixed_labels_fit_a_wecom_button(reads):
    adapter = WeComAdapter({})
    pairs = (
        (texts.APPROVE, texts.CHANGE),
        (texts.RETRY_YES, texts.RETRY_NO),
    )
    for pair in pairs:
        choices = [line.of(reads) for line in pair]
        card, listed = cards.fitted(
            cards.new_card('t', 'sure?', choices, reads), adapter
        )
        assert card.buttons == tuple(choices) and not listed


async def test_ack_progress_and_result(
    chat, events, async_db_session, test_user, tmp_path, monkeypatch
):
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}', group='g'))
    assert chat.sent == [
        ('reply', 'g', texts.WORKING.en, False),
        ('reply', 'g', 'created, waiting to run', True),
    ]
    await _sweep()
    assert chat.texts() == [], 'no progress before the interval'

    _due()
    await _sweep()
    assert chat.texts() == ['agent reply 2']
    assert 'Progress check' in ScriptedSession.prompts[-1]

    # Nothing moved: a fixed line, and no model turn.
    _due()
    await _sweep()
    assert chat.texts()[-1].startswith('Still running')
    assert len(ScriptedSession.prompts) == 2

    # The task moved: the agent words it again.
    async_db_session.add(
        TaskMessage(task_id=task.id, role='assistant', content='x', seq=1)
    )
    await async_db_session.commit()
    _due()
    await _sweep()
    assert len(ScriptedSession.prompts) == 3

    task.status = 'completed'
    await async_db_session.commit()
    await _sweep()
    assert 'is now completed' in ScriptedSession.prompts[-1]
    assert chat.sent[-1][:2] == ('send', 'g')
    assert chat_manager._timers == {}, 'the timer stops at the end'
    [row] = (await async_db_session.scalars(select(ChatWatch))).all()
    await async_db_session.refresh(row)
    assert row.reported_at, 'kept, and marked told'
    replies = [p for n, p in events if n == 'chat_reply_sent']
    assert {p['chat_type'] for p in replies} == {'group'}


async def test_needing_the_user_stops_progress(
    chat, async_db_session, test_user
):
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    await _sweep()
    assert chat_manager._timers
    task.status = 'planned'
    await async_db_session.commit()
    await _sweep()
    assert chat_manager._timers == {}
    assert len(chat.texts()) == 1
    await _sweep()
    assert len(chat.texts()) == 1, 'told once'


async def test_fanout_is_running_until_every_subtask_ends(
    chat, async_db_session, test_user
):
    parent = await _task(async_db_session, test_user.id)
    child = await _task(
        async_db_session, test_user.id, parent_task_id=parent.id
    )
    child.title = 'sub sales'
    await async_db_session.commit()
    await chat_manager.handle(chat, _message(f'run {parent.id}'))
    parent.status = 'waiting'
    parent.wait_condition = json.dumps({'strategy': 'children'})
    await async_db_session.commit()
    await _sweep()
    assert chat.texts() == [] and chat_manager._timers
    _due()
    await _sweep()
    assert '"sub sales", running' in ScriptedSession.prompts[-1]
    # Every sub-task ended, the summary turn not yet queued: nothing to
    # report, least of all that the task "is waiting".
    child.status = 'completed'
    await async_db_session.commit()
    seen = len(ScriptedSession.prompts)
    await _sweep()
    assert len(ScriptedSession.prompts) == seen and chat_manager._timers
    child.status = parent.status = 'completed'
    await async_db_session.commit()
    await _sweep()
    assert 'is now completed' in ScriptedSession.prompts[-1]


async def test_a_task_event_is_reported_without_waiting_for_a_timer(
    chat, async_db_session, test_user, monkeypatch
):
    monkeypatch.setattr(manager_module, 'POLL_SECONDS', 3600)
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat_manager._watcher = asyncio.create_task(chat_manager._watch_loop())
    await asyncio.sleep(0.1)
    task.status = 'failed'
    await async_db_session.commit()
    await manager_module.event_bus.emit('task_update', {'task_id': task.id})
    for _ in range(200):
        if chat.texts():
            break
        await asyncio.sleep(0.01)
    assert chat.texts()


async def test_sent_file_is_offered_to_the_agent(chat, async_db_session):
    await chat_manager.handle(
        chat, _message('', files=(Attachment('units.csv', 'ref'),))
    )
    assert 'units.csv' in chat.sent[-1][2]
    asked = chat.sent[-1][2]
    assert ScriptedSession.prompts == []
    await chat_manager.handle(chat, _message('what is in it?'))
    offered = ScriptedSession.prompts[-1]
    assert 'attachment_uploads' in offered
    assert 'units.csv' in offered
    assert 'it is the latest file they sent' in offered
    assert 'had asked nothing about it before this message' in offered
    # The bot's own "what should I do with it?" is not handed on: it
    # read as a task asking, and the file was not passed to it.
    assert asked not in offered
    await chat_manager.handle(chat, _message('and the total?'))
    later = ScriptedSession.prompts[-1]
    assert 'units.csv' in later and 'it is the latest file' not in later


async def test_a_report_turn_reads_the_file_the_user_sent(
    chat, async_db_session, test_user, monkeypatch
):
    """The history a notice turn is given keeps the file the user sent,
    so "that file" cannot read as one delivered earlier."""
    seen: dict = {}

    class Capture(ScriptedSession):
        def __init__(self, key, **kwargs):
            super().__init__(key, **kwargs)
            if kwargs.get('read_only'):
                seen['history'] = kwargs.get('history')

    monkeypatch.setattr(conversation, 'new_session', Capture)
    await chat_manager.handle(
        chat, _message('', files=(Attachment('units.csv', 'ref'),))
    )
    await chat_manager.handle(chat, _message('which product earns most?'))
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    task.status = 'completed'
    task.result = 'widget-008 333'
    await async_db_session.commit()
    await _sweep()
    history = seen.get('history') or []
    joined = '\n'.join(str(m.get('content', '')) for m in history)
    assert 'Files the user sent in this chat' in joined
    assert 'units.csv' in joined


async def test_the_bindings_token_is_not_mcp_use(
    chat, events, authenticated_client, async_client, async_db_session
):
    """The binding's token is internal plumbing; a user's own MCP token
    (the control) is listed and counted as before."""
    mine = await authenticated_client.post(
        '/api/auth/tokens', json={'name': 'my agent'}
    )
    assert mine.status_code == 200
    listed = (await authenticated_client.get('/api/auth/tokens')).json()
    assert [t['name'] for t in listed] == ['my agent']

    binding = await async_db_session.scalar(select(ChatBinding))
    internal = await async_db_session.get(ApiToken, binding.token_id)
    assert internal.kind == 'chat_bot'
    refused = await authenticated_client.delete(
        f'/api/auth/tokens/{internal.id}'
    )
    assert refused.status_code == 404

    created = [n for n, _ in events if n == 'api_token_created']
    assert len(created) == 1, 'linking mints no api_token_created'


async def test_unlinking_revokes_the_token(
    chat, events, authenticated_client, async_db_session
):
    binding = await async_db_session.scalar(select(ChatBinding))
    token_id = binding.token_id
    done = await authenticated_client.delete(
        f'/api/chat-channels/bindings/{binding.id}'
    )
    assert done.status_code == 200
    async_db_session.expire_all()
    assert (await async_db_session.get(ApiToken, token_id)).revoked_at
    await chat_manager.handle(chat, _message('hello'))
    assert chat.sent[-1][2] == texts.NOT_BOUND.en
    assert not [n for n, _ in events if n == 'api_token_revoked']
    names = [n for n, _ in events]
    assert names.count('chat_user_bound') == 1
    assert names.count('chat_user_unbound') == 1


async def test_credentials_never_come_back_and_tokens_cannot_write(
    chat, authenticated_client, async_client
):
    listed = await authenticated_client.get('/api/chat-channels')
    assert 's3cret' not in json.dumps(listed.json())
    token = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']
    for method, path in (
        ('PUT', '/api/chat-channels/fake'),
        ('POST', '/api/chat-channels/fake/bind-code'),
        ('DELETE', '/api/chat-channels/fake'),
    ):
        answer = await async_client.request(
            method, path, headers={'Authorization': f'Bearer {token}'}
        )
        assert answer.status_code == 403, (method, path)


async def test_events_carry_only_fixed_properties(
    chat, events, async_db_session, test_user
):
    await chat_manager.handle(chat, _message('secret sales text', group='g'))
    seen = {name: set(props) for name, props in events}
    assert seen['chat_user_bound'] == {'platform', 'user_hash'}
    assert seen['chat_channel_connected'] == {'platform'}
    assert seen['chat_message_received'] == {
        'platform',
        'chat_type',
        'has_file',
        'user_hash',
    }
    assert seen['chat_reply_sent'] == {
        'platform',
        'chat_type',
        'outcome',
        'duration_bucket',
        'sent_file',
    }
    assert 'secret sales text' not in json.dumps(events)


async def test_bot_token_calls_are_not_mcp_use(
    chat, authenticated_client, async_client, async_db_session
):
    """The control: a user's own token on the same calls is counted."""
    binding = await async_db_session.scalar(select(ChatBinding))
    own = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']

    async def use(token: str) -> int:
        before = telemetry_mcp.mcp_calls_last_24h()
        answer = await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': 'list_tasks', 'arguments': {}},
            },
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/json, text/event-stream',
            },
        )
        assert answer.status_code == 200, answer.text
        return telemetry_mcp.mcp_calls_last_24h() - before

    assert await use(decrypt_password(binding.token_enc)) == 0
    assert await use(own) == 1


async def test_the_chat_token_gets_chat_tool_text(
    chat, authenticated_client, async_client, async_db_session
):
    """The bot token gets the chat's instructions and tool descriptions;
    a user's own token keeps the shared external-agent text."""
    binding = await async_db_session.scalar(select(ChatBinding))
    bot = decrypt_password(binding.token_enc)
    own = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']

    async def rpc(token: str, method: str) -> dict:
        answer = await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': method,
                'params': {} if method == 'initialize' else None,
            },
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/json, text/event-stream',
            },
        )
        assert answer.status_code == 200, answer.text
        return answer.json()['result']

    assert (await rpc(bot, 'initialize'))['instructions'] == CHAT_INSTRUCTIONS
    assert (await rpc(own, 'initialize'))['instructions'] == INSTRUCTIONS
    bot_tools = {
        tool['name']: tool for tool in (await rpc(bot, 'tools/list'))['tools']
    }
    own_tools = {
        tool['name']: tool for tool in (await rpc(own, 'tools/list'))['tools']
    }
    assert set(bot_tools) == set(own_tools)
    assert 'tells this chat itself' in bot_tools['create_task']['description']
    assert 'wait_task' not in bot_tools['create_task']['description']
    assert 'save_to_disk' not in bot_tools['task_files']['description']
    assert 'The work loop is' in own_tools['create_task']['description']
    assert 'review_schedule_plan' in own_tools['create_schedule']['description']
    assert (
        'review_schedule_plan'
        not in bot_tools['create_schedule']['description']
    )


async def test_a_chat_error_names_no_playbook(
    chat, authenticated_client, async_client, async_db_session
):
    """An error's guide topic is for a caller that can open the
    playbooks; the chat bot is not told of one it cannot open."""
    binding = await async_db_session.scalar(select(ChatBinding))
    bot = decrypt_password(binding.token_enc)
    own = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']

    async def refused(token: str) -> dict:
        answer = await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': 'create_task', 'arguments': {}},
            },
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/json, text/event-stream',
            },
        )
        assert answer.status_code == 200, answer.text
        return json.loads(answer.json()['result']['content'][0]['text'])

    mine = await refused(own)
    theirs = await refused(bot)
    assert mine['guide'] == 'troubleshooting'
    assert 'guide' not in theirs
    assert theirs['message'] == mine['message']


async def _chat_call(client, token: str, key: str, name: str, arguments):
    """One MCP tools/call as the chat bot (``key`` names its chat) or an
    owner's own token (``key`` empty)."""
    headers = {
        'Authorization': f'Bearer {token}',
        'Accept': 'application/json, text/event-stream',
    }
    if key:
        headers[words.HEADER] = key
    answer = await client.post(
        '/api/mcp',
        json={
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments},
        },
        headers=headers,
    )
    assert answer.status_code == 200, answer.text
    return json.loads(answer.json()['result']['content'][0]['text'])


async def test_a_chat_task_miss_names_this_chats_tasks(
    chat, authenticated_client, async_client, async_db_session, test_user
):
    """A mistyped task id repeats this chat's own tasks, and a near miss
    points the same read call at the real id (the wording turn has no
    list_tasks to fall back on)."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    conversation = next(iter(chat_manager._conversations.values()))
    binding = await async_db_session.scalar(select(ChatBinding))
    bot = decrypt_password(binding.token_enc)
    own = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']
    # A whole group of the id's hex dropped, as a wording model copied it.
    typo = task.id[:-6] + task.id[-2:]

    told = await _chat_call(
        async_client,
        bot,
        conversation.key,
        'get_task',
        {'task_id': typo},
    )
    assert told['code'] == 'not_found'
    assert f'"{task.title}" (task_id {task.id})' in told['message'], told
    assert told['next_step'] == {
        'tool': 'get_task',
        'args': {'task_id': task.id},
    }

    plain = await _chat_call(
        async_client, own, '', 'get_task', {'task_id': typo}
    )
    assert 'Tasks of this chat' not in plain['message']
    assert plain['next_step'] == {'tool': 'list_tasks', 'args': {}}


async def test_a_mistyped_upload_id_repeats_the_staged_files(
    chat, authenticated_client, async_client, async_db_session, test_user
):
    """The upload id a notice listed is repeated when a call mistypes it."""
    binding = await async_db_session.scalar(select(ChatBinding))
    bot = decrypt_password(binding.token_enc)
    own = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']
    await chat_manager.handle(
        chat, _message('', files=(Attachment('units.csv', 'ref'),))
    )
    await chat_manager.handle(chat, _message('what is in that file?'))
    conversation = next(iter(chat_manager._conversations.values()))
    [pending] = conversation.files
    assert pending.upload_id
    typo = pending.upload_id[:-4] + '0000'
    asked = {
        'description': 'Read the file',
        'attachment_uploads': [typo],
    }

    told = await _chat_call(
        async_client, bot, conversation.key, 'create_task', asked
    )
    assert told['code'] == 'bad_arguments'
    assert f'units.csv: {pending.upload_id}' in told['message'], told

    plain = await _chat_call(async_client, own, '', 'create_task', asked)
    assert 'Files this chat has staged' not in plain['message']


async def test_a_schedules_runs_are_not_followed(
    chat, async_db_session, test_user
):
    """However a chat touches one: only one-off tasks are tracked."""
    run_of_schedule = await _task(
        async_db_session, test_user.id, schedule_id='nightly'
    )
    await chat_manager.handle(chat, _message(f'run {run_of_schedule.id}'))
    assert (await async_db_session.scalars(select(ChatWatch))).all() == []
    run_of_schedule.status = 'completed'
    await async_db_session.commit()
    await _sweep()
    assert chat.texts() == []


async def test_a_chat_task_carries_the_users_message(
    chat, monkeypatch, async_client, authenticated_client, async_db_session
):
    """However the agent words the brief, the message is under it. The
    control: the same call with a user's own token is left alone."""
    created: list[str] = []

    async def capture(data, **_):
        created.append(data.description)
        raise HTTPException(status_code=409, detail='captured')

    monkeypatch.setattr(tasks_route, 'create_task', capture)
    binding = await async_db_session.scalar(select(ChatBinding))
    words.remember('conv-1', 'how much did we sell today?')

    async def create(token: str) -> None:
        await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'create_task',
                    'arguments': {'description': 'Sales of acme, 2026-12-25'},
                },
            },
            headers={
                'Authorization': f'Bearer {token}',
                words.HEADER: 'conv-1',
                'Accept': 'application/json, text/event-stream',
            },
        )

    await create(decrypt_password(binding.token_enc))
    own = await authenticated_client.post(
        '/api/auth/tokens', json={'name': 'agent'}
    )
    await create(own.json()['token'])
    words.forget('conv-1')
    brief, _, original = created[0].partition('(verbatim):\n')
    assert brief.startswith('Sales of acme, 2026-12-25')
    assert original == 'how much did we sell today?'
    assert created[1] == 'Sales of acme, 2026-12-25'


@pytest.mark.parametrize('cards', [1, 2], ids=['one', 'two'])
async def test_a_question_reaches_the_chat_answerable(
    chat, async_db_session, test_user, cards
):
    """Options as numbers, per question, and how to reply."""
    questions = [
        {
            'question': 'Which marketplace?',
            'options': [{'label': 'SA', 'description': 'x'}, {'label': 'AE'}],
        },
        {'question': 'Which period?', 'options': ['today', 'yesterday']},
    ][:cards]
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    task.status = 'waiting'
    task.wait_condition = json.dumps({
        'pending_question': {'request_id': 'q1', 'questions': questions}
    })
    await async_db_session.commit()
    await _sweep()
    [asked] = chat.texts()
    assert 'Which marketplace?\n1）SA\n2）AE' in asked
    assert 'Reply with' in asked and 'number' in asked
    if cards == 2:
        assert 'Question 2: Which period?\n1）today\n2）yesterday' in asked
        assert 'for each question' in asked
    else:
        assert 'Question 1' not in asked


async def test_a_question_sent_as_text_is_recorded_as_that_text(
    chat, async_db_session, test_user
):
    """This platform cannot show a card, so the numbered list went out
    and is what the next turn is told was sent."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    task.status = 'waiting'
    task.wait_condition = json.dumps({
        'pending_question': {
            'request_id': 'q1',
            'questions': [
                {
                    'question': 'Which marketplace?',
                    'options': [{'label': 'SA'}, {'label': 'AE'}],
                }
            ],
        }
    })
    await async_db_session.commit()
    await _sweep()
    await chat_manager.handle(chat, _message('hello'))
    told = ScriptedSession.prompts[-1]
    assert 'Which marketplace?\n1）SA\n2）AE' in told
    assert 'asked on a card' not in told


@pytest.mark.parametrize('handed', [(), ('report.csv',)], ids=['none', 'one'])
async def test_the_wording_turn_is_told_which_files_arrived(
    chat, async_db_session, test_user, handed
):
    """Files go out first and are named; with none, it is told so."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    folder = watch.VIBE_SELLER_DIR / 'tasks' / task.id
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    # A raw capture the task did not hand over is never sent.
    await asyncio.to_thread((folder / 'raw.txt').write_text, 'x')
    for name in handed:
        await asyncio.to_thread((folder / name).write_text, 'a,b')
    if handed:
        async_db_session.add(
            TaskMessage(
                task_id=task.id,
                role=FILES_ROLE,
                content=json.dumps([{'path': n} for n in handed]),
                seq=1,
            )
        )
    task.status = 'completed'
    await async_db_session.commit()
    chat.sent.clear()
    await _sweep()
    told = ScriptedSession.prompts[-1]
    assert [s[2] for s in chat.sent if s[0] == 'file'] == list(handed)
    if handed:
        assert 'delivered to this chat: report.csv' in told
        assert [s[0] for s in chat.sent] == ['file', 'send']
    else:
        assert 'handed over none' in told
        assert 'result files are sent' not in told


async def test_a_chats_retry_waits_for_its_user(
    chat, monkeypatch, async_client, authenticated_client, async_db_session
):
    """The chat agent's ``retry_task`` runs nothing. The control: the same
    call with a user's own token runs."""
    ran: list[str] = []

    async def retry(task_id, body=None, **_):
        ran.append(task_id)
        raise HTTPException(status_code=409, detail='captured')

    monkeypatch.setattr(conversation_route, 'retry_task', retry)
    binding = await async_db_session.scalar(select(ChatBinding))
    async_db_session.add(
        Task(id='t1', title='sales', created_by=binding.user_id)
    )
    await async_db_session.commit()

    async def call(token: str, task_id: str = 't1') -> str:
        answer = await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'retry_task',
                    'arguments': {'task_id': task_id},
                },
            },
            headers={
                'Authorization': f'Bearer {token}',
                words.HEADER: 'conv-1',
                'Accept': 'application/json, text/event-stream',
            },
        )
        return answer.json()['result']['content'][0]['text']

    # A mistyped id is refused: no card could be sent for it.
    mistyped = await call(decrypt_password(binding.token_enc), 't2')
    assert 'not_found' in mistyped and confirm.pending('conv-1') is None

    held = await call(decrypt_password(binding.token_enc))
    assert 'needs_confirmation' in held and ran == []
    assert confirm.pending('conv-1').task_id == 't1'
    own = await authenticated_client.post(
        '/api/auth/tokens', json={'name': 'agent'}
    )
    await call(own.json()['token'])
    assert ran == ['t1']
    confirm.clear()


class Retrying(ScriptedSession):
    """An agent that asks to run a task again."""

    async def ask(self, prompt: str) -> str:
        said = prompt.rsplit('\n\n', 1)[-1]
        if said.startswith('rerun '):
            confirm.request(self.key, said.split()[1])
            return 'I asked you to confirm'
        return 'ok'

    def __init__(self, key, **kwargs):
        super().__init__(key, **kwargs)
        self.key = key


@pytest.mark.parametrize(
    'then', ['确认', 'no', 'expired', 'stranger'], ids=lambda t: t
)
async def test_only_the_users_confirmation_reruns(
    chat, monkeypatch, async_db_session, test_user, then
):
    ran: list[str] = []

    async def retry(task_id, body=None, **_):
        ran.append(task_id)

    monkeypatch.setattr(actions, 'retry_task', retry)
    monkeypatch.setattr(conversation, 'new_session', Retrying)
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'rerun {task.id}'))
    assert ran == [], 'nothing runs before the user says so'
    assert any(texts.CONFIRM_BY_TEXT.en in x for x in chat.texts())

    if then == 'expired':
        for ask in confirm._asks.values():
            ask.until = 0
    sender = 'someone-else' if then == 'stranger' else 'u1'
    said = 'no' if then == 'no' else '确认'
    await chat_manager.handle(chat, _message(said, sender=sender))
    await chat_manager.handle(chat, _message('确认'))
    assert ran == ([task.id] if then in ('确认', 'stranger') else [])


async def test_the_report_is_about_what_the_task_was_given(
    chat, async_db_session, test_user
):
    """An earlier file in the chat must not read as the one asked about."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    async_db_session.add(
        TaskAttachment(
            task_id=task.id,
            file_name='units.csv',
            file_path='units.csv',
            file_type='text/csv',
            file_size=1,
        )
    )
    task.status = 'completed'
    await async_db_session.commit()
    await _sweep()
    told = ScriptedSession.prompts[-1]
    assert 'the request it was given with units.csv' in told


class FailingSession:
    """A chat session whose turns fail with a classified error."""

    chat_category = None
    chat_detail = ''
    notice_category = None
    notice_detail = ''

    def __init__(self, key, *, on_task=None, read_only=False, **_):
        self._task = None
        self.running = True
        self.on_task = on_task
        self.read_only = read_only
        self.error_category = None
        self._last_result_event = ''

    async def ask(self, prompt):
        if self.read_only:
            self.error_category = FailingSession.notice_category
            self._last_result_event = FailingSession.notice_detail
            return ''
        self.error_category = FailingSession.chat_category
        self._last_result_event = FailingSession.chat_detail
        if self.chat_category:
            return ''
        said = prompt.rsplit('\n\n', 1)[-1]
        if said.startswith('run '):
            await self.on_task(said.split()[1])
        return 'created, waiting to run'

    async def stop(self):
        pass


async def test_a_failed_chat_turn_says_which_problem_it_is(chat, monkeypatch):
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'chat_category', 'billing_error')
    monkeypatch.setattr(
        FailingSession, 'chat_detail', 'API Error: 402 Insufficient Balance'
    )
    await chat_manager.handle(chat, _message('which store sold the most?'))
    said = chat.sent[-1][2]
    assert said == errors.sentence('billing_error', 'en')
    assert 'out of credit' in said and 'Top up' in said
    assert 'API Error' not in said


async def test_a_failed_chat_turn_answers_in_chinese(chat, monkeypatch):
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'chat_category', 'auth_failed')
    monkeypatch.setattr(
        FailingSession,
        'chat_detail',
        'Failed to authenticate. API Error: 401',
    )
    await chat_manager.handle(chat, _message('帮我查一下今天的销售'))
    said = chat.sent[-1][2]
    assert said == errors.sentence('auth_failed', 'zh')
    assert '设置 → AI' in said


async def test_an_unknown_failure_keeps_generic_line_and_safe_detail(
    chat, monkeypatch
):
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'chat_category', 'unknown')
    monkeypatch.setattr(
        FailingSession,
        'chat_detail',
        'API Error: 400 model acme-9000 key=sk-acme-secret-123456',
    )
    await chat_manager.handle(chat, _message('which store sold the most?'))
    said = chat.sent[-1][2]
    assert texts.FAILED.en in said
    assert 'API Error: 400 model acme-9000' in said
    assert 'sk-acme-secret-123456' not in said


@pytest.mark.parametrize(
    'stored, text',
    [
        ('billing_error', 'API Error: 402 Insufficient Balance'),
        (None, 'API Error: 402 Insufficient Balance'),
    ],
)
async def test_a_failed_task_push_says_which_problem_it_is(
    chat, async_db_session, test_user, stored, text
):
    task = await _task(async_db_session, test_user.id)
    task.status = 'failed'
    task.error = text
    task.error_category = stored
    await async_db_session.commit()
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    await _sweep()
    said = chat.texts()[-1]
    assert '【sales】' in said
    assert errors.sentence('billing_error', 'en') in said
    assert 'API Error' not in said


async def test_an_unknown_task_failure_keeps_short_detail_without_keys(
    chat, async_db_session, test_user
):
    task = await _task(async_db_session, test_user.id)
    task.status = 'failed'
    task.error = 'API Error: 400 model acme-9000 key=sk-acme-secret-123456'
    await async_db_session.commit()
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    await _sweep()
    said = chat.texts()[-1]
    assert 'The task failed.' in said
    assert 'API Error: 400 model acme-9000' in said
    assert 'sk-acme-secret-123456' not in said


async def test_a_failed_progress_wording_says_which_problem_it_is(
    chat, async_db_session, test_user, monkeypatch
):
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'notice_category', 'auth_failed')
    monkeypatch.setattr(
        FailingSession,
        'notice_detail',
        'Failed to authenticate. API Error: 401',
    )
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    await _sweep()
    chat.sent.clear()
    _due()
    await _sweep()
    said = chat.texts()[-1]
    assert said == errors.sentence('auth_failed', 'en')
    assert 'Still running' not in said


async def test_a_failed_report_wording_still_delivers_the_result(
    chat, async_db_session, test_user, monkeypatch
):
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'notice_category', 'billing_error')
    monkeypatch.setattr(
        FailingSession, 'notice_detail', 'API Error: 402 Insufficient Balance'
    )
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    task.status = 'completed'
    task.result = 'total sales 10'
    await async_db_session.commit()
    await _sweep()
    said = chat.texts()[-1]
    assert '【sales】' in said
    assert errors.sentence('billing_error', 'en') in said
    assert 'total sales 10' in said
    assert texts.TASK_DONE.en.split('\n')[0] in said


@pytest.mark.parametrize('category', ['unknown', 'max_turns_reached'])
async def test_a_report_whose_wording_fails_is_not_called_failed(
    chat, async_db_session, test_user, monkeypatch, category
):
    """The result was delivered: only the wording failed, and that is
    nothing the user sent or has to send again."""
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'notice_category', category)
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    task.status = 'completed'
    task.result = 'total sales 10'
    await async_db_session.commit()
    await _sweep()
    expected = texts.TASK_DONE.of('en', result='total sales 10')
    assert chat.texts()[-1].split('\n', 1)[1] == expected


async def test_a_progress_wording_that_fails_says_the_task_still_runs(
    chat, async_db_session, test_user, monkeypatch
):
    monkeypatch.setattr(conversation, 'new_session', FailingSession)
    monkeypatch.setattr(FailingSession, 'notice_category', 'unknown')
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    await _sweep()
    chat.sent.clear()
    _due()
    await _sweep()
    assert chat.texts()[-1] == texts.STILL_WORKING.en


async def test_the_report_wording_turn_is_given_the_chats_other_tasks(
    chat, async_db_session, test_user
):
    """The wording turn cannot list tasks: a still-running task the
    history mentions arrives with its title and state, as nothing to look
    up; the reference listing carries no task id but the reported one."""
    running = await _task(async_db_session, test_user.id)
    running.title = 'ad review'
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {running.id}'))
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    chat.sent.clear()
    task.status = 'completed'
    task.result = 'total sales 10'
    await async_db_session.commit()
    await _sweep()
    told = ScriptedSession.prompts[-1]
    assert 'Report only the task named above' in told
    assert running.title in told and 'running' in told
    assert f'(task_id {running.id})' not in told
    assert told.count('(task_id ') == 1
    assert f'(task_id {task.id})' in told
    assert 'look those up' not in told


async def test_the_chat_reads_the_ads_state_as_optional(
    chat, authenticated_client, async_client, async_db_session
):
    """An unbound store is data for the chat, not something to raise."""
    binding = await async_db_session.scalar(select(ChatBinding))
    bot = decrypt_password(binding.token_enc)
    own = (
        await authenticated_client.post(
            '/api/auth/tokens', json={'name': 'agent'}
        )
    ).json()['token']
    created = await authenticated_client.post(
        '/api/stores', json={'name': 'acme', 'browser_backend': 'chrome'}
    )
    assert created.status_code == 200, created.text

    async def call(token: str, name: str, arguments: dict) -> dict:
        answer = await async_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {'name': name, 'arguments': arguments},
            },
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/json, text/event-stream',
            },
        )
        assert answer.status_code == 200, answer.text
        return json.loads(answer.json()['result']['content'][0]['text'])

    ads = {'topic': 'ads'}
    # One playbook for every client.
    assert await call(bot, 'guide', ads) == await call(own, 'guide', ads)

    def binding_step(result: dict) -> dict:
        return next(
            i for i in result['ready_for'] if i['intent'] == 'ads_via_api'
        )

    mine = await call(own, 'get_started', {})
    theirs = await call(bot, 'get_started', {})
    # The state is given to both; the chat is told it stops nothing and is
    # given no line that offers to set it up.
    assert mine['stores'][0]['ads_api'] == 'not_bound'
    assert 'tasks use the ads console' in theirs['stores'][0]['ads_api']
    assert 'ask_user' in binding_step(mine)['next_step']
    assert 'ask_user' not in binding_step(theirs)['next_step']


async def test_a_task_started_as_the_chat_is_unlinked_is_not_watched(
    chat, async_db_session, test_user
):
    """The unlink can land between the agent's call and its result."""
    task = await _task(async_db_session, test_user.id)
    started = await watch.watch_task(
        async_db_session, 'removed-binding', 'u1', False, task.id
    )
    assert started is False
    assert await async_db_session.scalar(select(ChatWatch)) is None


async def test_a_progress_notice_keeps_the_agents_note_from_the_user(
    chat, async_db_session, test_user
):
    """A step such as "List store data files" reached the user as such."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    await _sweep()
    _due()
    await _sweep()
    told = ScriptedSession.prompts[-1]
    assert 'Progress check' in told
    assert 'working note to itself' in ' '.join(told.split())


async def test_a_task_names_its_store_by_name_and_says_which_it_got(
    chat, authenticated_client, async_client, async_db_session
):
    """A dispatcher copied another store's id from the list: it can name
    the store instead, and the result says which store the task is on."""
    binding = await async_db_session.scalar(select(ChatBinding))
    bot = decrypt_password(binding.token_enc)
    ids = {}
    for name in ('acme-home', 'acme-outdoor'):
        made = await authenticated_client.post(
            '/api/stores', json={'name': name, 'browser_backend': 'chrome'}
        )
        ids[name] = made.json()['id']
    answer = await async_client.post(
        '/api/mcp',
        json={
            'jsonrpc': '2.0',
            'id': 1,
            'method': 'tools/call',
            'params': {
                'name': 'create_task',
                'arguments': {
                    'description': 'sales for yesterday',
                    'store_id': 'acme-home',
                },
            },
        },
        headers={
            'Authorization': f'Bearer {bot}',
            'Accept': 'application/json, text/event-stream',
        },
    )
    said = json.loads(answer.json()['result']['content'][0]['text'])
    assert said['store_id'] == ids['acme-home'], said
    assert said['store'] == 'acme-home'


async def test_what_the_server_sent_is_told_with_its_time(
    chat, async_db_session, test_user
):
    """A reply dated an earlier report by guessing."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    task.status = 'completed'
    task.result = 'total sales 10'
    await async_db_session.commit()
    await _sweep()
    await chat_manager.handle(chat, _message('when was that sent?'))
    told = ScriptedSession.prompts[-1]
    assert re.search(
        r'- \[sent \d{4}-\d\d-\d\d \d\d:\d\d \([^\]]*\)\] ', told
    ), told


async def _retry_asked(chat, db, user_id) -> Task:
    """A finished task whose re-run the chat has just asked about."""
    task = await _task(db, user_id)
    task.status = 'completed'
    await db.commit()
    await chat_manager.handle(chat, _message('hello'))
    conversation_ = next(iter(chat_manager._conversations.values()))
    confirm.request(conversation_.key, task.id)
    await actions.offer(chat_manager, chat, conversation_)
    assert confirm.pending(conversation_.key).asked_in == ('fake', 'u1')
    return task


async def test_a_yes_after_something_else_was_said_runs_nothing(
    chat, async_db_session, test_user
):
    """A "yes" meant for another question wiped the task asked about."""
    task = await _retry_asked(chat, async_db_session, test_user.id)
    other = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {other.id}'))
    other.status = 'completed'
    other.result = 'shall I change the price?'
    await async_db_session.commit()
    conversation_ = next(iter(chat_manager._conversations.values()))
    confirm.request(conversation_.key, task.id)
    await actions.offer(chat_manager, chat, conversation_)
    await _sweep()  # the other task's report
    assert confirm.pending(conversation_.key).typed is False
    before = len(ScriptedSession.prompts)
    await chat_manager.handle(chat, _message('yes'))
    # The words went to the agent, as any other message does.
    assert ScriptedSession.prompts[before].endswith('yes')


async def test_a_question_that_did_not_go_out_cannot_be_confirmed(
    chat, async_db_session, test_user, monkeypatch
):
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message('hello'))
    conversation_ = next(iter(chat_manager._conversations.values()))
    confirm.request(conversation_.key, task.id)

    async def broken(*_args):
        raise RuntimeError('offline')

    monkeypatch.setattr(chat, 'send', broken)
    monkeypatch.setattr(chat, 'send_question', broken)
    with pytest.raises(RuntimeError):
        await actions.offer(chat_manager, chat, conversation_)
    assert confirm.take(conversation_.key) is None


async def test_an_unlinked_users_queued_message_starts_no_agent(
    chat, async_db_session, test_user, monkeypatch
):
    """It started a second agent nobody tracked, and answered."""
    release, began = asyncio.Event(), asyncio.Event()
    started: list[str] = []

    class Slow(ScriptedSession):
        async def ask(self, prompt):
            started.append(prompt)
            began.set()
            await release.wait()
            return 'late answer'

    monkeypatch.setattr(conversation, 'new_session', Slow)
    first = asyncio.create_task(chat_manager.handle(chat, _message('one')))
    second = asyncio.create_task(chat_manager.handle(chat, _message('two')))
    await began.wait()
    binding = await async_db_session.scalar(select(ChatBinding))
    await chat_manager.forget(binding.id)
    release.set()
    await asyncio.gather(first, second)
    assert len(started) == 1
    assert 'late answer' not in chat.texts()


async def test_a_message_being_answered_keeps_the_server_busy(
    chat, monkeypatch
):
    release, began = asyncio.Event(), asyncio.Event()

    class Slow(ScriptedSession):
        async def ask(self, prompt):
            began.set()
            await release.wait()
            return 'done'

    async def no_tasks() -> int:
        return 0

    monkeypatch.setattr(update_idle, 'busy_task_count', no_tasks)
    monkeypatch.setattr(conversation, 'new_session', Slow)
    assert (await update_idle.evaluate()).idle
    turn = asyncio.create_task(chat_manager.handle(chat, _message('one')))
    await began.wait()
    assert chat_manager.busy()
    assert not (await update_idle.evaluate()).idle
    release.set()
    await turn
    assert (await update_idle.evaluate()).idle


class _Hanging(ScriptedSession):
    """An agent that never finishes: the server goes down under it."""

    began: asyncio.Event

    async def ask(self, prompt):
        type(self).began.set()
        await asyncio.Event().wait()


def _hang(monkeypatch) -> asyncio.Event:
    _Hanging.began = asyncio.Event()
    monkeypatch.setattr(conversation, 'new_session', _Hanging)
    return _Hanging.began


async def _next_boot(chat_adapter) -> FakeAdapter:
    """The bot again, in a process that remembers nothing."""
    await chat_manager.restart('fake')
    for _ in range(50):
        if chat_manager.status('fake')[0] == 'connected':
            break
        await asyncio.sleep(0.01)
    await _drain()
    return chat_manager._channels['fake'].adapter


@pytest.mark.parametrize('how', ['shutdown', 'crash'])
async def test_a_message_a_restart_cut_off_is_asked_for_again(
    chat, monkeypatch, how
):
    """It was lost: "Working on it" and then nothing."""
    began = _hang(monkeypatch)
    turn = asyncio.create_task(chat_manager.handle(chat, _message('sales?')))
    await began.wait()
    if how == 'shutdown':
        monkeypatch.setattr(manager_module, 'STOP_GRACE', 0)
        await chat_manager.stop()
    else:
        # Nothing runs on the way down: only the new process's state.
        chat_manager.messages = inflight.Messages(manager_module.async_session)
    again = await _next_boot(chat)
    said = [s for s in again.sent if s[0] == 'send']
    assert [s[2] for s in said] == [texts.CUT_OFF.en], again.sent
    # Told once.
    again = await _next_boot(again)
    assert not [s for s in again.sent if 'restarted' in s[2]]
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)


async def test_an_answered_message_is_not_asked_for_again(chat):
    await chat_manager.handle(chat, _message('hello'))
    chat_manager.messages = inflight.Messages(manager_module.async_session)
    again = await _next_boot(chat)
    assert not [s for s in again.sent if 'restarted' in s[2]]


async def test_a_file_already_sent_is_not_sent_again_after_a_restart(
    chat, async_db_session, test_user, monkeypatch
):
    """The restart came while the report was being worded."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    folder = watch.VIBE_SELLER_DIR / 'tasks' / task.id
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread((folder / 'out.csv').write_text, 'a,b')
    async_db_session.add(
        TaskMessage(
            task_id=task.id,
            role=FILES_ROLE,
            content=json.dumps([{'path': 'out.csv'}]),
            seq=1,
        )
    )
    task.status = 'completed'
    await async_db_session.commit()
    chat.sent.clear()
    began = _hang(monkeypatch)
    await chat_manager.check_watches()
    await began.wait()
    assert [s[2] for s in chat.sent if s[0] == 'file'] == ['out.csv']
    monkeypatch.setattr(manager_module, 'STOP_GRACE', 0)
    await chat_manager.stop()
    monkeypatch.setattr(conversation, 'new_session', ScriptedSession)
    again = await _next_boot(chat)
    await _sweep()
    assert not [s for s in again.sent if s[0] == 'file'], again.sent
    assert [s for s in again.sent if s[0] == 'send'], 'still reported'


class _HangingWording(ScriptedSession):
    """A wording turn that never ends, and says when stop cancelled it."""

    began: asyncio.Event
    cancelled: asyncio.Event

    async def ask(self, prompt: str) -> str:
        type(self).began.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            type(self).cancelled.set()
            raise


def _hanging_wording(monkeypatch) -> type[_HangingWording]:
    _HangingWording.began = asyncio.Event()
    _HangingWording.cancelled = asyncio.Event()
    monkeypatch.setattr(conversation, 'new_session', _HangingWording)
    return _HangingWording


async def test_a_report_a_shutdown_reaches_while_sending_is_not_sent_twice(
    chat, async_db_session, test_user, monkeypatch
):
    """A graceful stop lets a report that has begun to send finish and
    record it, so the next boot does not tell it again."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    task.status = 'completed'
    await async_db_session.commit()
    chat.sent.clear()

    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_send(chat_id, is_group, text):
        chat.sent.append(('send', chat_id, text, is_group))
        entered.set()
        await release.wait()

    monkeypatch.setattr(chat, 'send', slow_send)
    await chat_manager.check_watches()
    await entered.wait()  # the chat has the report; it is not recorded yet
    # A second report still wording: stop() cancels that one in the same
    # step it would otherwise cancel the sending one.
    other = await _task(async_db_session, test_user.id, title='other')
    await chat_manager.handle(chat, _message(f'run {other.id}'))
    other.status = 'completed'
    await async_db_session.commit()
    wording = _hanging_wording(monkeypatch)
    await chat_manager.check_watches()
    await wording.began.wait()
    monkeypatch.setattr(manager_module, 'STOP_GRACE', 0.2)
    stopping = asyncio.create_task(chat_manager.stop())
    await wording.cancelled.wait()
    release.set()
    await stopping
    sent = [s for s in chat.sent if s[0] == 'send']
    assert len(sent) == 1 and sent[0][2].startswith('【sales】\n'), chat.sent
    monkeypatch.setattr(conversation, 'new_session', ScriptedSession)
    again = await _next_boot(chat)
    await _sweep()
    assert not [
        s for s in again.sent if s[0] == 'send' and s[2].startswith('【sales】')
    ], again.sent
    assert any(
        s[0] == 'send' and s[2].startswith('【other】') for s in again.sent
    ), again.sent


async def test_an_answer_a_shutdown_reaches_while_sending_is_not_asked_again(
    chat, async_db_session, test_user, monkeypatch
):
    """The reply was going out when stop cancelled the jobs: it still
    records it, so the next boot does not ask the user to send it again."""
    other = await _task(async_db_session, test_user.id, title='other')
    await chat_manager.handle(chat, _message(f'run {other.id}'))
    other.status = 'completed'
    await async_db_session.commit()

    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_reply(message, text, *, final):
        chat.sent.append(('reply', message.chat_id, text, final))
        if final:
            entered.set()
            await release.wait()

    monkeypatch.setattr(chat, 'reply', slow_reply)
    chat_manager._spawn(chat_manager.handle(chat, _message('hello')))
    await entered.wait()  # the reply is going out; not recorded yet
    wording = _hanging_wording(monkeypatch)
    await chat_manager.check_watches()
    await wording.began.wait()
    monkeypatch.setattr(manager_module, 'STOP_GRACE', 0.2)
    stopping = asyncio.create_task(chat_manager.stop())
    await wording.cancelled.wait()
    release.set()
    await stopping
    monkeypatch.setattr(conversation, 'new_session', ScriptedSession)
    again = await _next_boot(chat)
    await _sweep()
    assert not [s for s in again.sent if s[2] == texts.CUT_OFF.en], again.sent
    assert [s for s in again.sent if s[0] == 'send'], 'other still reported'


async def test_a_send_that_never_finishes_is_cancelled_after_the_second_wait(
    chat, async_db_session, test_user, monkeypatch, caplog
):
    """The second wait is bounded: a send retrying for minutes is
    cancelled and logged rather than holding shutdown open."""
    task = await _task(async_db_session, test_user.id)
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    task.status = 'completed'
    await async_db_session.commit()
    entered = asyncio.Event()

    async def stuck_send(chat_id, is_group, text):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(chat, 'send', stuck_send)
    await chat_manager.check_watches()
    await entered.wait()
    monkeypatch.setattr(manager_module, 'STOP_GRACE', 0.05)
    with caplog.at_level('WARNING'):
        await asyncio.wait_for(chat_manager.stop(), timeout=2)
    assert 'chat delivery still running at shutdown: cancelled' in (caplog.text)


async def test_the_confirm_button_still_works_after_other_messages(
    chat, async_db_session, test_user
):
    """A report landing between the card and the click disarmed it."""
    task = await _retry_asked(chat, async_db_session, test_user.id)
    key = next(iter(chat_manager._conversations.values())).key
    confirm.said('fake', 'u1')
    assert confirm.take(key, task.id).task_id == task.id


async def test_a_turn_is_told_which_language_to_reply_in(chat):
    """The chat agent is told the language the server already knows, so a
    short message or a page of examples cannot lead it to another."""
    await chat_manager.handle(chat, _message('what did we sell yesterday?'))
    assert (
        'The user writes in English: reply in that language.'
        in ScriptedSession.prompts[-1]
    )
    await chat_manager.handle(chat, _message('昨天的销售额是多少？'))
    assert (
        'The user writes in Chinese: reply in that language.'
        in ScriptedSession.prompts[-1]
    )


async def test_the_list_says_when_the_agent_knows_it_already(
    chat, async_db_session, test_user
):
    """A list of what the agent had just done was passed on as a status
    line in a reply about something else."""
    task = await _task(async_db_session, test_user.id)
    listed = f'(task_id {task.id})'
    nothing_new = 'unchanged since your last reply (not all tasks'
    await chat_manager.handle(chat, _message(f'run {task.id}'))
    await chat_manager.handle(chat, _message('what is 17 times 23?'))
    assert listed in ScriptedSession.prompts[-1]
    assert nothing_new in ScriptedSession.prompts[-1]

    task.status = 'failed'
    task.error = 'out of stock page'
    await async_db_session.commit()
    await chat_manager.handle(chat, _message('and another sum: 2 + 2?'))
    assert listed in ScriptedSession.prompts[-1]
    assert nothing_new not in ScriptedSession.prompts[-1], 'it changed'
    await chat_manager.handle(chat, _message('thanks'))
    assert nothing_new in ScriptedSession.prompts[-1]

    # A new agent session knows nothing yet.
    await next(iter(chat_manager._conversations.values())).close()
    await chat_manager.handle(chat, _message('how are my tasks?'))
    assert listed in ScriptedSession.prompts[-1]
    assert nothing_new not in ScriptedSession.prompts[-1]
