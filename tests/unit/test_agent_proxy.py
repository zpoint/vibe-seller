"""Unit tests for ``app.ai.agent_proxy`` — landing the model-path
decision on one launch.

The invariant: the agent's model connection takes the path
``app.ai.model_path`` decided — a chosen proxy is written into the
spawn env AND the launch ``--settings`` env (which outranks the user
settings file), a chosen direct names the model host in ``NO_PROXY``
in both places (never an empty-string value), and when no path
answered, today's rule still holds: a proxy whose port refuses
connections is stripped (``ALL_PROXY`` included — the four-key strip
was the S3 bug) and blanked in the launch settings. The notice never
carries proxy credentials.
"""

import asyncio
import json
from pathlib import Path
import socket

import pytest

from app.ai.agent_proxy import (
    apply_model_path,
    launch_settings,
    launch_settings_file,
    proxy_refuses,
    resolve_agent_proxy,
)
from app.ai.claude_isolation import claude_settings_path

pytestmark = pytest.mark.unit


@pytest.fixture
def settings(monkeypatch, tmp_path):
    """The default user settings file, under a tmp HOME."""
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('USERPROFILE', str(tmp_path / 'home'))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    path = tmp_path / 'home' / '.claude' / 'settings.json'

    def write(env: dict) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'env': env}), encoding='utf-8')
        return path

    return write


def dead_url():
    """A loopback port that refuses: bound once, then closed."""
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return f'http://127.0.0.1:{port}'


@pytest.fixture
def dead():
    return dead_url()


@pytest.fixture
def live_url():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    s.listen()
    yield f'http://127.0.0.1:{s.getsockname()[1]}'
    s.close()


class Recorder:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, role: str, text: str) -> None:
        self.calls.append((role, text))


ENV = {
    'ANTHROPIC_BASE_URL': 'https://model.example',
    'ANTHROPIC_AUTH_TOKEN': 'token',
    'PATH': 'x',
}


async def test_env_dead_proxy_all_answer_fallback_strips_every_key(
    dead, monkeypatch
):
    # Nothing answered (the conftest probe default) and the proxy's
    # port refuses: today's rule, now over ALL six keys — on main a
    # dead ALL_PROXY survived the four-key strip and killed every
    # model call (the S3 bug).
    env = {
        **ENV,
        'HTTPS_PROXY': dead,
        'http_proxy': dead,
        'ALL_PROXY': dead,
    }
    payload = launch_settings()
    notify = Recorder()

    decision = await apply_model_path(env, 't1', payload, notify)

    assert decision is not None and not decision.usable
    assert env == ENV  # every proxy key, ALL_PROXY included, is gone
    assert set(payload['env']) >= {
        'https_proxy',
        'HTTPS_PROXY',
        'http_proxy',
        'HTTP_PROXY',
        'all_proxy',
        'ALL_PROXY',
    }
    assert all(v == '' for v in payload['env'].values())
    assert payload['disableAutoMode'] == 'disable'
    assert notify.calls and notify.calls[0][0] == 'system'
    assert dead in notify.calls[0][1]


async def test_settings_dead_proxy_is_blanked_in_launch_settings(
    settings, dead, tmp_path
):
    path = settings({'HTTPS_PROXY': dead})
    payload = launch_settings()

    decision = await apply_model_path(dict(ENV), 't1', payload)

    assert decision is not None
    written = launch_settings_file('t1', tmp_path, payload)
    override = json.loads(written.read_text(encoding='utf-8'))
    assert override['env']['HTTPS_PROXY'] == ''
    assert override['disableAutoMode'] == 'disable'
    # The user's own settings.json is never edited.
    assert json.loads(path.read_text(encoding='utf-8')) == {
        'env': {'HTTPS_PROXY': dead}
    }


async def test_live_proxy_with_no_answer_is_kept(settings, live_url):
    # A proxy that accepts connections is never stripped on a hunch;
    # with nothing answering anywhere the launch keeps it as it was.
    env = {**ENV, 'HTTPS_PROXY': live_url}
    payload = launch_settings()

    decision = await apply_model_path(env, 't1', payload)

    assert decision is not None and not decision.usable
    assert env['HTTPS_PROXY'] == live_url
    assert 'HTTPS_PROXY' not in payload.get('env', {})


def test_settings_outranks_env_like_claude_code(settings, dead, live_url):
    settings({'HTTPS_PROXY': dead})
    env = {**ENV, 'HTTPS_PROXY': live_url}

    proxy = resolve_agent_proxy(env)

    assert proxy is not None and proxy.url == dead
    assert proxy.source.endswith('settings.json')


def test_profile_config_dir_is_the_settings_file_read(settings, dead, tmp_path):
    # The profile points claude at another config dir; the dead proxy
    # lives there, and ~/.claude/settings.json has none.
    settings({})
    custom = tmp_path / 'profile-claude'
    custom.mkdir()
    (custom / 'settings.json').write_text(
        json.dumps({'env': {'HTTPS_PROXY': dead}}), encoding='utf-8'
    )
    env = {**ENV, 'CLAUDE_CONFIG_DIR': str(custom)}

    proxy = resolve_agent_proxy(env)

    assert proxy is not None
    assert proxy.source == str(custom / 'settings.json')


def test_settings_path_follows_claude_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'server'))
    assert claude_settings_path() == tmp_path / 'server' / 'settings.json'
    child = {'CLAUDE_CONFIG_DIR': str(tmp_path / 'child')}
    assert claude_settings_path(child) == tmp_path / 'child' / 'settings.json'
    monkeypatch.delenv('CLAUDE_CONFIG_DIR')
    monkeypatch.setenv('HOME', str(tmp_path / 'h'))
    assert (
        claude_settings_path() == tmp_path / 'h' / '.claude' / 'settings.json'
    )


async def test_timeout_is_not_proof_of_death(monkeypatch):
    async def hang(*_a, **_k):
        raise TimeoutError

    monkeypatch.setattr(asyncio, 'open_connection', hang)
    assert not await proxy_refuses('http://proxy.corp.example:3128')


def test_no_proxy_star_means_no_proxy(dead):
    assert (
        resolve_agent_proxy({
            **ENV,
            'HTTPS_PROXY': dead,
            'NO_PROXY': '*',
        })
        is None
    )


def test_all_proxy_alone_resolves_like_claude_code_honors_it():
    # ALL_PROXY with the four keys empty: the CLI honors it (proven
    # live, V2), so the resolver must see it too.
    proxy = resolve_agent_proxy({**ENV, 'ALL_PROXY': 'http://upper:1'})
    assert proxy is not None and proxy.url == 'http://upper:1'
    assert proxy.key == 'ALL_PROXY'


def test_lowercase_wins_like_claude_code(settings):
    proxy = resolve_agent_proxy({
        **ENV,
        'HTTPS_PROXY': 'http://upper:1',
        'https_proxy': 'http://lower:1',
    })
    assert proxy is not None and proxy.url == 'http://lower:1'
