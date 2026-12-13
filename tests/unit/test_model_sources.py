"""Unit tests for live model-list sources (``app.ai.model_sources``).

The OpenRouter preset's searchable picker is fed by a public catalog
fetch, disk-cached with a TTL. These tests pin the mapping (only
models served on the Anthropic Messages endpoint survive, with context
and vision metadata), the cache lifecycle (fresh hit, TTL refresh,
stale-on-failure) and the error surface. No test touches the network:
the fetch runs against an ``httpx.MockTransport``.
"""

import json
import time

import httpx
import pytest

from app.ai import model_sources as ms

pytestmark = pytest.mark.unit

# A trimmed but shape-true slice of OpenRouter's GET /api/v1/models.
CATALOG = {
    'data': [
        {
            'id': 'vendor/text-only',
            'name': 'Vendor: Text Only',
            'context_length': 1048576,
            'endpoints': ['/api/v1/chat/completions', '/api/v1/messages'],
            'architecture': {'input_modalities': ['text']},
        },
        {
            'id': 'vendor/vision',
            'name': 'Vendor: Vision',
            'context_length': 400000,
            'endpoints': ['/api/v1/messages'],
            'architecture': {'input_modalities': ['text', 'image']},
        },
        {
            # Served, but NOT on the Anthropic endpoint — a profile
            # here speaks Anthropic protocol only, so it must drop out.
            'id': 'vendor/other-protocol',
            'name': 'Vendor: Other Protocol',
            'context_length': 128000,
            'endpoints': ['/api/v1/chat/completions'],
            'architecture': {'input_modalities': ['text']},
        },
        {
            # Malformed entries are skipped, never fatal.
            'id': '',
            'name': 'Broken',
            'endpoints': ['/api/v1/messages'],
        },
        'not-a-dict',
    ]
}


def _body(model_id: str, name: str) -> dict:
    return httpx.Response(
        200,
        json={
            'data': [
                {
                    'id': model_id,
                    'name': name,
                    'context_length': 1000,
                    'endpoints': ['/api/v1/messages'],
                    'architecture': {'input_modalities': ['text']},
                }
            ]
        },
    )


@pytest.fixture
def cache_path(tmp_path, monkeypatch):
    """Point the source cache at a per-test file."""
    path = tmp_path / 'openrouter.json'
    monkeypatch.setattr(ms, '_cache_path', lambda _sid: path)
    return path


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class TestMapping:
    def test_only_anthropic_endpoint_models_survive(self):
        models = ms._map_openrouter(CATALOG)
        assert [m['id'] for m in models] == [
            'vendor/text-only',
            'vendor/vision',
        ]

    def test_metadata_is_mapped(self):
        by_id = {m['id']: m for m in ms._map_openrouter(CATALOG)}
        assert by_id['vendor/vision']['vision'] is True
        assert by_id['vendor/text-only']['vision'] is False
        assert by_id['vendor/vision']['context_length'] == 400000

    def test_sorted_by_name_then_id(self):
        models = ms._map_openrouter(CATALOG)
        names = [(m['name'].lower(), m['id']) for m in models]
        assert names == sorted(names)

    def test_non_dict_payload_is_empty(self):
        assert ms._map_openrouter([]) == []
        assert ms._map_openrouter(None) == []


class TestListModels:
    async def test_fetch_maps_and_caches(self, cache_path):
        seen = []

        def handler(request):
            seen.append(request.url)
            return httpx.Response(200, json=CATALOG)

        async with _client(handler) as client:
            models = await ms.list_models('openrouter', client=client)
        assert [m['id'] for m in models] == [
            'vendor/text-only',
            'vendor/vision',
        ]
        assert cache_path.exists()
        blob = json.loads(cache_path.read_text(encoding='utf-8'))
        assert blob['models'] == models
        assert seen, 'the catalog was actually fetched'

    async def test_fresh_cache_short_circuits_the_fetch(
        self, cache_path, monkeypatch
    ):
        async def _boom(_sid, _url, _client):
            raise AssertionError('must not fetch within the TTL')

        monkeypatch.setattr(ms, '_fetch', _boom)
        blob = {
            'fetched_at': time.time(),
            'models': [{'id': 'cached/model', 'name': 'Cached Model'}],
        }
        cache_path.write_text(json.dumps(blob), encoding='utf-8')
        models = await ms.list_models('openrouter')
        assert [m['id'] for m in models] == ['cached/model']

    async def test_stale_cache_serves_when_refresh_fails(
        self, cache_path, monkeypatch
    ):
        blob = {
            'fetched_at': 0,
            'models': [{'id': 'old/model', 'name': 'Old Model'}],
        }
        cache_path.write_text(json.dumps(blob), encoding='utf-8')

        def handler(request):
            return httpx.Response(500)

        async with _client(handler) as client:
            models = await ms.list_models('openrouter', client=client)
        assert [m['id'] for m in models] == ['old/model']

    async def test_no_cache_and_failed_fetch_raises(self, cache_path):
        def handler(request):
            raise httpx.ConnectError('refused')

        async with _client(handler) as client:
            with pytest.raises(ms.ModelSourceError):
                await ms.list_models('openrouter', client=client)

    async def test_unknown_source_rejected(self, cache_path):
        with pytest.raises(ms.ModelSourceError):
            await ms.list_models('no-such-source')


class TestRegistry:
    def test_openrouter_source_is_registered(self):
        assert 'openrouter' in ms.MODEL_SOURCES
