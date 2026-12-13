"""Every outbound request takes a decided network path — per fix.

The modules this PR moved onto ``release_client`` (system_proxy's
decision under it) each get two pins here:

* a **spy** test — the module's requests ride a client that came from
  ``release_client`` (monkeypatched to a MockTransport client), which
  fails on the pre-fix code where the module built a bare
  ``httpx.AsyncClient`` and never called the helper;
* the **ads loopback** test — the one behavioral pin with real
  sockets: a dead exported proxy must not sink a request to a local
  stand-in (the decision drops it and goes direct), which is exactly
  the failure a bare client had.

The blanket across ALL modules is the static gate
(``tests/unit/test_no_bare_http_clients.py``): no new bare client can
land silently.
"""

import asyncio
from unittest.mock import MagicMock

import httpx
import pytest

from app import (
    ads_client,
    custom_mcp_probe,
    notifiers,
    skill_fetch,
    vision,
    vision_catalog_sync,
)
from app.ai import model_pricing_sync, provider_presets_sync
from app.sync import jobs as sync_jobs
from app.sync.scheduler import SyncContext

pytestmark = pytest.mark.unit


def _spy_client(monkeypatch, module, handler=None) -> list:
    """Patch ``module.release_client`` with a recording async factory.

    The recorded calls prove the module asks the decided-path helper
    for its client; the MockTransport answers whatever ``handler``
    says (default: a plain 500, enough for fail-soft paths).
    """
    calls: list = []

    def transport(request):
        if handler is not None:
            return handler(request)
        return httpx.Response(500)

    async def fake_release_client(*sources):
        calls.append(sources)
        return httpx.AsyncClient(transport=httpx.MockTransport(transport))

    monkeypatch.setattr(module, 'release_client', fake_release_client)
    return calls


# ── the catalog / pricing / tree syncs ───────────────────────────


async def test_provider_presets_sync_rides_the_decided_path(monkeypatch):
    calls = _spy_client(monkeypatch, provider_presets_sync)
    out = await provider_presets_sync.fetch_once()
    assert out['status'] == 'failed'  # the 500 answers nothing
    assert len(calls) == 1
    url = calls[0][0]
    assert url.startswith('https://')


async def test_model_pricing_sync_rides_the_decided_path(monkeypatch):
    calls = _spy_client(monkeypatch, model_pricing_sync)
    out = await model_pricing_sync.fetch_once()
    assert out['status'] == 'failed'
    assert len(calls) == 1


async def test_vision_catalog_sync_rides_the_decided_path(monkeypatch):
    calls = _spy_client(monkeypatch, vision_catalog_sync)
    out = await vision_catalog_sync.sync_once('k')
    assert out['catalog']['status'] == 'failed'
    # One client decided for EVERY host the sync reads.
    assert len(calls) == 1
    targets = set(calls[0])
    assert {
        vision_catalog_sync._catalog_url(),
        vision_catalog_sync.PRICING_URL,
        vision_catalog_sync.MODELS_URL,
    } <= targets


async def test_tree_sync_rides_the_decided_path(monkeypatch, tmp_path):
    calls = _spy_client(monkeypatch, sync_jobs)
    seen_clients = []

    class _Manager:
        async def probe_remote(self, client, etag=None):
            seen_clients.append(client)
            return {'not_modified': False, 'ok': False, 'error': 'stop'}

    async def _no_row(_name):
        return None

    monkeypatch.setattr(
        'app.sync.jobs.sync_state.get_row', _no_row, raising=False
    )
    ctx = SyncContext('skills', 'tick')
    result = await sync_jobs._run_tree(ctx, 'skills', _Manager())
    assert result.status == 'failed'
    assert seen_clients, 'the manager saw the decided-path client'
    assert len(calls) == 1
    # The decision covers both hosts a tree sync reads.
    assert {
        sync_jobs._github.GITHUB_API_BASE,
        sync_jobs.SKILLS_REPO_URL,
    } <= set(calls[0])


async def test_vision_job_rides_the_decided_path(monkeypatch):
    calls = _spy_client(monkeypatch, sync_jobs)
    monkeypatch.setattr(vision, 'get_kie_api_key', lambda: 'k')

    async def fake_sync_once(_key, client, force=False):
        seen.append(client)
        return {'catalog': {'status': 'skipped'}}

    seen: list = []
    monkeypatch.setattr(
        'app.sync.jobs.vision_catalog_sync.sync_once', fake_sync_once
    )
    result = await sync_jobs._run_vision(SyncContext('vision_catalog', 'tick'))
    assert result.status is not None
    assert seen, 'the sync saw the decided-path client'
    assert {
        vision_catalog_sync._catalog_url(),
        vision_catalog_sync.PRICING_URL,
        vision_catalog_sync.MODELS_URL,
    } <= set(calls[0])


# ── image generation / webhook / MCP probe / skill fetch ─────────


async def test_image_generation_rides_the_decided_path(monkeypatch, tmp_path):
    calls = _spy_client(
        monkeypatch,
        vision,
        handler=lambda request: httpx.Response(200, json={'data': {}}),
    )
    monkeypatch.setattr(vision, 'is_fake', lambda: False)
    monkeypatch.setattr(vision, 'get_kie_api_key', lambda: 'k')

    class _M:  # the model record generate_image reads
        id = 'nano-banana'
        slug = 'test/slug'
        extra: dict = {}
        ref_array = False

    monkeypatch.setattr(vision, 'get_model', lambda _id: _M())
    with pytest.raises(RuntimeError, match='kie.ai createTask failed'):
        await vision.generate_image(
            prompt='p', model='m', reference_images=[], task_dir=tmp_path
        )
    assert len(calls) == 1
    assert any('kie.ai' in u for u in calls[0])


async def test_webhook_post_rides_the_decided_path(monkeypatch):
    calls = _spy_client(
        monkeypatch,
        notifiers.base,
        handler=lambda request: httpx.Response(200, json={'errcode': 0}),
    )
    resp, err = await notifiers.base.post(
        'https://hooks.example/w', label='test', json_payload={'a': 1}
    )
    assert err == '' and resp is not None
    assert calls == [('https://hooks.example/w',)]


async def test_mcp_http_probe_rides_the_decided_path(monkeypatch):
    calls = _spy_client(monkeypatch, custom_mcp_probe)

    def answer(request):
        return httpx.Response(
            200, json={'jsonrpc': '2.0', 'id': 1, 'result': {}}
        )

    # handler-level 500s make the probe fail; the spy is the pin
    with pytest.raises(custom_mcp_probe.ProbeError):
        await custom_mcp_probe._probe_http({
            'url': 'https://mcp.example/m',
            'headers': {},
        })
    assert calls == [('https://mcp.example/m',)]


async def test_skill_archive_stream_rides_the_decided_path(monkeypatch):
    calls = _spy_client(monkeypatch, skill_fetch)

    async def _no_guard(url):
        return None

    monkeypatch.setattr(skill_fetch, 'guard_url', _no_guard)
    monkeypatch.setattr(skill_fetch, '_check_literal_host', lambda url: None)
    with pytest.raises(skill_fetch.FetchError):
        async for _chunk in skill_fetch.open_archive_stream(
            'https://skills.example/a.tar.gz'
        ):
            pass
    assert calls == [('https://skills.example/a.tar.gz',)]


# ── the ads service: loopback stays direct, decided otherwise ─────


async def test_ads_request_rides_the_decided_path(monkeypatch):
    calls = _spy_client(
        monkeypatch,
        ads_client,
        handler=lambda request: httpx.Response(200, json={'ok': True}),
    )

    async def fake_credentials(_session):
        return 'https://ads.test-service.example', 'vas_test'

    monkeypatch.setattr(ads_client, '_credentials', fake_credentials)
    out = await ads_client.call(MagicMock(), '/facts')
    assert out == {'ok': True}
    assert calls == [('https://ads.test-service.example',)]


async def test_ads_loopback_stays_direct_past_a_dead_proxy(
    monkeypatch, tmp_path
):
    """The negative control for the loopback rule, with real sockets.

    A dead exported proxy plus the local stand-in: the decision drops
    the proxy (it cannot be trusted for this target) and the request
    goes direct — the bare client died exactly here, routing loopback
    into ``HTTPS_PROXY`` and never getting an answer.
    """

    async def handle(reader: asyncio.StreamReader, writer):
        line = await reader.readline()
        while line not in (b'\r\n', b'\n', b''):
            line = await reader.readline()
        body = b'{"ok": true}'
        writer.write(
            b'HTTP/1.1 200 OK\r\n'
            b'content-type: application/json\r\n'
            + f'content-length: {len(body)}\r\n'.encode()
            + b'connection: close\r\n\r\n'
            + body
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    try:
        host = f'http://127.0.0.1:{port}'

        async def fake_credentials(_session):
            return host, 'vas_test'

        monkeypatch.setattr(ads_client, '_credentials', fake_credentials)
        # A dead proxy as the only candidate: the decision must drop
        # it for this loopback target and go direct.
        monkeypatch.setenv('https_proxy', 'http://127.0.0.1:9')
        monkeypatch.setenv('http_proxy', 'http://127.0.0.1:9')
        monkeypatch.setattr('app.system_proxy.os_proxy', lambda: None)
        out = await ads_client.call(MagicMock(), '/facts', timeout=10)
        assert out == {'ok': True}
    finally:
        server.close()
        await server.wait_closed()
