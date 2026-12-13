"""Live tests for the profile save-time validation probe.

Marked ``ai`` so they run only in the AI-integration workflow, never
on the per-PR fast lane. Which providers this file probes comes ONLY
from the ``AI_TEST_PROVIDERS`` env var (the workflow feeds it from the
same-named repo variable) — never from a list chosen in code. An
unset or invalid variable is one loud failing case, not a hidden
default matrix or a silent no-op. A named provider whose key is absent
still self-skips, so a partial local run works.

Proves ``validate_profile_env`` against the actual vendor endpoints —
the matrix the config UI relies on:

    good key + good model  -> ok
    good key + bad  model  -> rejected (stale/typo'd model id)
    bad  key + good model  -> rejected (auth)

Env-secret overrides (``{PROVIDER}_BASE_URL`` / ``_MODEL``) win over the
shipped preset, mirroring how the E2E harness builds a profile.
"""

import os

import pytest

from app.ai.profile_validation import validate_profile_env

# The BUNDLED catalog, not the auto-synced one: this probes the
# presets this release ships against live endpoints.
from app.ai.provider_presets import PROVIDER_PRESETS

pytestmark = pytest.mark.ai


@pytest.fixture(autouse=True)
def _no_model_path_probes():
    """Override (tests/conftest.py): the LIVE suite probes for real.

    The autouse stub keeps ordinary tests offline by neutering the
    model-path decision, which pins every live probe to a DIRECT
    connection. That changes the verdict itself for providers whose
    models are region-blocked by the caller's IP (OpenRouter serves
    Anthropic/OpenAI ids 403 to mainland-China addresses — measured
    2026-12-13: same key+model 200 through a proxy, 403 direct, while
    Chinese-vendor ids answer either way). The UI saves through the
    DECIDED path, so the live matrix must too.
    """
    yield


def _load_matrix() -> tuple[list[str], str | None]:
    """The provider matrix, only from ``AI_TEST_PROVIDERS``.

    Returns ``(names, error)``: exactly one of them is set. The error
    becomes a single failing parametrized case that names the problem.
    """
    raw = (os.environ.get('AI_TEST_PROVIDERS') or '').strip()
    if not raw:
        return [], (
            'AI_TEST_PROVIDERS is not set — name the providers to '
            'probe as comma-separated preset ids. In CI it comes from '
            'the same-named repo variable (ai-integration.yml).'
        )
    names: list[str] = []
    for part in raw.split(','):
        part = part.strip()
        if part and part not in names:
            names.append(part)
    unknown = sorted(set(names) - set(PROVIDER_PRESETS))
    if unknown:
        return [], (
            f'AI_TEST_PROVIDERS names presets that do not exist: '
            f'{unknown}. Known presets: {sorted(PROVIDER_PRESETS)}.'
        )
    return names, None


_MATRIX, _MATRIX_ERROR = _load_matrix()


def _require_matrix(provider) -> None:
    """Fail loudly on an unset/invalid variable (never a default)."""
    if _MATRIX_ERROR:
        pytest.fail(_MATRIX_ERROR, pytrace=False)


def _secret(provider: str, suffix: str) -> str:
    return (os.environ.get(f'{provider.upper()}_{suffix}') or '').strip()


def _good_env(provider: str) -> dict:
    """Preset env + real key, with secret base-url/model overrides."""
    env = dict(PROVIDER_PRESETS[provider]['env'])
    env['ANTHROPIC_AUTH_TOKEN'] = _secret(provider, 'API_KEY')
    if base := _secret(provider, 'BASE_URL'):
        env['ANTHROPIC_BASE_URL'] = base
    if model := _secret(provider, 'MODEL'):
        env['ANTHROPIC_MODEL'] = model
    return env


def _require_key(provider: str) -> None:
    if not _secret(provider, 'API_KEY'):
        pytest.skip(f'{provider.upper()}_API_KEY not set')


@pytest.mark.parametrize('provider', _MATRIX or [None])
class TestLiveProfileValidation:
    async def test_good_key_good_model_passes(self, provider):
        _require_matrix(provider)
        _require_key(provider)
        result = await validate_profile_env(_good_env(provider))
        assert result.ok, (
            f'{provider}: expected ok, got {result.code}: {result.error}'
        )

    async def test_bad_model_handled(self, provider):
        """A bogus model id is either rejected (providers that validate
        ids server-side, e.g. DeepSeek) OR silently accepted with the
        endpoint reporting a *different*, real served model (providers
        that fall back, e.g. MiniMax → ``MiniMax-M3.1-Flash``). Either
        way the probe surfaces a signal the caller can act on; what it
        must never do is pass the bogus id back as if it were honored."""
        _require_matrix(provider)
        _require_key(provider)
        bogus = 'no-such-model-vibe-seller-xyz'
        env = _good_env(provider)
        env['ANTHROPIC_MODEL'] = bogus
        result = await validate_profile_env(env)
        if result.ok:
            assert result.reported_model and result.reported_model != bogus, (
                f'{provider}: accepted a bogus model without reporting the '
                f'real one (reported={result.reported_model!r})'
            )
        else:
            assert result.code in {'http_error', 'not_found', 'protocol'}

    async def test_bad_key_rejected(self, provider):
        _require_matrix(provider)
        _require_key(provider)
        env = _good_env(provider)
        env['ANTHROPIC_AUTH_TOKEN'] = 'sk-invalid-vibe-seller-000'
        result = await validate_profile_env(env)
        assert not result.ok, f'{provider}: a bogus key must be rejected'
