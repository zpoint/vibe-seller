"""Changing the model under a conversation, with the REAL Claude Code CLI.

One rule for tasks, the workspace assistant and chat bots
(``app/ai/model_switch.py``): resume the session under the new model;
when its first request fails because of the conversation, one new
session with the conversation as text; then the error. No model
credits: two local endpoints play the providers, and what each of them
received is the evidence of which way was taken.
"""

import base64
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

import httpx
import pytest

from app.ai.claude_backend_utils import resolve_claude_binary
from app.ai.profiles import ProfileManager
from app.chat_channels import agent, conversation
from tests.fake_model_endpoint import CODEWORD, KNOWN, serve

_FOUND = resolve_claude_binary()
pytestmark = [
    pytest.mark.skipif(
        not (os.path.isabs(_FOUND) or shutil.which(_FOUND)),
        reason='Claude Code CLI not installed',
    ),
    pytest.mark.skipif(sys.platform == 'win32', reason='POSIX HOME layout'),
]

ROOT = Path(__file__).resolve().parents[2]
ASK = 'which word was it?'
DONE = ('completed', 'failed')
#: Catalog models: one reads text only, one sees pictures.
TEXT, VISION = 'glm-5.3', 'MiniMax-M3.1-Flash'
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9Q'
    'DwADhgGAWjR9awAAAABJRU5ErkJggg=='
)


def _clean_env() -> dict:
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(('ANTHROPIC_', 'CLAUDE', 'MOCK_', 'VIBE_'))
        and k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')
    }


@pytest.fixture
def a():
    with serve() as endpoint:
        yield endpoint


@pytest.fixture
def b():
    with serve() as endpoint:
        yield endpoint


def _attempts(endpoint, ask: str = ASK) -> list[str]:
    """How the conversation reached *endpoint*, one entry per run.

    One run may send a refused request again with fewer options (the
    CLI's own compatibility retry), so equal neighbours are one run.
    """
    ways = [
        'resumed' if r['replayed'] else 'retold' for r in endpoint.about(ask)
    ]
    return [w for i, w in enumerate(ways) if i == 0 or ways[i - 1] != w]


# ── The server: tasks and the workspace assistant ────────


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    home = tmp_path_factory.mktemp('home')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    cli = shutil.which(_FOUND) or _FOUND
    log = (home / 'server.log').open('w')
    env = {
        **_clean_env(),
        'HOME': str(home),
        'VIBE_HOME': str(home / 'vibe'),
        'BACKEND_PORT': str(port),
        'VIBE_DEMO_MODE': '1',
        'VIBE_SELLER_TELEMETRY': '0',
        'VIBE_EXTERNAL_SYNC': 'off',
        'VIBE_GITHUB_MAIN_SYNC': 'off',
        'PATH': f'{Path(cli).parent}{os.pathsep}{os.environ["PATH"]}',
    }
    process = subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'app.main:app']
        + ['--host', '127.0.0.1', '--port', str(port)],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    client = httpx.Client(
        base_url=f'http://127.0.0.1:{port}', timeout=30, trust_env=False
    )
    try:
        _until(lambda: _healthy(client), 120, 'the server did not start')
        client.post(
            '/api/auth/login',
            json={
                'identifier': 'admin@vibe-seller.local',
                'password': 'admin',
            },
        ).raise_for_status()
        yield client
    finally:
        client.close()
        process.terminate()
        process.wait(30)
        log.close()


def _healthy(client) -> bool:
    try:
        return client.get('/api/health').status_code == 200
    except httpx.TransportError:
        return False


def _until(check, seconds: float, failure: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.2)
    raise AssertionError(failure)


@pytest.fixture
def profiles(server, a, b):
    """Profiles ``a`` and ``b``, new for this test."""
    names = {}
    for name, endpoint in (('a', a), ('b', b)):
        names[name] = f'{name}-{endpoint.url.rsplit(":", 1)[1]}'
        server.post(
            '/api/profiles',
            json={
                'id': names[name],
                'name': names[name],
                'env': endpoint.profile_env(),
            },
        ).raise_for_status()
    return names


def _ended(server, task_id: str) -> dict:
    def check():
        task = server.get(f'/api/tasks/{task_id}').json()
        return task if task['status'] in DONE else None

    return _until(check, 60, 'the task did not end')


@pytest.fixture
def task(server, profiles, a) -> dict:
    """A finished task on model A that was told the codeword."""
    created = server.post(
        '/api/tasks',
        json={
            'title': 'Remember a word',
            'description': f'Remember the word {CODEWORD}.',
            'profile_id': profiles['a'],
            'plan_mode': False,
        },
    )
    created.raise_for_status()
    done = _ended(server, created.json()['id'])
    assert done['status'] == 'completed', done['error']
    assert a.requests, 'the task ran on model A'
    return done


def _follow_up(server, task: dict, profile: str) -> tuple[dict, list[dict]]:
    """Ask on *profile*; the ended task and the messages of that turn."""
    url = f'/api/tasks/{task["id"]}/messages'
    before = len(server.get(url).json())
    sent = server.post(url, json={'content': ASK, 'profile_id': profile})
    sent.raise_for_status()
    ended = _ended(server, task['id'])
    return ended, server.get(url).json()[before:]


def test_a_task_resumes_its_session_on_the_new_model(server, profiles, task, b):
    ended, _ = _follow_up(server, task, profiles['b'])
    assert ended['status'] == 'completed', ended['error']
    assert ended['result'] == KNOWN
    assert ended['session_id'] == task['session_id']
    assert _attempts(b) == ['resumed']


def test_a_task_retells_the_conversation_a_model_refuses_to_resume(
    server, profiles, task, b
):
    b.mode = 'refuses_history'
    ended, messages = _follow_up(server, task, profiles['b'])
    assert ended['status'] == 'completed', ended['error']
    assert ended['result'] == KNOWN
    assert _attempts(b) == ['resumed', 'retold']
    shown = ' '.join(m['content'] for m in messages)
    assert 'signature' not in shown, 'the refused attempt is not shown'

    # The new session holds the conversation too: the next turn resumes
    # it, with nothing retold.
    b.mode = 'ok'
    again, _ = _follow_up(server, ended, profiles['b'])
    assert again['session_id'] == ended['session_id']
    assert again['result'] == KNOWN


def test_a_task_reports_the_error_when_both_ways_fail(
    server, profiles, task, b
):
    b.mode = 'refuses_all'
    ended, _ = _follow_up(server, task, profiles['b'])
    assert ended['status'] == 'failed'
    assert 'model does not exist' in ended['error']
    assert _attempts(b) == ['resumed', 'retold']

    # Back on a model that works, the whole conversation is still there.
    back, _ = _follow_up(server, task, profiles['a'])
    assert back['status'] == 'completed', back['error']
    assert back['session_id'] == task['session_id']


@pytest.mark.parametrize(
    ('mode', 'category'),
    [('no_credit', 'billing_error'), ('dead', 'connection_failed')],
)
def test_a_task_does_not_retell_to_a_service_that_would_answer_the_same(
    server, profiles, task, b, mode, category
):
    b.mode = mode
    ended, _ = _follow_up(server, task, profiles['b'])
    assert ended['status'] == 'failed'
    assert ended['error_category'] == category
    assert _attempts(b) == ['resumed']


def _add_profile(server, endpoint, model: str) -> str:
    name = f'{model.lower()}-{endpoint.url.rsplit(":", 1)[1]}'
    env = endpoint.profile_env(model=model)
    known = server.get('/api/profiles').json()['profiles']
    if name not in [p['id'] for p in known]:
        server.post(
            '/api/profiles', json={'id': name, 'name': name, 'env': env}
        ).raise_for_status()
    return name


@pytest.fixture
def picture_task(server, profiles, a) -> dict:
    """A finished task that opened an attached picture, made as the UI
    makes one: create, upload, start."""
    created = server.post(
        '/api/tasks',
        json={
            'title': 'Look at a picture',
            'description': f'Remember {CODEWORD} and open the picture.',
            'profile_id': profiles['a'],
            'plan_mode': False,
            'defer_start': True,
        },
    )
    created.raise_for_status()
    task_id = created.json()['id']
    server.post(
        f'/api/attachments/{task_id}',
        files={'file': ('photo.png', PNG, 'image/png')},
    ).raise_for_status()
    server.post(f'/api/tasks/{task_id}/start', json={}).raise_for_status()
    done = _ended(server, task_id)
    assert done['status'] == 'completed', done['error']
    assert '"type":"image"' in a.requests[-1]['text'], 'picture not opened'
    return done


def test_a_task_with_a_picture_fails_on_a_text_only_model(
    server, picture_task, a, b
):
    question = 'what colour is the square?'
    url = f'/api/tasks/{picture_task["id"]}'
    for _ in range(2):  # sent again, it is refused again
        server.post(
            f'{url}/messages',
            json={
                'content': question,
                'profile_id': _add_profile(server, b, TEXT),
            },
        ).raise_for_status()
        failed = server.get(url).json()
        assert failed['status'] == 'failed'
        assert failed['error_category'] == 'model_cannot_see_images'
        assert failed['ai_profile_id'] == picture_task['ai_profile_id']
    assert not b.requests, 'no model was called'

    # A model that sees it goes on in the same session, and is told
    # what nobody has answered yet.
    ended, _ = _follow_up(server, picture_task, _add_profile(server, b, VISION))
    assert ended['status'] == 'completed', ended['error']
    assert ended['error_category'] is None
    assert ended['session_id'] == picture_task['session_id']
    [request] = b.about(ASK)
    assert '"type":"image"' in request['text']
    assert request['text'].count(question) == 2


def test_a_task_without_a_picture_goes_on_with_a_text_only_model(
    server, task, b
):
    ended, _ = _follow_up(server, task, _add_profile(server, b, TEXT))
    assert ended['result'] == KNOWN
    assert _attempts(b) == ['resumed']


def test_an_unlisted_model_that_refuses_pictures_gets_the_text(
    server, profiles, picture_task, b
):
    b.mode = 'refuses_images'
    ended, _ = _follow_up(server, picture_task, profiles['b'])
    assert _attempts(b)[:2] == ['resumed', 'retold']
    assert ended['session_id'] != picture_task['session_id']


@pytest.mark.parametrize('mode', ['ok', 'refuses_history'])
def test_the_workspace_assistant_switches_the_same_way(
    server, profiles, a, b, mode
):
    def say(text: str, profile: str) -> None:
        server.post(
            '/api/workspace/assistant/message',
            json={'content': text, 'profile_id': profile},
        ).raise_for_status()

    def idle() -> bool:
        status = server.get('/api/workspace/assistant/status').json()
        return not status['running']

    ask = f'{ASK} ({mode})'  # both cases share one conversation
    ways = ['resumed'] if mode == 'ok' else ['resumed', 'retold']
    b.mode = mode
    say(f'Remember the word {CODEWORD}.', profiles['a'])
    _until(lambda: a.about(CODEWORD) and idle(), 60, 'no first answer')
    say(ask, profiles['b'])  # its process on model A is still alive
    _until(lambda: _attempts(b, ask) == ways and idle(), 60, 'no answer')
    assert not a.about(ask)
    assert CODEWORD in b.about(ask)[-1]['text']


# ── A chat bot's conversation ────────────────────────────


@pytest.fixture
def chat_env(monkeypatch, tmp_path, a):
    """Contained launches: no workspace bootstrap, no probes; profiles
    from a dict the test can change."""

    async def nothing():
        pass

    module = 'app.ai.workspace_assistant'
    monkeypatch.setattr(f'{module}.workspace_manager.ensure_init', nothing)
    monkeypatch.setattr(
        f'{module}.download_sources.apply_agent_sources', lambda env: None
    )
    # Its MCP server: a port that answers (404) at once.
    port = int(a.url.rsplit(':', 1)[1])
    monkeypatch.setattr(agent, 'BACKEND_PORT', port)
    for name in set(os.environ) - set(_clean_env()):
        if not name.startswith('VIBE_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('HOME', str(tmp_path))
    envs: dict[str, dict] = {}
    monkeypatch.setattr(
        ProfileManager,
        'get_profile',
        staticmethod(lambda pid: {'id': pid, 'env': envs[pid]}),
    )
    return envs


@pytest.fixture
async def chat(chat_env, a, b):
    chat_env.update(a=a.profile_env(), b=b.profile_env())
    chat = conversation.Conversation(
        binding_id='b1',
        user_id='u1',
        token='vst_dummy-chat-token',
        platform='fake',
        chat_id='switch',
        is_group=False,
    )

    async def say(text: str, profile: str) -> conversation.Turn:
        return await chat.ask(
            text,
            profile_id=profile,
            on_task=_on_task,
            resume=say.session_id,
        )

    say.session_id = ''
    first = await say(f'Remember the word {CODEWORD}.', 'a')
    assert first.outcome == 'ok', first
    say.session_id = chat.session.cli_session_id
    say.chat = chat
    yield say
    await chat.close()


async def _on_task(_task_id):
    pass


async def test_a_live_chat_moves_to_the_new_default_model_at_once(chat, a, b):
    """The reported bug: the chat's process stays up between messages
    and kept using the model it was started with."""
    turn = await chat(ASK, 'b')
    assert (turn.outcome, turn.text) == ('ok', KNOWN)
    assert not a.about(ASK)
    assert _attempts(b) == ['resumed']
    assert chat.chat.session.cli_session_id == chat.session_id


async def test_a_live_chat_uses_a_replaced_key_at_once(chat, chat_env, a):
    a.mode = 'no_credit'
    failed = await chat('hello?', 'a')
    assert failed.category == 'billing_error'
    a.mode = 'ok'
    chat_env['a'] = a.profile_env('key-2')
    turn = await chat(ASK, 'a')
    assert (turn.outcome, turn.text) == ('ok', KNOWN)
    assert {r['key'] for r in a.about(ASK)} == {'key-2'}


async def test_an_unchanged_model_keeps_the_live_chat_process(chat):
    process = chat.chat.session
    await chat(ASK, 'a')
    assert chat.chat.session is process


async def test_a_chat_retells_the_conversation_a_model_refuses(chat, b):
    b.mode = 'refuses_history'
    turn = await chat(ASK, 'b')
    assert (turn.outcome, turn.text) == ('ok', KNOWN)
    assert _attempts(b) == ['resumed', 'retold']


@pytest.mark.parametrize(
    ('mode', 'attempts', 'category'),
    [
        ('refuses_all', ['resumed', 'retold'], None),
        ('no_credit', ['resumed'], 'billing_error'),
        ('dead', ['resumed'], 'connection_failed'),
    ],
)
async def test_a_chat_reports_the_error_when_the_switch_fails(
    chat, b, mode, attempts, category
):
    b.mode = mode
    turn = await chat(ASK, 'b')
    assert turn.text == ''
    assert turn.category, turn
    if category:
        assert turn.category == category
    assert _attempts(b) == attempts
