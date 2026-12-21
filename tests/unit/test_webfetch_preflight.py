"""Always-on ``skipWebFetchPreflight`` launch setting + env-table rule.

Claude Code's WebFetch first asks api.anthropic.com about each hostname
(``/api/web/domain_info``) before fetching; where that host is
unreachable every WebFetch call fails. ``skipWebFetchPreflight`` is a
Claude Code setting, not an environment variable: every launch passes
it in ``--settings`` (``agent_proxy.launch_settings``), no profile's
env table carries it, and there is no per-profile toggle.

Invariant: everything in a profile's env table is a real environment
variable — keys match ``^[A-Z][A-Z0-9_]*$``.
"""

import asyncio
import json
import re
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai import launch_artifacts
import app.ai.agent_proxy as agent_proxy
import app.ai.claude_backend as cb_mod
from app.ai.claude_backend import AgentSession
import app.ai.claude_backend_mcp as mcp_mod
from app.ai.context_window import upgrade_profiles_file
from app.ai.profiles import DEFAULT_PROFILES, ProfileManager
from app.ai.provider_presets import PROVIDER_PRESETS
import app.ai.workspace_assistant as wa_mod
import app.task_title as task_title_mod

pytestmark = pytest.mark.unit

KEY = 'skipWebFetchPreflight'
_ENV_NAME_RE = re.compile(r'^[A-Z][A-Z0-9_]*$')


def _fake_proc(out: bytes = b'{}'):
    proc = MagicMock()
    proc.stdin = MagicMock()
    proc.stdin.close = MagicMock()
    proc.stdin.write = MagicMock()
    proc.stdin.drain = AsyncMock()
    proc.stdout = MagicMock()
    proc.stdout.readline = AsyncMock(return_value=b'')
    proc.stderr = MagicMock()
    proc.stderr.readline = AsyncMock(return_value=b'')
    proc.wait = AsyncMock(return_value=0)
    proc.communicate = AsyncMock(return_value=(out, b''))
    proc.returncode = 0
    proc.pid = 12345
    return proc


def _settings_payload(argv: list[str]) -> dict:
    """The ``--settings`` payload: a file path (launches) or inline JSON."""
    assert argv.count('--settings') == 1, argv
    value = argv[argv.index('--settings') + 1]
    if value.lstrip().startswith('{'):
        return json.loads(value)
    return json.loads(open(value, encoding='utf-8').read())


@pytest.fixture
def launch_env(monkeypatch):
    """Minimal profile env; no launch adds skipWebFetchPreflight to it."""
    env = {'PATH': '/usr/bin:/bin'}
    monkeypatch.setattr(
        'app.ai.profiles.ProfileManager.get_env_for_profile',
        staticmethod(lambda _pid: dict(env)),
    )
    monkeypatch.setattr(
        'app.ai.profiles.ProfileManager.get_load_global_mcp',
        staticmethod(lambda _pid: False),
    )
    return env


def _patch_task_launch(monkeypatch, tmp_path, spawned: dict):
    async def fake_exec(*argv, **kwargs):
        spawned['argv'] = list(argv)
        spawned['env'] = dict(kwargs.get('env') or {})
        return _fake_proc()

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    monkeypatch.setattr(
        cb_mod, 'workspace_manager', MagicMock(ensure_init=AsyncMock())
    )
    monkeypatch.setattr(mcp_mod, 'read_mcp_config', lambda: {'mcpServers': {}})
    monkeypatch.setattr(
        mcp_mod,
        'atomic_write_json',
        lambda path, data: path.write_text(json.dumps(data), encoding='utf-8'),
    )
    monkeypatch.setattr(mcp_mod, 'create_token', lambda *a: 'fake-token')


# ── the always-on launch setting ────────────────────────────────────


def test_launch_settings_always_skips_webfetch_preflight():
    settings = agent_proxy.launch_settings()
    assert settings[KEY] is True
    # Fresh dict every call; mutating one never drops it from the next.
    settings.pop(KEY)
    assert agent_proxy.launch_settings()[KEY] is True


@pytest.mark.parametrize('profile_id', ['default', 'deepseek'])
async def test_task_launch_passes_the_setting_and_never_exports_it(
    profile_id, monkeypatch, tmp_path, launch_env
):
    spawned: dict = {}
    _patch_task_launch(monkeypatch, tmp_path, spawned)
    session = AgentSession(
        task_id=f'webfetch-{profile_id}',
        prompt='test',
        mode='execute',
        task_dir=tmp_path,
        profile_id=profile_id,
    )
    await session.start()

    assert _settings_payload(spawned['argv'])[KEY] is True
    assert KEY not in spawned['env']


async def test_spawn_env_never_carries_the_setting_for_real_profiles(
    monkeypatch, tmp_path
):
    # Real ProfileManager env (not a stubbed dict): neither the shipped
    # default profile nor a profile seeded from a provider preset puts
    # the setting in the profile env, so the spawn env never carries it.
    monkeypatch.setattr(
        'app.ai.profiles.PROFILES_PATH', tmp_path / 'profiles.json'
    )
    monkeypatch.setattr(
        agent_proxy, 'proxy_refuses', AsyncMock(return_value=True)
    )
    ProfileManager.create_profile(
        'deepseek-real',
        'DeepSeek',
        dict(PROVIDER_PRESETS['deepseek']['env']),
    )
    for profile_id in ('default', 'deepseek-real'):
        spawned: dict = {}
        _patch_task_launch(monkeypatch, tmp_path, spawned)
        session = AgentSession(
            task_id=f'webfetch-real-{profile_id}',
            prompt='test',
            mode='execute',
            task_dir=tmp_path,
            profile_id=profile_id,
        )
        await session.start()

        assert KEY not in spawned['env']
        assert _settings_payload(spawned['argv'])[KEY] is True


@pytest.mark.parametrize('profile_id', ['default', 'deepseek'])
async def test_workspace_assistant_launch_passes_the_setting(
    profile_id, monkeypatch, tmp_path, launch_env
):
    spawned: dict = {}

    async def fake_exec(*argv, **kwargs):
        spawned['argv'] = list(argv)
        spawned['env'] = dict(kwargs.get('env') or {})
        return _fake_proc()

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    monkeypatch.setattr(
        wa_mod, 'workspace_manager', MagicMock(ensure_init=AsyncMock())
    )
    monkeypatch.setattr(
        launch_artifacts,
        'apply_agent_venv_path',
        lambda env, slug: None,
    )
    monkeypatch.setattr(wa_mod, 'create_token', lambda *a: 'fake-token')
    session = wa_mod.WorkspaceAgentSession(
        session_key=f'ws-webfetch-{profile_id}',
        prompt='hi',
        profile_id=profile_id,
    )
    await session.start()

    assert _settings_payload(spawned['argv'])[KEY] is True
    assert KEY not in spawned['env']


@pytest.mark.parametrize('profile_id', ['default', 'deepseek'])
async def test_title_generation_passes_the_setting(
    profile_id, monkeypatch, launch_env
):
    spawned: dict = {}
    reply = json.dumps({'result': json.dumps({'title': 'Demo title'})})

    async def fake_exec(*argv, **kwargs):
        spawned['argv'] = list(argv)
        spawned['env'] = dict(kwargs.get('env') or {})
        return _fake_proc(out=reply.encode())

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    monkeypatch.setattr(
        task_title_mod, 'resolve_claude_binary', lambda: 'claude'
    )
    monkeypatch.setenv('MOCK_CLI', '')
    title = await task_title_mod.generate_title('hello', profile_id)
    assert title == 'Demo title'

    assert _settings_payload(spawned['argv'])[KEY] is True
    assert KEY not in spawned['env']


# ── env table holds environment variables only ──────────────────────


def test_every_preset_env_key_is_an_environment_variable_name():
    bad = {
        pid: [k for k in preset.get('env', {}) if not _ENV_NAME_RE.match(k)]
        for pid, preset in PROVIDER_PRESETS.items()
    }
    bad = {pid: keys for pid, keys in bad.items() if keys}
    assert not bad, f'non-env keys in preset env tables: {bad}'


def test_every_default_profile_env_key_is_an_environment_variable_name():
    for pid, profile in DEFAULT_PROFILES['profiles'].items():
        bad = [k for k in profile.get('env', {}) if not _ENV_NAME_RE.match(k)]
        assert not bad, f'non-env keys in default profile {pid}: {bad}'


def test_no_preset_or_default_profile_carries_the_setting():
    assert all(
        KEY not in preset.get('env', {}) for preset in PROVIDER_PRESETS.values()
    )
    assert all(
        KEY not in profile.get('env', {})
        for profile in DEFAULT_PROFILES['profiles'].values()
    )


def test_boot_upgrade_adds_no_web_fetch_row_to_existing_profiles(tmp_path):
    profiles = {
        'profiles': {
            'default': {'name': 'Claude', 'env': {}},
            'ds': {
                'name': 'DeepSeek',
                'env': {
                    'ANTHROPIC_BASE_URL': 'https://api.deepseek.com/anthropic',
                    'ANTHROPIC_MODEL': 'deepseek-flash[1m]',
                    'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '786432',
                },
            },
        }
    }
    path = tmp_path / 'profiles.json'
    path.write_text(json.dumps(profiles, indent=2), encoding='utf-8')
    before = path.read_bytes()
    assert upgrade_profiles_file(path) == []
    assert path.read_bytes() == before


def test_create_profile_stores_no_web_fetch_row(tmp_path, monkeypatch):
    monkeypatch.setattr(
        'app.ai.profiles.PROFILES_PATH', tmp_path / 'profiles.json'
    )
    ProfileManager.create_profile(
        'p1',
        'DeepSeek',
        {
            'ANTHROPIC_BASE_URL': 'https://api.deepseek.com/anthropic',
            'ANTHROPIC_MODEL': 'deepseek-flash[1m]',
            'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '786432',
        },
    )
    stored = ProfileManager.get_profile('p1')
    assert KEY not in stored['env']
    assert 'skip_webfetch_preflight_seeded' not in stored
