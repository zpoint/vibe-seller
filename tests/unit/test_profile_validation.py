"""Unit tests for ``app.ai.profile_validation``.

Drives the endpoint probe with an ``httpx.MockTransport`` so every
verdict path is deterministic and offline. Pins the two contracts a
regression would silently break: the request we send matches how
Claude Code authenticates (Bearer / x-api-key, ``/v1/messages`` suffix,
the profile's own model), and each provider response shape maps to the
right ``ok``/``code``.
"""

import json

import httpx
import pytest

from app.ai.profile_validation import validate_profile_env

pytestmark = pytest.mark.unit

DEEPSEEK_ENV = {
    'ANTHROPIC_BASE_URL': 'https://api.deepseek.com/anthropic',
    'ANTHROPIC_AUTH_TOKEN': 'sk-test-token',
    'ANTHROPIC_MODEL': 'deepseek-v4-pro[1m]',
}


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _no_call(request):  # pragma: no cover - asserts it is never hit
    raise AssertionError(f'unexpected network call to {request.url}')


async def test_valid_response_round_trips_and_reports_model():
    captured = {}

    def handler(request):
        captured['url'] = str(request.url)
        captured['auth'] = request.headers.get('authorization')
        captured['version'] = request.headers.get('anthropic-version')
        captured['body'] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                'type': 'message',
                'role': 'assistant',
                'model': 'deepseek-v4-pro',
                'content': [{'type': 'text', 'text': 'pong'}],
            },
        )

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert result.ok
    assert result.code == 'ok'
    assert result.reported_model == 'deepseek-v4-pro'
    # Auth + endpoint + model must mirror runtime behavior.
    assert captured['url'] == 'https://api.deepseek.com/anthropic/v1/messages'
    assert captured['auth'] == 'Bearer sk-test-token'
    assert captured['version'] == '2023-06-01'
    # The [1m] beta tag is stripped before probing (mirrors the client).
    assert captured['body']['model'] == 'deepseek-v4-pro'


async def test_trailing_slash_base_url_joins_cleanly():
    captured = {}

    def handler(request):
        captured['url'] = str(request.url)
        return httpx.Response(200, json={'type': 'message', 'content': []})

    env = {
        'ANTHROPIC_BASE_URL': 'https://api.kimi.com/coding/',
        'ANTHROPIC_AUTH_TOKEN': 'k',
        'ANTHROPIC_MODEL': 'k3[1m]',
    }
    async with _client(handler) as c:
        result = await validate_profile_env(env, client=c)

    assert result.ok
    assert captured['url'] == 'https://api.kimi.com/coding/v1/messages'


async def test_api_key_env_uses_x_api_key_header():
    captured = {}

    def handler(request):
        captured['x_api_key'] = request.headers.get('x-api-key')
        captured['auth'] = request.headers.get('authorization')
        return httpx.Response(200, json={'type': 'message', 'content': []})

    env = {
        'ANTHROPIC_BASE_URL': 'https://example.com/anthropic',
        'ANTHROPIC_API_KEY': 'xk-123',
        'ANTHROPIC_MODEL': 'm',
    }
    async with _client(handler) as c:
        result = await validate_profile_env(env, client=c)

    assert result.ok
    assert captured['x_api_key'] == 'xk-123'
    assert captured['auth'] is None


async def test_auth_failure_reported():
    def handler(request):
        return httpx.Response(
            401, json={'error': {'message': 'invalid api key'}}
        )

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert not result.ok
    assert result.code == 'auth'
    assert 'invalid api key' in result.error


async def test_not_found_reported():
    def handler(request):
        return httpx.Response(404, text='not found')

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert not result.ok
    assert result.code == 'not_found'


async def test_stale_model_surfaces_provider_message():
    """A retired model id most commonly comes back as a 400 with the
    provider's own message — the exact signal we want the user to see."""

    def handler(request):
        return httpx.Response(
            400,
            json={
                'error': {
                    'type': 'invalid_request_error',
                    'message': 'model deepseek-v4-pro[1m] does not exist',
                }
            },
        )

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert not result.ok
    assert result.code == 'http_error'
    assert 'does not exist' in result.error


async def test_unreachable_endpoint_reported():
    def handler(request):
        raise httpx.ConnectError('connection refused')

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert not result.ok
    assert result.code == 'unreachable'
    assert 'api.deepseek.com' in result.error


async def test_non_anthropic_200_is_protocol_error():
    """A base URL pointed at an OpenAI-style endpoint returns 200 with a
    ``choices`` body — usable-looking but the wrong protocol."""

    def handler(request):
        return httpx.Response(
            200, json={'choices': [{'message': {'content': 'hi'}}]}
        )

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert not result.ok
    assert result.code == 'protocol'


async def test_non_json_200_is_protocol_error():
    def handler(request):
        return httpx.Response(200, text='<html>hello</html>')

    async with _client(handler) as c:
        result = await validate_profile_env(DEEPSEEK_ENV, client=c)

    assert not result.ok
    assert result.code == 'protocol'


async def test_no_base_url_and_no_key_is_noop_pass_without_network(
    monkeypatch,
):
    """The pure OAuth native-Claude shape — no endpoint, no key — has
    nothing to probe and must not hit the network.

    (Split from the old single no-op-pass test, which used a keyed env:
    a KEY with no base URL is now checked, in the tests below — that
    pinned no-op pass was the broken first-run profile slipping
    through the save gate.)
    """
    monkeypatch.delenv('ANTHROPIC_BASE_URL', raising=False)
    async with _client(_no_call) as c:
        result = await validate_profile_env({}, client=c)

    assert result.ok
    assert result.code == 'no_endpoint'


async def test_provider_key_without_base_url_refused_without_network(
    monkeypatch,
):
    """A key pasted with no base URL is used against plain Claude — one
    that doesn't even look like Claude's cannot work there, so it is
    refused before any network call. This is the common broken
    first-run profile (a provider key pasted without its service
    address), caught at save time instead of on the first task."""
    monkeypatch.delenv('ANTHROPIC_BASE_URL', raising=False)
    async with _client(_no_call) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_AUTH_TOKEN': 'sk-test-123'}, client=c
        )

    assert not result.ok
    assert result.code == 'not_claude_key'


async def test_claude_shaped_key_without_base_url_probes_models(
    monkeypatch,
):
    """An Anthropic-shaped key on the native endpoint is verified with
    a model-free GET /v1/models — no model id needed, no tokens spent —
    using the same auth-header mapping as the messages probe."""
    monkeypatch.delenv('ANTHROPIC_BASE_URL', raising=False)
    captured = {}

    def handler(request):
        captured['url'] = str(request.url)
        captured['x_api_key'] = request.headers.get('x-api-key')
        captured['version'] = request.headers.get('anthropic-version')
        return httpx.Response(200, json={'data': []})

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_API_KEY': 'sk-ant-api03-example'}, client=c
        )

    assert result.ok
    assert result.code == 'ok'
    assert captured['url'] == 'https://api.anthropic.com/v1/models'
    assert captured['x_api_key'] == 'sk-ant-api03-example'
    assert captured['version'] == '2023-06-01'


async def test_claude_shaped_key_rejected_by_models_is_reported(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_BASE_URL', raising=False)

    def handler(request):
        return httpx.Response(
            401, json={'error': {'message': 'invalid x-api-key'}}
        )

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_API_KEY': 'sk-ant-api03-example'}, client=c
        )

    assert not result.ok
    assert result.code == 'claude_key_rejected'


async def test_claude_shaped_key_unreachable_is_reported(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_BASE_URL', raising=False)

    def handler(request):
        raise httpx.ConnectError('no route to host')

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_AUTH_TOKEN': 'sk-ant-oat01-example'}, client=c
        )

    assert not result.ok
    assert result.code == 'claude_unreachable'


async def test_keyed_no_base_url_probes_the_machine_env_endpoint(
    monkeypatch,
):
    """The runtime merge: with no base URL of its own, the profile
    inherits the server env's endpoint, and the probe must go there —
    a relay key on a relay machine is not sent to api.anthropic.com."""
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://relay.example/anth')
    captured = {}

    def handler(request):
        captured['url'] = str(request.url)
        return httpx.Response(200, json={'data': []})

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_AUTH_TOKEN': 'relay-key'}, client=c
        )

    assert result.ok
    assert captured['url'] == 'https://relay.example/anth/v1/models'


async def test_relay_without_models_endpoint_still_saves(monkeypatch):
    """A relay that 404s on GET /v1/models must not block the save.

    Many Anthropic-compatible relays only proxy /v1/messages; against
    a server-env endpoint only an explicit rejection (401/403) refuses
    — an unclear answer is ``unverified``, a pass, so a working relay
    setup stays savable.
    """
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://relay.example/anth')

    def handler(request):
        return httpx.Response(404, text='not found')

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_AUTH_TOKEN': 'relay-key'}, client=c
        )

    assert result.ok
    assert result.code == 'unverified'


async def test_relay_unreachable_still_saves(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://relay.example/anth')

    def handler(request):
        raise httpx.ConnectError('no route to host')

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_AUTH_TOKEN': 'relay-key'}, client=c
        )

    assert result.ok
    assert result.code == 'unverified'


async def test_relay_rejected_key_still_refuses(monkeypatch):
    # The one relay outcome that refuses the save: the relay itself
    # rejected the key.
    monkeypatch.setenv('ANTHROPIC_BASE_URL', 'https://relay.example/anth')

    def handler(request):
        return httpx.Response(401, json={'error': {'message': 'bad relay key'}})

    async with _client(handler) as c:
        result = await validate_profile_env(
            {'ANTHROPIC_AUTH_TOKEN': 'relay-key'}, client=c
        )

    assert not result.ok
    assert result.code == 'auth'


async def test_missing_key_reported_without_network():
    async with _client(_no_call) as c:
        result = await validate_profile_env(
            {
                'ANTHROPIC_BASE_URL': 'https://example.com/anthropic',
                'ANTHROPIC_MODEL': 'm',
            },
            client=c,
        )

    assert not result.ok
    assert result.code == 'missing_key'


async def test_context_tag_stripped_before_probe():
    """A ``[1m]`` beta-context tag is stripped before probing, mirroring
    Claude Code — the raw API (e.g. Z.AI) 400s on the literal suffix, so
    probing ``glm-5.2[1m]`` must actually send ``glm-5.2``."""
    captured = {}

    def handler(request):
        captured['model'] = json.loads(request.content)['model']
        return httpx.Response(200, json={'type': 'message', 'content': []})

    env = {
        'ANTHROPIC_BASE_URL': 'https://api.z.ai/api/anthropic',
        'ANTHROPIC_AUTH_TOKEN': 'tok',
        'ANTHROPIC_MODEL': 'glm-5.2[1m]',
    }
    async with _client(handler) as c:
        result = await validate_profile_env(env, client=c)

    assert result.ok
    assert captured['model'] == 'glm-5.2'


async def test_unreplaced_placeholder_rejected_without_network():
    """A base URL with an unfilled {WorkspaceId}-style placeholder must
    be rejected before any network call (Alibaba International tier)."""
    async with _client(_no_call) as c:
        result = await validate_profile_env(
            {
                'ANTHROPIC_BASE_URL': (
                    'https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com'
                    '/apps/anthropic'
                ),
                'ANTHROPIC_AUTH_TOKEN': 'tok',
                'ANTHROPIC_MODEL': 'qwen3.7-max',
            },
            client=c,
        )

    assert not result.ok
    assert result.code == 'placeholder'
    assert '{WorkspaceId}' in result.error


async def test_missing_model_reported_without_network():
    async with _client(_no_call) as c:
        result = await validate_profile_env(
            {
                'ANTHROPIC_BASE_URL': 'https://example.com/anthropic',
                'ANTHROPIC_AUTH_TOKEN': 'tok',
            },
            client=c,
        )

    assert not result.ok
    assert result.code == 'missing_model'
