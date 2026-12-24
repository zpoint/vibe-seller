"""Probe an AI profile's endpoint before we let the user save it.

Every non-``default`` profile routes the agent through an
Anthropic-compatible endpoint declared entirely in the profile's
``env`` (``ANTHROPIC_BASE_URL`` + a token + ``ANTHROPIC_MODEL``). Nothing
today checks that those three actually work together: a typo'd base
URL, a wrong/expired key, or a model name that a provider has since
retired (these vendors rev model ids often) all save cleanly and only
blow up later on a real task run, with an opaque agent error.

This module gives the profile router a single async predicate that
makes one minimal Anthropic ``/v1/messages`` request against the
profile's own config and reports whether it round-trips. The router
calls it from a dedicated ``/validate`` endpoint that the Settings UI
hits on save, so the failure surfaces on the config page — in the
user's words, "ask the endpoint what model it is" before trusting it.

Design notes:

- We mirror how Claude Code authenticates so a pass here means a pass
  at runtime: ``ANTHROPIC_AUTH_TOKEN`` becomes ``Authorization: Bearer``
  and ``ANTHROPIC_API_KEY`` becomes ``x-api-key`` (both if both are set).
- A profile with no ``ANTHROPIC_BASE_URL`` is the native-Claude case
  (the ``default`` profile shape). With no key there is no third-party
  endpoint to probe, so validation is a no-op pass (readiness governs
  that case). With a key, the credential is what a run would send to
  plain Claude: a non-Claude key shape is refused without a network
  call, and an Anthropic-shaped one is verified via a model-free
  ``GET /v1/models`` round-trip.
- The token is never logged. Results carry a machine-readable ``code``
  plus a human ``error`` string (often the provider's own message,
  e.g. "model not found" — which is exactly the stale-model signal).
"""

import json
import logging
import os
import re

import httpx

from app.ai.model_path import auth_headers, decide_model_path_async

logger = logging.getLogger(__name__)

# Matches an unfilled ``{Placeholder}`` left in a preset base URL (e.g.
# the Alibaba International ``{WorkspaceId}`` template). Saving one is a
# guaranteed runtime failure, so the probe rejects it before any call.
_PLACEHOLDER_RE = re.compile(r'\{[^}]+\}')

# Trailing ``[1m]`` 1M-context tag on a model id (e.g. ``glm-5.2[1m]``).
# This is a Claude Code CLIENT convention, confirmed in the CLI source
# (``parseUserSpecifiedModel`` in src/utils/model/model.ts does
# ``normalizedModel.replace(/\[1m]$/i, '')`` and requests the
# ``context-1m-2025-08-07`` beta). Some endpoints (DeepSeek, MiniMax)
# also accept the literal suffix server-side; others (Z.AI/GLM,
# DashScope/Qwen) 400 on it. We strip it exactly as the client does so
# the probe reflects real runtime behavior for every provider.
_CONTEXT_TAG_RE = re.compile(r'\[1m\]$', re.IGNORECASE)

BASE_URL_KEY = 'ANTHROPIC_BASE_URL'
MODEL_KEY = 'ANTHROPIC_MODEL'
AUTH_TOKEN_KEY = 'ANTHROPIC_AUTH_TOKEN'
API_KEY_KEY = 'ANTHROPIC_API_KEY'

# Where a profile with no base URL of its own ends up: plain Claude.
# Shared with the readiness rule (``app.ai.ai_readiness``) so the two
# never disagree about what "native Claude" means.
NATIVE_CLAUDE_BASE_URL = 'https://api.anthropic.com'

# Every credential Anthropic issues starts with this prefix — API keys
# (``sk-ant-api03-…``) and OAuth access tokens (``sk-ant-oat01-…`)
# alike. A key pasted into a profile with no base URL is used against
# ``api.anthropic.com``; one without this shape cannot work there, so
# it is refused (save-time) / does not count (readiness) without any
# network call. ONE constant, shared by both rules.
ANTHROPIC_KEY_PREFIX = 'sk-ant-'

_ANTHROPIC_VERSION = '2023-06-01'
# Long enough that a provider defaulting to a thinking model does not
# 400 on too-small a budget, small enough to stay a trivial probe.
_PROBE_MAX_TOKENS = 64
_TIMEOUT_SECONDS = 20.0


# A key with no base URL checked against plain Claude: its rejection
# and its unreachability are reported under their own codes (the
# add-model dialog's plain "your Claude key …" sentences), distinct
# from the same outcomes on a relay or a provider endpoint.
_NATIVE_CODES = {
    'auth': 'claude_key_rejected',
    'unreachable': 'claude_unreachable',
}


def has_anthropic_key_shape(env: dict) -> bool:
    """True when one of ``env``'s credentials looks like Claude's own.

    Deterministic and network-free: any ``sk-ant-`` prefixed
    ``ANTHROPIC_AUTH_TOKEN`` / ``ANTHROPIC_API_KEY`` counts. Provider
    keys (DeepSeek ``sk-…``, Kimi, GLM…) and relay tokens do not.
    """
    for key in (AUTH_TOKEN_KEY, API_KEY_KEY):
        if (env.get(key) or '').strip().startswith(ANTHROPIC_KEY_PREFIX):
            return True
    return False


def effective_base_url(env: dict) -> str:
    """The endpoint a task spawned with ``env`` actually talks to.

    The profile's own ``ANTHROPIC_BASE_URL``, else the server process
    env's (the runtime merge ``ProfileManager.get_env_for_profile``
    applies), else plain Claude. Mirrors the agent's view so a probe
    and a real run can never disagree about where a key is sent.
    """
    return (
        (env.get(BASE_URL_KEY) or '').strip()
        or (os.environ.get(BASE_URL_KEY) or '').strip()
        or NATIVE_CLAUDE_BASE_URL
    )


class ProfileValidationResult:
    """Outcome of probing a profile's endpoint.

    ``ok`` is the gate the router enforces. ``reported_model`` is the
    ``model`` string the endpoint echoed back on success (handy for the
    UI to confirm which model actually answered). ``code``/``error``
    describe the failure for display; ``code`` is stable for i18n/tests,
    ``error`` is human-facing and may embed the provider's own text.
    """

    def __init__(
        self,
        ok: bool,
        *,
        code: str = 'ok',
        error: str = '',
        reported_model: str | None = None,
    ):
        self.ok = ok
        self.code = code
        self.error = error
        self.reported_model = reported_model

    def to_dict(self) -> dict:
        return {
            'ok': self.ok,
            'code': self.code,
            'error': self.error,
            'reported_model': self.reported_model,
        }


def _probe_url(base_url: str) -> str:
    """Join a profile base URL to the messages endpoint the way the
    Anthropic SDK does — a single ``/v1/messages`` suffix, tolerant of a
    trailing slash on the base (e.g. Kimi's ``.../coding/``)."""
    return base_url.rstrip('/') + '/v1/messages'


def _auth_headers(env: dict) -> dict:
    """Claude Code's env → header mapping (``app.ai.model_path``)."""
    return auth_headers(env)


def _message_from_json_text(text: str) -> str:
    """The most useful human string in an error body: Anthropic nests
    it at ``error.message``; fall back to ``message``, then the
    (truncated) raw text."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return (text or '').strip()[:300]
    if isinstance(data, dict):
        err = data.get('error')
        if isinstance(err, dict) and err.get('message'):
            return str(err['message'])
        if isinstance(err, str) and err:
            return err
        if data.get('message'):
            return str(data['message'])
    return json.dumps(data)[:300]


def _extract_error_message(resp: httpx.Response) -> str:
    """Pull the most useful human string out of an error response."""
    return _message_from_json_text(resp.text)


def _extract_error_message(resp: httpx.Response) -> str:
    """Pull the most useful human string out of an error response.

    Anthropic-shaped errors nest it at ``error.message``; fall back to
    ``message``, then the raw (truncated) body."""
    try:
        data = resp.json()
    except (json.JSONDecodeError, ValueError):
        return (resp.text or '').strip()[:300]
    if isinstance(data, dict):
        err = data.get('error')
        if isinstance(err, dict) and err.get('message'):
            return str(err['message'])
        if isinstance(err, str) and err:
            return err
        if data.get('message'):
            return str(data['message'])
    return json.dumps(data)[:300]


def _interpret(
    resp: httpx.Response, requested_model: str
) -> ProfileValidationResult:
    """Turn a probe response into a validation verdict."""
    status = resp.status_code
    if status == 200:
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError):
            return ProfileValidationResult(
                ok=False,
                code='protocol',
                error=(
                    'Endpoint returned 200 but the body was not JSON; it '
                    'does not look like an Anthropic-compatible API.'
                ),
            )
        if isinstance(data, dict) and (
            data.get('type') == 'message'
            or 'content' in data
            or data.get('role') == 'assistant'
        ):
            return ProfileValidationResult(
                ok=True,
                reported_model=(
                    str(data.get('model')) if data.get('model') else None
                ),
            )
        # A 200 that isn't an Anthropic message — most often an
        # OpenAI-style ``choices`` body from a base URL pointed at the
        # wrong (non-Anthropic) endpoint.
        return ProfileValidationResult(
            ok=False,
            code='protocol',
            error=(
                'Endpoint responded but not in Anthropic message format. '
                "Check that the base URL is the provider's "
                'Anthropic-compatible endpoint.'
            ),
        )
    message = _extract_error_message(resp)
    if status in (401, 403):
        return ProfileValidationResult(
            ok=False,
            code='auth',
            error=f'Authentication failed (HTTP {status}). '
            f'Check the API key. {message}'.strip(),
        )
    if status == 404:
        return ProfileValidationResult(
            ok=False,
            code='not_found',
            error=f'Endpoint not found (HTTP 404). Check the base URL. '
            f'{message}'.strip(),
        )
    # 400 most commonly means a stale/invalid model id for these
    # providers — surface the provider's own message verbatim.
    return ProfileValidationResult(
        ok=False,
        code='http_error',
        error=f'HTTP {status}: {message}'.strip(),
    )


async def verify_key_via_models(
    base_url: str,
    env: dict,
    *,
    client: httpx.AsyncClient | None = None,
) -> ProfileValidationResult:
    """Check ``env``'s credential with a model-free ``GET /v1/models``.

    A round-trip that spends no tokens and needs no model id: 200 means
    the endpoint accepted the key, 401/403 means it rejected it, and
    anything else means we could not tell. Used for credentials used
    against plain Claude (a profile with no base URL, and the machine
    env credential the readiness startup check sees).

    With no *client* injected, the request is the model-path decision's
    own probe (``app.ai.model_path``): every candidate path — the
    exported/settings proxy, the OS proxy, direct — is probed with
    THIS request, ranked by answer class, and the verdict is taken
    from the chosen path's answer, so "your key works" means "works
    the way the agent will connect" with no second request. An
    injected *client* (tests) runs today's single direct request.
    """
    headers = _auth_headers(env)
    if not headers:
        return ProfileValidationResult(
            ok=False,
            code='missing_key',
            error='API key is required (set ANTHROPIC_AUTH_TOKEN or '
            'ANTHROPIC_API_KEY).',
        )
    if client is None:
        decision = await decide_model_path_async(
            base_url, env, direct_first=True
        )
        if decision.status is None and decision.forced:
            # No probe was made (VIBE_SELLER_PROXY=off, or a socks
            # proxy trusted unprobed): the key check still needs an
            # answer — make today's single request over the env as it
            # stands, exactly as this function did before the
            # decision existed.
            async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as c:
                return await verify_key_via_models(base_url, env, client=c)
        if decision.status is None:
            logger.debug('Key probe to %s failed: no path answered', base_url)
            return ProfileValidationResult(
                ok=False,
                code='unreachable',
                error=f'Could not reach {base_url}: no network path '
                f'answered ({decision.describe()}).',
            )
        if decision.status in (401, 403):
            message = _message_from_json_text(decision.body)
            return ProfileValidationResult(
                ok=False,
                code='auth',
                error=f'Authentication failed (HTTP {decision.status}). '
                f'Check the API key. {message}'.strip(),
            )
        if decision.status != 200:
            return ProfileValidationResult(
                ok=False,
                code='http_error',
                error=f'HTTP {decision.status} from {base_url}: '
                f'{_message_from_json_text(decision.body)}'.strip(),
            )
        return ProfileValidationResult(ok=True, code='ok')

    headers['anthropic-version'] = _ANTHROPIC_VERSION
    url = base_url.rstrip('/') + '/v1/models'
    try:
        resp = await client.get(url, headers=headers)
    except httpx.HTTPError as e:
        logger.debug('Key probe to %s failed: %s', url, e)
        return ProfileValidationResult(
            ok=False,
            code='unreachable',
            error=f'Could not reach {base_url}: {e}',
        )
    if resp.status_code in (401, 403):
        message = _extract_error_message(resp)
        return ProfileValidationResult(
            ok=False,
            code='auth',
            error=f'Authentication failed (HTTP {resp.status_code}). '
            f'Check the API key. {message}'.strip(),
        )
    if resp.status_code != 200:
        return ProfileValidationResult(
            ok=False,
            code='http_error',
            error=f'HTTP {resp.status_code} from {url}: '
            f'{_extract_error_message(resp)}'.strip(),
        )
    return ProfileValidationResult(ok=True, code='ok')


async def validate_profile_env(
    env: dict | None,
    *,
    client: httpx.AsyncClient | None = None,
) -> ProfileValidationResult:
    """Probe *env*'s Anthropic endpoint and report if it round-trips.

    No ``ANTHROPIC_BASE_URL`` with no key either is the pure OAuth
    native-Claude shape — nothing third-party to probe, a no-op pass
    (readiness governs that case). A KEY with no base URL is used
    against plain Claude (or the machine env's endpoint): on the native
    endpoint a key that does not even look like Claude's is refused
    without a network call (``not_claude_key``), and an Anthropic-shaped
    one is verified against ``/v1/models`` (a rejection, or an endpoint
    that cannot be reached, refuses the save). Against a SERVER-ENV
    endpoint (a relay the runtime merge would use) only an explicit
    rejection (401/403) refuses: relays commonly do not implement
    ``GET /v1/models`` (404) or may be unreachable, and a working setup
    must stay savable — anything unclear is ``unverified``, a pass.
    Otherwise a missing key or model is reported without a network call.
    *client* is injectable so tests can drive it with an
    ``httpx.MockTransport``.
    """
    env = env or {}
    base_url = (env.get(BASE_URL_KEY) or '').strip()
    if not base_url:
        if not _auth_headers(env):
            return ProfileValidationResult(ok=True, code='no_endpoint')
        effective = effective_base_url(env)
        if effective == NATIVE_CLAUDE_BASE_URL:
            if not has_anthropic_key_shape(env):
                return ProfileValidationResult(
                    ok=False,
                    code='not_claude_key',
                    error=(
                        'This key is not a Claude key. A key from another '
                        'provider only works together with the '
                        f'{BASE_URL_KEY} of that provider.'
                    ),
                )
            # Native Claude's own verdicts get their own codes, so the
            # UI can say "your Claude key" only when it really was
            # Claude that answered (a relay's 401 stays ``auth``).
            result = await verify_key_via_models(effective, env, client=client)
            native = _NATIVE_CODES.get(result.code)
            if native:
                result.code = native
            return result
        # The effective endpoint is a server-env relay, so the key
        # belongs to the relay and its shape says nothing. Only the
        # relay's own rejection refuses the save — the same conservative
        # rule the readiness startup check applies to an unclear answer.
        result = await verify_key_via_models(effective, env, client=client)
        if result.code == 'auth':
            return result
        return ProfileValidationResult(ok=True, code='unverified')

    placeholder = _PLACEHOLDER_RE.search(base_url)
    if placeholder:
        return ProfileValidationResult(
            ok=False,
            code='placeholder',
            error=(
                f'Base URL still contains the placeholder '
                f'{placeholder.group(0)} — replace it with your real '
                'value before saving.'
            ),
        )

    headers = _auth_headers(env)
    if not headers:
        return ProfileValidationResult(
            ok=False,
            code='missing_key',
            error='API key is required (set ANTHROPIC_AUTH_TOKEN or '
            'ANTHROPIC_API_KEY).',
        )

    model = (env.get(MODEL_KEY) or '').strip()
    if not model:
        return ProfileValidationResult(
            ok=False,
            code='missing_model',
            error=f'Model is required (set {MODEL_KEY}).',
        )

    # Strip a trailing beta-context tag (e.g. ``glm-5.2[1m]`` ->
    # ``glm-5.2``) before probing. ``[1m]`` is a Claude Code CLIENT
    # convention — the client parses it, requests the 1M-context beta,
    # and sends the BARE model id to the API. Some endpoints reject the
    # literal suffixed string (Z.AI: ``[1211] Unknown Model``; DashScope:
    # 400), so probing the raw string would false-negative a config that
    # works at runtime. We mirror the client and probe the bare id.
    probe_model = _CONTEXT_TAG_RE.sub('', model)

    url = _probe_url(base_url)
    headers.update({
        'anthropic-version': _ANTHROPIC_VERSION,
        'content-type': 'application/json',
    })
    body = {
        'model': probe_model,
        'max_tokens': _PROBE_MAX_TOKENS,
        'messages': [{'role': 'user', 'content': 'ping'}],
    }

    owns_client = client is None
    if owns_client:
        # The model-path decision's probe (the free models GET above)
        # has already ranked the paths for this endpoint+credential;
        # the messages POST runs once, over the chosen one.
        decision = await decide_model_path_async(
            base_url, env, direct_first=True
        )
        client = httpx.AsyncClient(
            proxy=decision.proxy, trust_env=False, timeout=_TIMEOUT_SECONDS
        )
    try:
        try:
            resp = await client.post(url, json=body, headers=headers)
        except httpx.HTTPError as e:
            logger.debug('Profile probe to %s failed: %s', url, e)
            return ProfileValidationResult(
                ok=False,
                code='unreachable',
                error=f'Could not reach {base_url}: {e}',
            )
        return _interpret(resp, requested_model=model)
    finally:
        if owns_client:
            await client.aclose()
