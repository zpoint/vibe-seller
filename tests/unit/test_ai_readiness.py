"""Unit tests for "ask new users to set up AI?" (app/ai/ai_readiness.py).

``claude`` is a stand-in script, so the machine's real login is never
read: the startup check, "another AI was added", and the default.
"""

import asyncio
import os
from pathlib import Path
import stat
import sys

import pytest

from app.ai import ai_readiness
from app.ai.profile_validation import ProfileValidationResult
from app.ai.profiles import ProfileManager

pytestmark = pytest.mark.unit

LOGGED_OUT = 'print(\'{"loggedIn": false, "authMethod": "none"}\'); sys.exit(1)'
LOGGED_IN = 'print(\'{"loggedIn": true, "authMethod": "claude.ai"}\')'
# What `claude auth status` answers when the credential comes from the
# ENV: loggedIn for ANY key, however bogus — the flag alone is a lie
# (verified live 2026-12-02 with a bogus key on an empty config dir).
ENV_KEY_LOGGED_IN = 'print(\'{"loggedIn": true, "authMethod": "api_key"}\')'
ENV_TOKEN_LOGGED_IN = (
    'print(\'{"loggedIn": true, "authMethod": "oauth_token"}\')'
)


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Isolated profiles file, no mock CLI, fresh module state.

    The machine env is scrubbed of ANTHROPIC_* credentials: the rules
    under test read the effective base URL and any env key from it, and
    a dev machine running Claude through a relay must not leak into
    the verdicts.
    """
    monkeypatch.setattr(
        'app.ai.profiles.PROFILES_PATH', tmp_path / 'profiles.json'
    )
    monkeypatch.setattr(ai_readiness, 'VIBE_SELLER_DIR', tmp_path)
    monkeypatch.delenv('MOCK_CLI', raising=False)
    for var in (
        'ANTHROPIC_BASE_URL',
        'ANTHROPIC_API_KEY',
        'ANTHROPIC_AUTH_TOKEN',
    ):
        monkeypatch.delenv(var, raising=False)
    ai_readiness.reset()
    yield monkeypatch
    ai_readiness.reset()


def _use_cli(env, tmp_path: Path, body: str) -> None:
    script = tmp_path / 'claude'
    script.write_text(
        f'#!{sys.executable}\nimport sys, time\n{body}\n', encoding='utf-8'
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    env.setattr(ai_readiness, 'resolve_claude_binary', lambda: str(script))


async def _after_startup_check() -> bool:
    await ai_readiness.run_startup_check()
    return await ai_readiness.ai_ready()


async def test_default_is_not_ready(env):
    # No startup check has answered: the prompt shows.
    assert await ai_readiness.ai_ready() is False


async def test_logged_in_at_startup_is_ready(env, tmp_path):
    _use_cli(env, tmp_path, LOGGED_IN)
    assert await _after_startup_check() is True


async def test_logged_out_at_startup_is_not_ready(env, tmp_path):
    _use_cli(env, tmp_path, LOGGED_OUT)  # exits 1: the JSON decides
    assert await _after_startup_check() is False


@pytest.mark.parametrize(
    'body',
    [
        'print("this is not json")',
        'sys.stderr.write("unknown command auth"); sys.exit(2)',
    ],
)
async def test_cli_that_cannot_say_is_not_ready(env, tmp_path, body):
    _use_cli(env, tmp_path, body)
    assert await _after_startup_check() is False


async def test_missing_cli_is_not_ready(env, tmp_path):
    env.setattr(
        ai_readiness,
        'resolve_claude_binary',
        lambda: str(tmp_path / 'no-such-claude'),
    )
    assert await _after_startup_check() is False


async def test_another_ai_added_is_ready_without_login(env, tmp_path):
    _use_cli(env, tmp_path, LOGGED_OUT)
    assert await _after_startup_check() is False
    ProfileManager.create_profile(
        'test-profile',
        'Test Profile',
        {
            'ANTHROPIC_BASE_URL': 'https://example.invalid/anthropic',
            'ANTHROPIC_AUTH_TOKEN': 'sk-test',
        },
    )
    assert await ai_readiness.ai_ready() is True


async def test_provider_key_without_base_url_does_not_end_prompt(env, tmp_path):
    # The field bug: a provider key pasted with no base URL is native
    # Claude with a key that cannot work there. It must NOT count as
    # "other AI" — the prompt stays and the user is told to set up AI.
    _use_cli(env, tmp_path, LOGGED_OUT)
    assert await _after_startup_check() is False
    ProfileManager.create_profile(
        'my-model', 'My Model', {'ANTHROPIC_AUTH_TOKEN': 'sk-test-123'}
    )
    assert await ai_readiness.ai_ready() is False


async def test_key_only_profile_on_a_relay_machine_ends_prompt(env, tmp_path):
    # The server env points the CLI at a relay: a key-only profile
    # inherits it, its key belongs to the relay (its shape says
    # nothing), and the save probe accepted it there — it counts.
    _use_cli(env, tmp_path, LOGGED_OUT)
    assert await _after_startup_check() is False
    env.setenv('ANTHROPIC_BASE_URL', 'https://relay.example/anthropic')
    ProfileManager.create_profile(
        'relay-key', 'Relay Key', {'ANTHROPIC_AUTH_TOKEN': 'relay-token'}
    )
    assert await ai_readiness.ai_ready() is True


async def test_claude_shaped_key_without_base_url_ends_prompt(env, tmp_path):
    # A real Anthropic key (sk-ant-…) on the native endpoint works — it
    # counts as set-up AI without a base URL.
    _use_cli(env, tmp_path, LOGGED_OUT)
    assert await _after_startup_check() is False
    ProfileManager.create_profile(
        'claude-key',
        'Claude Key',
        {'ANTHROPIC_API_KEY': 'sk-ant-api03-example'},
    )
    assert await ai_readiness.ai_ready() is True


def _probe_stub(result):
    """A stand-in for verify_key_via_models with its real signature."""
    calls = []

    async def _probe(base_url, env, *, client=None):
        calls.append(base_url)
        return result

    return _probe, calls


async def test_env_key_rejected_at_startup_is_not_ready(env, tmp_path):
    # `claude auth status` says loggedIn for any env key (authMethod
    # api_key); a rejected one must not count as logged in.
    _use_cli(env, tmp_path, ENV_KEY_LOGGED_IN)
    env.setenv('ANTHROPIC_API_KEY', 'bogus-key-123')
    probe, _ = _probe_stub(
        ProfileValidationResult(ok=False, code='auth', error='401')
    )
    env.setattr(ai_readiness, 'verify_key_via_models', probe)
    assert await _after_startup_check() is False


async def test_env_key_accepted_at_startup_is_ready(env, tmp_path):
    _use_cli(env, tmp_path, ENV_KEY_LOGGED_IN)
    env.setenv('ANTHROPIC_API_KEY', 'sk-ant-api03-example')
    probe, _ = _probe_stub(ProfileValidationResult(ok=True))
    env.setattr(ai_readiness, 'verify_key_via_models', probe)
    assert await _after_startup_check() is True


async def test_env_key_unreachable_keeps_cli_answer(env, tmp_path):
    # Conservative: an endpoint that cannot answer must not become a
    # new way to nag a working setup — the CLI's answer stands.
    _use_cli(env, tmp_path, ENV_KEY_LOGGED_IN)
    env.setenv('ANTHROPIC_API_KEY', 'sk-ant-api03-example')
    probe, _ = _probe_stub(
        ProfileValidationResult(ok=False, code='unreachable', error='x')
    )
    env.setattr(ai_readiness, 'verify_key_via_models', probe)
    assert await _after_startup_check() is True


async def test_oauth_login_is_trusted_without_probe(env, tmp_path):
    # A claude.ai OAuth login is a real login — no key to verify.
    _use_cli(env, tmp_path, LOGGED_IN)
    probe, calls = _probe_stub(ProfileValidationResult(ok=True))
    env.setattr(ai_readiness, 'verify_key_via_models', probe)
    assert await _after_startup_check() is True
    assert not calls


async def test_invisible_env_credential_is_trusted(env, tmp_path):
    # authMethod says oauth_token but nothing is server-visible (the
    # CLI keeps the key in its own settings.json, cc-switch style):
    # there is nothing to probe, the CLI's answer stands.
    _use_cli(env, tmp_path, ENV_TOKEN_LOGGED_IN)
    probe, calls = _probe_stub(ProfileValidationResult(ok=True))
    env.setattr(ai_readiness, 'verify_key_via_models', probe)
    assert await _after_startup_check() is True
    assert not calls


async def test_mock_cli_is_ready(env):
    env.setenv('MOCK_CLI', 'mock.py')
    assert await ai_readiness.ai_ready() is True


async def test_hung_cli_is_killed(env, tmp_path):
    # A shell stand-in that records its pid and ``exec``s sleep (same
    # pid). The timeout leaves room for the spawn under a loaded run.
    pidfile = tmp_path / 'pid'
    binary = tmp_path / 'claude'
    binary.write_text(
        f'#!/bin/sh\necho $$ > {pidfile}\nexec sleep 60\n', encoding='utf-8'
    )
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    env.setattr(ai_readiness, 'resolve_claude_binary', lambda: str(binary))
    env.setattr(ai_readiness, 'PROBE_TIMEOUT_S', 3.0)
    assert await _after_startup_check() is False
    pid = int(pidfile.read_text(encoding='utf-8'))
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_probe_uses_the_default_profile_env(env, tmp_path):
    # The probe sees the env a default-profile task is spawned with.
    _use_cli(
        env,
        tmp_path,
        'import os, json\n'
        "print(json.dumps({'loggedIn': os.environ.get('PROBE_MARK') == 'x'}))",
    )
    real = ProfileManager.get_env_for_profile
    env.setattr(
        ProfileManager,
        'get_env_for_profile',
        staticmethod(lambda pid: {**real(pid), 'PROBE_MARK': 'x'}),
    )
    assert await _after_startup_check() is True


async def test_runs_once_at_scheduler_start(env, tmp_path):
    # Registered by start_scheduler as a one-shot job: it fires right
    # away, in the background, and is gone afterwards.
    from apscheduler.schedulers.asyncio import AsyncIOScheduler  # noqa: PLC0415

    _use_cli(env, tmp_path, LOGGED_IN)
    scheduler = AsyncIOScheduler()
    scheduler.start()
    try:
        ai_readiness.register_ai_setup_check(scheduler)
        for _ in range(100):
            if await ai_readiness.ai_ready():
                break
            await asyncio.sleep(0.05)
        assert await ai_readiness.ai_ready() is True
        assert scheduler.get_job('ai_setup_check') is None  # ran once
    finally:
        scheduler.shutdown(wait=False)
