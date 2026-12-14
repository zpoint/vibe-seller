"""Live model lists for presets that serve a whole vendor catalog.

A preset's ``models`` dropdown in ``provider_presets.py`` is a curated
shortlist — right for a provider with a handful of ids, wrong for a
catalog of hundreds (OpenRouter serves ~380 models on its
Anthropic-compatible endpoint, and the ids rev weekly). A preset may
instead declare a ``model_source``: the name of a source here whose
model list is fetched live, cached on disk, and offered as a searchable
picker in the profile modal. The static shortlist stays as the
no-network fallback, and the free-text model field keeps accepting ANY
id, so nothing about the save contract changes: every choice is still
endpoint-validated on save.

The registry is data, not provider special-casing: any preset may name
any registered source, and a source is one URL plus a mapper. The
fetch needs NO credential — OpenRouter's model list is public — so a
source never handles keys.

The fetch rides the same decided network path as every other outbound
request (``app.update_check.release_client`` over
``app/system_proxy.decide_download_env``): a mainland-China user
without a working proxy would otherwise wait out a direct request to
openrouter.ai that may never answer, when their system proxy reaches
it fine. The save-time probe and the agent itself already decide their
path through ``app/ai/model_path.py``, which probes the OS proxy as a
candidate like any other.

Caching: one JSON file per source under ``cache/model_sources/``,
holding the mapped list plus a fetch timestamp, rewritten atomically.
Fresh within the TTL; after that the next request refreshes it and, if
the refresh fails, the stale list is served rather than an error (a
model list that is hours old beats no list; the save-time probe is
what actually guards the ids).
"""

import asyncio
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import time

import httpx

from app.env_options import Options
from app.update_check import release_client
from app.workspace.manager import VIBE_SELLER_DIR

logger = logging.getLogger(__name__)

# The Anthropic Messages endpoint on OpenRouter — the only models a
# vibe-seller profile can run are the ones served on it.
ANTHROPIC_ENDPOINT = '/api/v1/messages'

HTTP_TIMEOUT_S = 15.0
# A catalog barely moves in a day; the picker wants "what exists", not
# a live feed. (A refresh is one cheap GET whenever the TTL lapses.)
CACHE_TTL_S = 24 * 3600
# Hard ceilings on what we admit into the cache/UI from a fetched body.
_MAX_MODELS = 1000
_MAX_TEXT = 200


class ModelSourceError(RuntimeError):
    """A model source could not be listed (and no stale cache exists)."""


@dataclass
class ModelSource:
    """One fetchable model catalog."""

    #: Options member naming the env var that overrides the URL (tests
    #: and conftest point it at a local stand-in; the default is the
    #: vendor's public endpoint).
    url_option: Options
    ttl_s: float = CACHE_TTL_S


# Registered sources, keyed by the ``model_source`` value a preset
# names. provider_presets_sync validates preset fields against these
# keys; an unknown key there drops the field (the preset keeps working
# without the live picker).
MODEL_SOURCES: dict[str, ModelSource] = {
    # OpenRouter's public catalog. A model entry lists the endpoints
    # it is served on; only ids that include the Anthropic Messages
    # endpoint can back an Anthropic-protocol profile, so the mapper
    # filters to those and flags image input for the vision badge.
    'openrouter': ModelSource(
        url_option=Options.OPENROUTER_MODELS_URL,
    ),
}


def _cache_path(source_id: str):
    return VIBE_SELLER_DIR / 'cache' / 'model_sources' / f'{source_id}.json'


def _map_openrouter(payload: object) -> list[dict]:
    """OpenRouter ``GET /api/v1/models`` body → picker entries.

    Keeps the models served on the Anthropic Messages endpoint, mapped
    to the flat shape the picker renders: ``id``, ``name``,
    ``context_length`` (tokens) and ``vision`` (image input). Fields
    are length-capped and types coerced; a malformed entry is skipped,
    never fatal.
    """
    if not isinstance(payload, dict):
        return []
    out: list[dict] = []
    for entry in payload.get('data') or []:
        if not isinstance(entry, dict):
            continue
        if ANTHROPIC_ENDPOINT not in (entry.get('endpoints') or []):
            continue
        model_id = entry.get('id')
        name = entry.get('name')
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        if not isinstance(name, str) or not name.strip():
            continue
        ctx = entry.get('context_length')
        item = {
            'id': model_id.strip()[:_MAX_TEXT],
            'name': name.strip()[:_MAX_TEXT],
        }
        if isinstance(ctx, int) and ctx > 0:
            item['context_length'] = ctx
        modalities = entry.get('architecture', {})
        if isinstance(modalities, dict):
            inputs = modalities.get('input_modalities')
            if isinstance(inputs, list):
                item['vision'] = 'image' in inputs
        out.append(item)
    out.sort(key=lambda m: (m['name'].lower(), m['id']))
    return out[:_MAX_MODELS]


# source id → mapper for that vendor's models response.
_MAPPERS = {'openrouter': _map_openrouter}


def _read_cache(source_id: str) -> dict | None:
    """The cached ``{fetched_at, models}``, or None on any doubt."""
    try:
        blob = json.loads(_cache_path(source_id).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict) or not isinstance(blob.get('models'), list):
        return None
    return blob


async def _fetch(
    source_id: str, url: str, client: httpx.AsyncClient | None
) -> list[dict] | None:
    """Fetch and map the catalog; ``None`` when the source fails.

    Without an injected *client* (tests), the client is built on the
    decided network path for this URL — ``release_client``, the same
    helper the update checks use — so the fetch follows the working
    proxy when there is one instead of a bare env-only read.
    """
    mapper = _MAPPERS.get(source_id)
    if mapper is None:
        return None
    owns = client is None
    if owns:
        client = await release_client(url)
    try:
        try:
            resp = await client.get(url, timeout=HTTP_TIMEOUT_S)
        except httpx.HTTPError as e:
            logger.debug('Model list fetch from %s failed: %s', url, e)
            return None
        if resp.status_code != 200:
            logger.debug(
                'Model list fetch from %s: HTTP %s', url, resp.status_code
            )
            return None
        try:
            payload = resp.json()
        except (json.JSONDecodeError, ValueError):
            return None
        return mapper(payload)
    finally:
        if owns:
            await client.aclose()


async def list_models(
    source_id: str, *, client: httpx.AsyncClient | None = None
) -> list[dict]:
    """The source's model list, cache-first; raises ModelSourceError.

    Within the TTL the cache is the answer. Past it the next call
    refreshes; a failed refresh serves the stale list (models rarely
    disappear within a day, and save-time validation catches the ones
    that do). Only a refresh failure with NO cache at all is an error.
    """
    source = MODEL_SOURCES.get(source_id)
    if source is None:
        raise ModelSourceError(f'unknown model source: {source_id}')
    cached = await asyncio.to_thread(_read_cache, source_id)
    if cached is not None:
        age = time.time() - float(cached.get('fetched_at') or 0)
        if age < source.ttl_s:
            return cached['models']

    url = source.url_option.get().strip()
    models = await _fetch(source_id, url, client)
    if models is None:
        if cached is not None:
            return cached['models']
        raise ModelSourceError(f'could not list models from {url}')
    if models:
        blob = {'fetched_at': time.time(), 'models': models}
        await asyncio.to_thread(_write_cache, _cache_path(source_id), blob)
    return models


def _write_cache(path: Path, blob: dict) -> None:
    """Persist the cache atomically (tmp + rename), never raising."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f'{path.name}.tmp'
        tmp.write_text(json.dumps(blob), encoding='utf-8')
        os.replace(tmp, path)
    except OSError as e:  # a cache write must never fail the request
        logger.debug('Model list cache write failed: %s', e)
