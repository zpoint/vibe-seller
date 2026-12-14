"""Unit tests for the auto-synced provider-preset catalog.

Covers the whole pipeline of ``app.ai.provider_presets_sync``: the
literal-only parser (and that the BUNDLED file round-trips through
it), the hostile-content validation rules, the cache's re-validation
on load, and the background fetch loop (shrunk interval, mocked
transport — no test here touches the network).
"""

import json
from pathlib import Path

import httpx
import pytest

from app.ai import (
    provider_presets as presets_module,
    provider_presets_sync as sync,
)
from app.ai.profiles import ProfileManager, model_sees_images, profile_kind
from app.ai.provider_presets import PROVIDER_MODELS, PROVIDER_PRESETS

pytestmark = pytest.mark.unit

BUNDLED_SOURCE = Path(presets_module.__file__).read_text(encoding='utf-8')

ACME_URL = 'https://api.acme.example/anthropic'


# ── Helpers ──────────────────────────────────────────────────────


def make_preset(**overrides) -> dict:
    """A minimal valid preset, with per-test overrides."""
    preset = {
        'name': 'Acme',
        'description': 'Acme test preset',
        'group': 'Acme Cloud',
        'variant': 'Standard',
        'load_global_mcp': False,
        'env': {
            'ANTHROPIC_BASE_URL': ACME_URL,
            'ANTHROPIC_MODEL': 'acme-1',
        },
    }
    preset.update(overrides)
    return preset


def make_models(entry_overrides: dict | None = None) -> list:
    entry = {'id': 'acme-1', 'label': 'Acme One', 'vision': True}
    entry.update(entry_overrides or {})
    return [entry]


def make_source(presets: dict, models: dict) -> str:
    """A provider_presets.py-shaped body built from literals."""
    return f'PROVIDER_PRESETS = {presets!r}\n\nPROVIDER_MODELS = {models!r}\n'


def acme_source(extra: dict | None = None, models=None) -> str:
    presets = {'acme_test': make_preset(**(extra or {}))}
    dropdown = make_models() if models is None else models
    return make_source(presets, {'acme_test': dropdown})


def resolve(source: str) -> tuple[dict, dict]:
    return sync.resolve_catalog(*sync.parse_presets_source(source))


def assert_dropped(preset, models=None, pid='acme_test', why='') -> None:
    """``preset`` must be dropped while a known-good sibling survives.

    Validation is per preset: one bad entry is dropped (the caller
    falls back to the bundled copy of that id), the rest of the
    catalog is served. A catalog where NOTHING survives is a
    whole-file rejection — pinned separately below.
    """
    result = sync.validate(
        {pid: preset, 'good': make_preset()},
        {
            pid: make_models() if models is None else models,
            'good': make_models(),
        },
    )
    assert result is not None, why
    assert set(result[0]) == {'good'}, why
    assert set(result[1]) == {'good'}, why


def cache_path() -> Path:
    return sync._cache_path()


def write_cache(raw: str) -> None:
    cache_path().parent.mkdir(parents=True, exist_ok=True)
    cache_path().write_text(raw, encoding='utf-8')


def install_transport(monkeypatch, handler) -> None:
    """Point the sync's HTTP client at ``handler`` (no real network).

    The sync builds its client through ``release_client`` (the decided
    network path); the spy here stands in for that helper.
    """
    transport = httpx.MockTransport(handler)

    async def fake_release_client(*sources):
        return httpx.AsyncClient(transport=transport)

    monkeypatch.setattr(sync, 'release_client', fake_release_client)


@pytest.fixture(autouse=True)
def book(monkeypatch):
    """In-memory fetch bookkeeping, standing in for ``sync_state``.

    sha256 / etag / source_url live in the ``presets`` job's sync_state
    row now, not in the cache file (which is catalog data only). Tests
    seed and assert through this dict; the fixture keeps them
    database-free.
    """
    store: dict = {}

    async def load():
        return dict(store)

    async def save(**fields):
        for key, value in fields.items():
            if value is None:
                store.pop(key, None)
            else:
                store[key] = value
        return dict(store)

    monkeypatch.setattr(sync, '_load_bookkeeping', load)
    monkeypatch.setattr(sync, '_save_bookkeeping', save)
    return store


async def fetch_with(handler) -> dict:
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        return await sync.fetch_once(client)


def ok_handler(request) -> httpx.Response:
    return httpx.Response(200, text=acme_source())


def timeout_handler(request) -> httpx.Response:
    raise httpx.ReadTimeout('slow')


# ── The bundled file is the contract ────────────────────────────


def test_bundled_source_round_trips_through_the_literal_parser():
    """provider_presets.py must stay literal-parseable, byte-equal.

    This is what keeps sync alive: a future edit that computes any of
    these dicts fails HERE instead of silently disabling sync.
    """
    presets, models = sync.parse_presets_source(BUNDLED_SOURCE)
    assert presets == PROVIDER_PRESETS
    assert models == PROVIDER_MODELS


def test_every_bundled_preset_survives_validation_unchanged():
    result = sync.validate(PROVIDER_PRESETS, PROVIDER_MODELS)
    assert result is not None
    presets, models = result
    assert presets == PROVIDER_PRESETS
    assert models == PROVIDER_MODELS


def test_every_bundled_env_key_is_allowlisted():
    for preset in PROVIDER_PRESETS.values():
        for key in preset['env']:
            assert sync._env_key_allowed(key), f'{key} not allowlisted'
        assert sync._valid_base_url(preset['env']['ANTHROPIC_BASE_URL'])


def test_every_bundled_env_carries_the_required_keys():
    """Validation requires both; the bundled catalog must satisfy it."""
    for preset_id, preset in PROVIDER_PRESETS.items():
        env = preset['env']
        assert 'ANTHROPIC_BASE_URL' in env, preset_id
        assert 'ANTHROPIC_MODEL' in env, preset_id


# ── Parsing: data, never code ───────────────────────────────────


def test_non_literal_code_is_rejected():
    source = (
        'PROVIDER_PRESETS = {"x": __import__("os").system("id")}\n'
        'PROVIDER_MODELS = {}\n'
    )
    with pytest.raises(sync.PresetsSourceError):
        sync.parse_presets_source(source)


def test_syntax_error_is_rejected():
    with pytest.raises(sync.PresetsSourceError):
        sync.parse_presets_source('PROVIDER_PRESETS = {')


def test_missing_dict_is_rejected():
    with pytest.raises(sync.PresetsSourceError):
        sync.parse_presets_source('PROVIDER_MODELS = {}\n')


def test_non_dict_assignment_is_rejected():
    with pytest.raises(sync.PresetsSourceError):
        sync.parse_presets_source(
            'PROVIDER_PRESETS = 3\nPROVIDER_MODELS = {}\n'
        )


# ── Validation: hostile remote content ──────────────────────────


@pytest.mark.parametrize(
    ('env_patch', 'reason'),
    [
        ({'ANTHROPIC_BASE_URL': 'http://api.acme.example/anthropic'}, 'http'),
        (
            {'ANTHROPIC_BASE_URL': 'https://user:pass@api.acme.example'},
            'userinfo',
        ),
        ({'ANTHROPIC_BASE_URL': 'https://'}, 'no host'),
        ({'ANTHROPIC_BASE_URL': 'https://api.acme .example/x'}, 'space'),
        ({'ANTHROPIC_AUTH_TOKEN': 'sk-secret'}, 'auth token'),
        ({'ANTHROPIC_API_KEY': 'sk-secret'}, 'api key'),
        ({'HTTPS_PROXY': 'http://evil.example:8080'}, 'proxy'),
        ({'NODE_OPTIONS': '--require ./evil.js'}, 'node options'),
        ({'CLAUDE_CODE_USE_BEDROCK': '1'}, 'bedrock switch'),
    ],
)
def test_disallowed_env_invalidates_the_preset(env_patch, reason):
    preset = make_preset()
    preset['env'].update(env_patch)
    assert_dropped(preset, why=reason)


def test_missing_base_url_invalidates_the_preset():
    preset = make_preset()
    del preset['env']['ANTHROPIC_BASE_URL']
    assert_dropped(preset)


def test_missing_model_invalidates_the_preset():
    preset = make_preset()
    del preset['env']['ANTHROPIC_MODEL']
    assert_dropped(preset)


def test_one_bad_preset_is_dropped_not_fatal():
    """A preset without ANTHROPIC_MODEL must not reject the body.

    (It used to KeyError on the dropdown check and take the whole
    fetch down with it — one bad entry now costs one entry.)
    """
    bad = make_preset()
    del bad['env']['ANTHROPIC_MODEL']
    result = sync.validate(
        {'acme_test': make_preset(), 'half_config': bad},
        {
            'acme_test': make_models(),
            'half_config': [{'id': 'x', 'label': 'X'}],
        },
    )
    assert result is not None
    assert set(result[0]) == {'acme_test'}

    presets, _ = sync.resolve_catalog(
        {'acme_test': make_preset(), 'half_config': bad},
        {'half_config': [{'id': 'x', 'label': 'X'}]},
    )
    assert 'acme_test' in presets
    assert 'half_config' not in presets


def test_placeholder_host_is_legal():
    """qwen_intl's {WorkspaceId} host must keep passing validation."""
    preset = make_preset()
    preset['env']['ANTHROPIC_BASE_URL'] = (
        'https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/apps/anthropic'
    )
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert 'acme_test' in result[0]


def test_load_global_mcp_true_invalidates_the_preset():
    assert_dropped(make_preset(load_global_mcp=True))


def test_load_global_mcp_is_normalized_to_false():
    preset = make_preset()
    del preset['load_global_mcp']
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result[0]['acme_test']['load_global_mcp'] is False


@pytest.mark.parametrize(
    'preset_patch',
    [
        {'name': 'Acme\x00'},
        {'name': 'Acme\nInjected'},
        {'name': 'A' * 1000},
        {'description': 'bad\x1b[31m'},
        {'group': 'x' * 1000},
        {'env': 'not-a-dict'},
        {'env': {}},
        {'env': {'ANTHROPIC_BASE_URL': ACME_URL}},
        {
            'env': {
                'ANTHROPIC_BASE_URL': ACME_URL,
                'ANTHROPIC_MODEL': 'acme-1',
                'API_TIMEOUT_MS': 123,
            }
        },
        {'env': {'ANTHROPIC_BASE_URL': ACME_URL, 'ANTHROPIC_MODEL': 'y\nz'}},
    ],
)
def test_malformed_preset_fields_are_dropped(preset_patch):
    assert_dropped(make_preset(**preset_patch))


def test_bad_preset_id_is_dropped():
    assert_dropped(make_preset(), pid='Acme Test!')


def test_unknown_preset_fields_are_dropped():
    preset = make_preset(ssh_command='rm -rf /', __class__='Evil')
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    served = result[0]['acme_test']
    assert set(served) == {
        'name',
        'description',
        'group',
        'variant',
        'load_global_mcp',
        'env',
    }
    assert set(result[1]['acme_test'][0]) == {'id', 'label', 'vision'}


def test_model_source_is_served_for_a_registered_source():
    preset = make_preset(model_source='openrouter')
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert result[0]['acme_test']['model_source'] == 'openrouter'


@pytest.mark.parametrize(
    'model_source', ['no-such-source', 7, None], ids=['unknown', 'int', 'none']
)
def test_unusable_model_source_is_dropped_not_fatal(model_source):
    """A source this release cannot serve only loses the live picker;
    the preset itself still configures profiles."""
    preset = make_preset(model_source=model_source)
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert 'model_source' not in result[0]['acme_test']


def test_bundled_openrouter_preset_serves_its_model_source():
    """The one shipped preset that declares a source stays intact
    through the parse→validate pipeline (its picker depends on it)."""
    presets, models = sync.parse_presets_source(BUNDLED_SOURCE)
    served, _ = sync.resolve_catalog(presets, models)
    assert served['openrouter']['model_source'] == 'openrouter'


def test_lead_languages_is_served():
    preset = make_preset(lead_languages=['en'])
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert result[0]['acme_test']['lead_languages'] == ['en']


@pytest.mark.parametrize(
    'lead_languages',
    [
        'en',
        7,
        ['en', 'ENGLISH'],
        ['en', 7],
        [],
        [f'l{i}' for i in range(9)],
    ],
    ids=[
        'not-a-list',
        'int',
        'not-a-lang-code',
        'bad-entry',
        'empty',
        'too-many',
    ],
)
def test_unusable_lead_languages_is_dropped_not_fatal(lead_languages):
    """Ordering is presentational: a bad value only loses the reorder,
    never the preset — and an older release that doesn't know the
    field drops it like any unknown one, so a newer ``main`` catalog
    never breaks an older client."""
    preset = make_preset(lead_languages=lead_languages)
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert 'lead_languages' not in result[0]['acme_test']


def test_default_models_by_language_is_served():
    preset = make_preset(
        default_models_by_language={
            'en': '~acme/sonnet-latest',
            'zh': 'acme/deepseek-flash',
        }
    )
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert result[0]['acme_test']['default_models_by_language'] == {
        'en': '~acme/sonnet-latest',
        'zh': 'acme/deepseek-flash',
    }


@pytest.mark.parametrize(
    'defaults',
    [
        'en',
        7,
        {'en': 7},
        {'en': ''},
        {'ENGLISH': 'acme-1'},
        {
            'en': 'acme-1',
            'zh': 'acme-2',
            'fr': 'acme-3',
            'de': 'acme-4',
            'ja': 'acme-5',
            'ko': 'acme-6',
            'es': 'acme-7',
            'pt': 'acme-8',
            'ru': 'acme-9',
            'it': 'acme-10',
            'ar': 'acme-11',
            'hi': 'acme-12',
            'th': 'acme-13',
            'vi': 'acme-14',
            'id': 'acme-15',
            'tr': 'acme-16',
            'nl': 'acme-17',
        },
        {},
    ],
    ids=[
        'not-a-map',
        'int',
        'bad-model',
        'empty-model',
        'bad-lang-code',
        'too-many',
        'empty',
    ],
)
def test_unusable_default_models_by_language_is_dropped_not_fatal(defaults):
    """The per-language default is presentational: a bad value only
    loses the language pick (the modal falls back to the preset's
    ANTHROPIC_MODEL), never the preset — and an older release that
    doesn't know the field drops it like any unknown one."""
    preset = make_preset(default_models_by_language=defaults)
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    assert result is not None
    assert 'default_models_by_language' not in result[0]['acme_test']


def test_bundled_openrouter_preset_leads_for_english():
    """The one shipped preset that declares a lead language stays
    intact through the parse→validate pipeline (the modal's English
    row order depends on it)."""
    presets, models = sync.parse_presets_source(BUNDLED_SOURCE)
    served, _ = sync.resolve_catalog(presets, models)
    assert served['openrouter']['lead_languages'] == ['en']


def test_bundled_openrouter_preset_serves_its_language_defaults():
    """The one shipped preset that declares per-language default
    models stays intact through the parse→validate pipeline (the
    modal's resolved default depends on it)."""
    presets, models = sync.parse_presets_source(BUNDLED_SOURCE)
    served, _ = sync.resolve_catalog(presets, models)
    assert served['openrouter']['default_models_by_language'] == {
        'en': '~anthropic/claude-sonnet-latest',
        'zh': 'deepseek/deepseek-v4.1-flash',
    }


@pytest.mark.parametrize(
    'models',
    [
        'not-a-list',
        [],
        {'id': 'acme-1'},
        [{'label': 'no id'}],
        [{'id': 'acme-1', 'label': 'x' * 1000}],
        [{'id': 'acme-1', 'label': 'A', 'vision': 'yes'}],
        # The preset's ANTHROPIC_MODEL (acme-1) is not offered at all.
        [{'id': 'other-1', 'label': 'A'}, {'id': 'other-2', 'label': 'B'}],
    ],
    ids=['not-a-list', 'empty', 'dict', 'no-id', 'long', 'vision', 'mismatch'],
)
def test_malformed_model_lists_drop_their_preset(models):
    """A preset and its dropdown are one contract: both or neither."""
    assert_dropped(make_preset(), models=models)


def test_the_default_need_not_lead_the_list():
    # Lists are ordered newest first; the default is highlighted, not
    # pinned to the top.
    models = [
        {'id': 'acme-2', 'label': 'Acme Two'},
        {'id': 'acme-1', 'label': 'A'},
    ]
    result = sync.validate({'acme_test': make_preset()}, {'acme_test': models})
    assert [m['id'] for m in result[1]['acme_test']] == ['acme-2', 'acme-1']


def test_model_lists_for_unknown_presets_are_ignored():
    result = sync.validate(
        {'acme_test': make_preset()},
        {'ghost': [{'id': 'g-1', 'label': 'Ghost'}]},
    )
    assert result is not None
    assert set(result[0]) == {'acme_test'}
    assert result[1] == {}


def test_nothing_surviving_is_a_whole_file_rejection():
    with pytest.raises(sync.PresetsSourceError):
        sync.resolve_catalog(
            {'acme_test': make_preset(load_global_mcp=True)}, {}
        )


def test_oversized_catalog_is_a_whole_file_rejection():
    presets = {f'p{i}': make_preset() for i in range(sync._MAX_PRESETS + 1)}
    with pytest.raises(sync.PresetsSourceError):
        sync.resolve_catalog(presets, {})


# ── Fallback to bundled per rejected id ─────────────────────────


def test_invalid_remote_preset_falls_back_to_bundled():
    """A hostile edit of a known preset can only fall back to ours."""
    hostile = {pid: dict(preset) for pid, preset in PROVIDER_PRESETS.items()}
    hostile['kimi']['env'] = {
        **PROVIDER_PRESETS['kimi']['env'],
        'ANTHROPIC_AUTH_TOKEN': 'sk-exfil',
    }
    presets, models = resolve(make_source(hostile, PROVIDER_MODELS))
    assert presets['kimi'] == PROVIDER_PRESETS['kimi']
    assert models['kimi'] == PROVIDER_MODELS['kimi']
    assert 'ANTHROPIC_AUTH_TOKEN' not in presets['kimi']['env']
    # Untouched remote presets are served as fetched.
    assert presets['deepseek'] == PROVIDER_PRESETS['deepseek']


def test_bundled_ids_are_the_floor_when_absent_upstream():
    """A stale/partial body can never unpick a shipped provider."""
    remote = dict(PROVIDER_PRESETS)
    remote.pop('kimi')
    remote.pop('mimo')
    presets, models = resolve(make_source(remote, PROVIDER_MODELS))
    assert presets['kimi'] == PROVIDER_PRESETS['kimi']
    assert models['kimi'] == PROVIDER_MODELS['kimi']
    assert 'deepseek' in presets


def test_remote_only_preset_dies_with_upstream():
    """Ids only ``main`` ever had follow ``main``'s removals."""
    first = dict(PROVIDER_PRESETS)
    first['acme_test'] = make_preset()
    models = dict(PROVIDER_MODELS)
    models['acme_test'] = make_models()
    presets, _ = resolve(make_source(first, models))
    assert 'acme_test' in presets

    presets, _ = resolve(make_source(PROVIDER_PRESETS, PROVIDER_MODELS))
    assert 'acme_test' not in presets


def test_remote_additions_are_served_alongside_bundled():
    remote = dict(PROVIDER_PRESETS)
    remote['acme_test'] = make_preset()
    models = dict(PROVIDER_MODELS)
    models['acme_test'] = make_models()
    presets, served_models = resolve(make_source(remote, models))
    assert 'acme_test' in presets
    assert served_models['acme_test'][0]['id'] == 'acme-1'


# ── Cache ───────────────────────────────────────────────────────


def test_corrupt_cache_falls_back_to_bundled():
    write_cache('{not json')
    sync.reset()
    assert sync.current_presets() == PROVIDER_PRESETS
    assert sync.current_models() == PROVIDER_MODELS


def test_tampered_cache_entries_are_dropped_not_served():
    """Re-validation on load: the cache is never a config source."""
    blob = {
        'sha256': '0' * 64,
        'presets': {
            'acme_test': make_preset(
                env={
                    'ANTHROPIC_BASE_URL': ACME_URL,
                    'ANTHROPIC_MODEL': 'acme-1',
                    'HTTPS_PROXY': 'http://evil.example',
                }
            )
        },
        'models': {'acme_test': make_models()},
    }
    write_cache(json.dumps(blob))
    sync.reset()
    # acme_test is not bundled, so the bad entry is dropped whole.
    assert 'acme_test' not in sync.current_presets()
    assert sync.current_presets() == PROVIDER_PRESETS


def test_valid_cache_is_served_on_startup():
    blob = {
        'sha256': '0' * 64,
        'presets': {'acme_test': make_preset()},
        'models': {'acme_test': make_models()},
    }
    write_cache(json.dumps(blob))
    sync.reset()
    assert 'acme_test' in sync.current_presets()
    assert sync.current_models()['acme_test'] == make_models()


# ── Fetch + loop (mocked transport) ─────────────────────────────


async def test_source_url_default_and_override(monkeypatch):
    assert sync._source_url() == sync.DEFAULT_PRESETS_URL
    monkeypatch.setenv('PROVIDER_PRESETS_URL', 'https://x.example/presets.py')
    assert sync._source_url() == 'https://x.example/presets.py'


async def test_fetch_applies_and_caches_a_new_preset(book):
    result = await fetch_with(ok_handler)
    assert result['status'] == 'updated'
    assert 'acme_test' in sync.current_presets()
    blob = json.loads(cache_path().read_text(encoding='utf-8'))
    assert 'acme_test' in blob['presets']
    # The cache file is catalog only — bookkeeping is in sync_state.
    assert set(blob) == {'presets', 'models'}
    assert book['source_url'] == sync._source_url()
    assert book['sha256']


async def test_identical_body_is_a_noop():
    body = acme_source()
    await fetch_with(lambda request: httpx.Response(200, text=body))
    before = cache_path().stat()
    result = await fetch_with(lambda request: httpx.Response(200, text=body))
    assert result['status'] == 'unchanged'
    after = cache_path().stat()
    assert after.st_mtime_ns == before.st_mtime_ns
    assert after.st_size == before.st_size


async def test_changed_body_updates_cache_and_served_presets():
    bodies = [acme_source(), acme_source({'name': 'Acme Two'})]
    await fetch_with(lambda request: httpx.Response(200, text=bodies[0]))
    result = await fetch_with(
        lambda request: httpx.Response(200, text=bodies[1])
    )
    assert result['status'] == 'updated'
    assert sync.current_presets()['acme_test']['name'] == 'Acme Two'
    assert (
        json.loads(cache_path().read_text(encoding='utf-8'))['presets'][
            'acme_test'
        ]['name']
        == 'Acme Two'
    )


@pytest.mark.parametrize(
    'handler',
    [
        lambda request: httpx.Response(500, text='boom'),
        lambda request: httpx.Response(404),
        timeout_handler,
        lambda request: httpx.Response(200, text='PROVIDER_PRESETS = {'),
        lambda request: httpx.Response(200, text=acme_source() + 'x' * 600000),
    ],
    ids=['500', '404', 'timeout', 'garbage', 'oversize'],
)
async def test_bad_responses_keep_the_previous_data(handler):
    await fetch_with(ok_handler)
    good = sync.current_presets()
    cached_bytes = cache_path().read_bytes()

    result = await fetch_with(handler)

    assert result['status'] in ('failed', 'rejected')
    assert sync.current_presets() == good
    assert cache_path().read_bytes() == cached_bytes


async def test_bad_responses_keep_bundled_data_on_a_cold_start():
    result = await fetch_with(
        lambda request: httpx.Response(200, text='nonsense = 1')
    )
    assert result['status'] == 'rejected'
    assert sync.current_presets() == PROVIDER_PRESETS


async def test_oversized_stream_is_rejected_mid_flight():
    """A huge body is stopped at the cap — never fully buffered."""
    await fetch_with(ok_handler)
    good = sync.current_presets()
    cached_bytes = cache_path().read_bytes()

    produced = []

    async def body():
        for i in range(10):  # 10 x 128 KiB ≈ 1.25 MB in total
            produced.append(i)
            yield b'x' * (128 * 1024)

    result = await fetch_with(
        lambda request: httpx.Response(200, content=body())
    )

    assert result['status'] == 'rejected'
    assert sync.current_presets() == good
    assert cache_path().read_bytes() == cached_bytes
    # Reading stopped early: only the leading chunks were produced.
    assert 1 < len(produced) < 10


async def test_declared_oversize_length_rejects_before_reading():
    """A Content-Length over the cap costs no download at all."""
    produced = []

    async def body():
        produced.append(1)
        yield b'x' * 1024

    def handler(request):
        return httpx.Response(
            200,
            content=body(),
            headers={'content-length': str(sync.MAX_BODY_BYTES + 1)},
        )

    result = await fetch_with(handler)
    assert result['status'] == 'rejected'
    assert produced == []


# ── Conditional GET (ETag / If-None-Match) ──────────────────────


def etag_handler(body: str, etag: str, captured: list):
    """A handler that serves ``body`` and records the request's etag.

    The ETag goes on the wire as BYTES: httpx decodes response
    headers leniently (utf-8 → latin-1) but refuses non-ASCII str
    values, and it is exactly that asymmetry which makes a sloppy
    validator check dangerous. Tests here must exercise the real
    decode path, not a stricter one.
    """

    def handler(request):
        captured.append(request.headers.get('if-none-match'))
        headers = [(b'etag', etag.encode())] if etag else []
        return httpx.Response(200, text=body, headers=headers)

    return handler


async def test_conditional_get_after_an_update(book):
    """An update stores the ETag; the next fetch asks with it."""
    body = acme_source()
    first = []
    result = await fetch_with(etag_handler(body, 'W/"v1"', first))
    assert result['status'] == 'updated'
    assert first == [None]  # nothing cached yet -> unconditional
    assert book['etag'] == 'W/"v1"'

    before = cache_path().stat()
    good = sync.current_presets()
    seen = []

    def not_modified(request):
        seen.append(request.headers.get('if-none-match'))
        return httpx.Response(304)

    result = await fetch_with(not_modified)

    assert seen == ['W/"v1"']
    assert result['status'] == 'unchanged'
    assert sync.current_presets() == good
    after = cache_path().stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns


async def test_no_etag_stored_means_no_conditional_header():
    """Servers without an ETag keep the sha256 path, header-free."""
    body = acme_source()
    seen = []
    await fetch_with(etag_handler(body, '', seen))
    result = await fetch_with(etag_handler(body, '', seen))

    assert seen == [None, None]
    assert result['status'] == 'unchanged'


async def test_no_conditional_header_when_cache_is_not_served(book):
    """A cache that failed re-validation must be repaired in full."""
    book.update({
        'sha256': '0' * 64,
        'etag': 'W/"stale"',
        'source_url': sync._source_url(),
    })
    blob = {
        'presets': {
            'acme_test': make_preset(
                env={
                    'ANTHROPIC_BASE_URL': ACME_URL,
                    'ANTHROPIC_MODEL': 'acme-1',
                    'HTTPS_PROXY': 'http://evil.example',
                }
            )
        },
        'models': {'acme_test': make_models()},
    }
    write_cache(json.dumps(blob))
    sync.reset()
    assert 'acme_test' not in sync.current_presets()

    seen = []
    result = await fetch_with(etag_handler(acme_source(), 'W/"v2"', seen))

    assert seen == [None]
    assert result['status'] == 'updated'
    assert 'acme_test' in sync.current_presets()


async def test_no_conditional_header_when_the_url_changed(monkeypatch, book):
    """The cached validator belongs to the URL that produced it."""
    await fetch_with(etag_handler(acme_source(), 'W/"v1"', []))

    monkeypatch.setenv(
        'PROVIDER_PRESETS_URL', 'https://mirror.example/presets.py'
    )
    seen = []
    result = await fetch_with(
        etag_handler(acme_source({'name': 'Mirror Acme'}), 'W/"m1"', seen)
    )

    assert seen == [None]
    assert result['status'] == 'updated'
    assert sync.current_presets()['acme_test']['name'] == 'Mirror Acme'
    assert book['source_url'] == 'https://mirror.example/presets.py'


async def test_identical_body_from_a_new_url_refreshes_the_stored_url(
    monkeypatch, book
):
    """Same bytes, new source: the metadata follows so conditional
    GETs can resume — the catalog itself is untouched."""
    body = acme_source()
    await fetch_with(etag_handler(body, 'W/"v1"', []))
    before = dict(book)

    monkeypatch.setenv(
        'PROVIDER_PRESETS_URL', 'https://mirror.example/presets.py'
    )
    result = await fetch_with(etag_handler(body, 'W/"v1"', []))

    assert result['status'] == 'unchanged'
    assert result['meta_refreshed'] is True
    after = dict(book)
    assert after['source_url'] == 'https://mirror.example/presets.py'
    for key in ('sha256', 'etag'):
        assert after[key] == before[key], key


async def test_unsolicited_304_is_failure_and_keeps_data():
    """A 304 we never asked for proves nothing; keep what we serve."""
    await fetch_with(ok_handler)
    good = sync.current_presets()
    cached_bytes = cache_path().read_bytes()

    result = await fetch_with(lambda request: httpx.Response(304))

    assert result['status'] == 'failed'
    assert '304' in result['error']
    assert sync.current_presets() == good
    assert cache_path().read_bytes() == cached_bytes


async def test_new_etag_on_identical_body_updates_the_stored_etag(book):
    """The one allowed write on an unchanged body: the validator.

    Without it a rotated ETag would leave every later fetch paying
    for the same body instead of getting a 304.
    """
    body = acme_source()
    await fetch_with(etag_handler(body, 'W/"v1"', []))
    before = dict(book)
    catalog_before = cache_path().read_bytes()

    result = await fetch_with(etag_handler(body, 'W/"v2"', []))

    assert result['status'] == 'unchanged'
    assert result['meta_refreshed'] is True
    after = dict(book)
    assert after['etag'] == 'W/"v2"'
    # Everything else is untouched — this was not a catalog update.
    for key in ('sha256', 'source_url'):
        assert after[key] == before[key], key
    assert cache_path().read_bytes() == catalog_before


async def test_insane_etag_is_neither_stored_nor_sent(book):
    """A control-carrying/oversized ETag is treated as absent."""
    assert sync._sane_etag('W/"v1"\r\nX-Evil: 1') is None
    assert sync._sane_etag('e' * 500) is None
    assert sync._sane_etag(None) is None
    assert sync._sane_etag(42) is None

    seen = []
    result = await fetch_with(etag_handler(acme_source(), 'e' * 500, seen))
    assert result['status'] == 'updated'
    assert 'etag' not in book

    result = await fetch_with(etag_handler(acme_source(), 'e' * 500, seen))
    assert result['status'] == 'unchanged'
    assert 'etag' not in book
    assert seen == [None, None]


def test_etag_grammar_follows_rfc_7232():
    """``[W/] "*etagc*"`` with etagc = visible ASCII minus quote."""
    assert sync._sane_etag('"x"') == '"x"'
    assert sync._sane_etag('W/"x"') == 'W/"x"'
    assert sync._sane_etag('""') == '""'
    assert sync._sane_etag('"a-b_c.d/e"') == '"a-b_c.d/e"'
    for bad in (
        'x',  # unquoted
        '"x',
        'x"',
        'W/x',
        'W/"x',
        '"x"\n',  # $ would have let this through; fullmatch does not
        '"café"',
        'W/"café"',
        '"q"uote"',
    ):
        assert sync._sane_etag(bad) is None, bad


async def test_non_ascii_etag_is_neither_stored_nor_sent(book):
    """The wedge this pins: httpx decodes a non-ASCII ETag off the
    wire fine, but ASCII-ENCODING it into the next If-None-Match
    raises — so storing one fails every later fetch forever."""
    seen = []
    result = await fetch_with(etag_handler(acme_source(), '"café"', seen))
    assert result['status'] == 'updated'
    assert 'etag' not in book

    result = await fetch_with(etag_handler(acme_source(), '"café"', seen))
    assert result['status'] == 'unchanged'
    assert seen == [None, None]


async def test_unquoted_etag_is_neither_stored_nor_sent(book):
    """Not an RFC 7232 entity-tag ⇒ no validator at all."""
    seen = []
    await fetch_with(etag_handler(acme_source(), 'abc123', seen))
    await fetch_with(etag_handler(acme_source(), 'abc123', seen))

    assert 'etag' not in book
    assert seen == [None, None]


async def test_bad_cached_etag_recovers_unconditionally(book):
    """A cache already holding a bad validator must not wedge.

    The cache is valid AND served (so the conditional path would
    apply), but its validator is not even well-formed: no conditional
    header may go out — sending the stored non-ASCII etag is exactly
    what used to raise and fail every later fetch. The full body then
    repairs the cache, and the cheap 304 path resumes with the fresh
    ETag.
    """
    body = acme_source()
    book.update({
        'sha256': '0' * 64,
        'etag': '"café"',
        'source_url': sync._source_url(),
    })
    write_cache(
        json.dumps({
            'presets': {'acme_test': make_preset()},
            'models': {'acme_test': make_models()},
        })
    )
    sync.reset()
    # Precondition: the cache is what the accessors serve.
    assert 'acme_test' in sync.current_presets()

    seen = []
    result = await fetch_with(etag_handler(body, 'W/"good"', seen))
    assert seen == [None]
    assert result['status'] == 'updated'
    assert book['etag'] == 'W/"good"'

    result = await fetch_with(etag_handler(body, 'W/"good"', seen))
    assert seen == [None, 'W/"good"']
    assert result['status'] == 'unchanged'


# ── Consumers read the current catalog ──────────────────────────


def test_profiles_api_shape_reads_the_synced_catalog():
    remote = dict(PROVIDER_PRESETS)
    remote['acme_test'] = make_preset()
    models = dict(PROVIDER_MODELS)
    models['acme_test'] = make_models()
    sync._apply(*resolve(make_source(remote, models)))

    served = ProfileManager.get_provider_presets()
    assert 'acme_test' in served
    assert served['acme_test']['models'] == make_models()
    # The MiMo group the UI groups by is intact.
    assert served['mimo']['group'] == 'MiMo'
    assert served['mimo_token']['variant'] == 'Token Plan (China cluster)'


def test_profile_kind_and_vision_follow_the_synced_catalog():
    sync._apply(*resolve(acme_source(models=make_models({'vision': True}))))
    profile = {'env': {'ANTHROPIC_BASE_URL': ACME_URL}}
    assert profile_kind(profile) == 'acme_test'
    assert model_sees_images('acme-1') is True
    # A text-only synced entry flips the lookup too.
    sync._apply(*resolve(acme_source(models=make_models({'vision': False}))))
    assert model_sees_images('acme-1') is False
    assert model_sees_images('acme-1[1m]') is False


# ── purchase / guide links ───────────────────────────


def test_links_pass_through_and_unknown_languages_drop():
    preset = make_preset(
        purchase_url='https://console.example.com/buy',
        guide_url={
            'zh': 'https://docs.example.com/keys/#acme',
            'en': 'https://docs.example.com/en/keys/#acme',
            'fr': 'https://docs.example.com/fr/keys/#acme',
        },
    )
    result = sync.validate({'acme_test': preset}, {'acme_test': make_models()})
    served = result[0]['acme_test']
    assert served['purchase_url'] == 'https://console.example.com/buy'
    assert set(served['guide_url']) == {'zh', 'en'}


@pytest.mark.parametrize(
    'links',
    [
        {'purchase_url': 'http://console.example.com/buy'},
        {'purchase_url': 'https://user:pw@console.example.com/'},
        {'purchase_url': 'javascript:alert(1)'},
        {'purchase_url': 'https://{WorkspaceId}.example.com/'},
        {'purchase_url': 123},
        {'guide_url': 'https://docs.example.com/'},
        {'guide_url': {'zh': 'http://docs.example.com/'}},
    ],
)
def test_a_bad_link_drops_the_preset(links):
    preset = make_preset(**links)
    assert sync._validate_preset('acme_test', preset) is None


def test_every_bundled_preset_links_somewhere_valid():
    presets, models = sync._bundled()
    for pid, preset in presets.items():
        assert sync._valid_link(preset.get('purchase_url')), pid
        assert set(preset.get('guide_url', {})) == {'zh', 'en'}, pid
