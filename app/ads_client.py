"""Talking to an external Amazon Ads service.

vibe-seller holds no Amazon credential and speaks no Amazon API. When a
store is bound to an ads service, everything advertising goes through
that service: it owns the OAuth grant, the historical data and the rules.
This module is the whole client side of that relationship.

**Three things live here and nowhere else**, which is what keeps this a
thin, stable integration rather than a second implementation:

1. The installation's key, which is minted by the service the first
   time ads are used (nobody types one in), injected server-side, and
   **never reaches the agent's context.** A ``curl``-based design would
   put it in bash commands, task logs and possibly a task result.
2. The translation from a local store id to the service's ``store_key``.
   The agent names a store the way a person would; it never learns the
   service's identifiers.
3. One generic pass-through. Adding an endpoint on the service must not
   require a vibe-seller release — a released client cannot be upgraded
   on the service's schedule, so the surface it pins has to be the
   narrowest possible one.

A fourth thing happens here on the way: **every answer's
``X-Skill-Version`` is passed to** :func:`app.ads_skill.note_service_version`
(:func:`call` is the one path every request to the service takes, the
agent's tool included, so one read there sees every answer the service
gives — see ``_note_skill_version``).

And one thing is refused here: **a test process never talks to the
production service** (:func:`_refuse_production`). Every harness
protection — the conftest's dead-port pin, demo mode on a spawned test
server — lives at a call site that can be forgotten; this is the floor
under them, in the one module every request leaves through.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import logging
import os
import re
import sys
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app import ads_auth_state, ads_workspace_state, telemetry
from app.ads_envelope import error_code
from app.config import DEMO_MODE
from app.loop_lock import LoopLock
from app.models.app_settings import AppSettings
from app.models.store import Store
from app.update_check import release_client
from app.utils.crypto import decrypt_password, encrypt_password

logger = logging.getLogger(__name__)

#: Production needs no configuration. Demo mode defaults to the established
#: local stand-in and may never register an installation with the live
#: service. The environment can still point either mode at another service;
#: the demo/live combination is the one unsafe exception.
PRODUCTION_SERVICE_URL = 'https://listwizard.cloud/ads-api'
DEMO_SERVICE_URL = 'http://127.0.0.1:7791'


def _is_production_url(url: str) -> bool:
    """Whether *url* points at the production service's host.

    The hostname decides, so a different scheme, port or path on the
    same host is still production, and so is any subdomain of it.
    """
    try:
        hostname = urlsplit(url).hostname
    except ValueError:
        return False
    production_host = urlsplit(PRODUCTION_SERVICE_URL).hostname
    return bool(
        hostname
        and production_host
        and (
            hostname.lower() == production_host
            or hostname.lower().endswith('.' + production_host)
        )
    )


#: Environment markers that say this process belongs to a test run. A
#: server a test spawns inherits its spawner's environment, so the
#: markers ``tests/conftest.py`` sets before anything is spawned (and
#: the CI signals present on every runner) reach every server a test
#: starts — even one whose own environment forgot demo mode. Mirrors
#: ``app/telemetry.py``'s pytest/CI detection rather than importing
#: its private helpers, and adds the suite's own spawn markers.
_TEST_PROCESS_ENV_MARKERS = (
    'PYTEST_CURRENT_TEST',
    'VIBE_TEST_E2E',
    'VIBE_TEST_FORCED_HOME',
    'CI',
    'GITHUB_ACTIONS',
    'BUILDKITE',
    'GITLAB_CI',
    'CIRCLECI',
    'JENKINS_URL',
)


def _test_process_marker(
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Why this process counts as a test, or None for a real install.

    The environment is read before ``sys.modules`` so a caller can pass
    a mapping; in-process under pytest the module is loaded, and a
    spawned test server is recognized by the markers it inherited.
    """
    env = os.environ if environ is None else environ
    for name in _TEST_PROCESS_ENV_MARKERS:
        if env.get(name):
            return name
    if 'pytest' in sys.modules:
        return 'pytest'
    return None


def _refuse_production(host: str) -> None:
    """No test process may reach the production ads service.

    Registering one installation there creates a tenant and uploads
    the deployment's store names, so a CI run or a local test server
    that forgot its stand-in must fail loudly here instead — the one
    place every request and registration leaves through. A real user
    install (no pytest, no CI, no test markers) is unaffected.
    """
    if not _is_production_url(host):
        return
    marker = _test_process_marker()
    if not marker:
        return
    raise AdsServiceError(
        'This test process refuses to use the production ads service '
        f'at {PRODUCTION_SERVICE_URL} (running under {marker}). Set '
        'VIBE_DEMO_MODE=1 for the local stand-in, or '
        'VIBE_ADS_SERVICE_URL to a test service, and start the server '
        'with one of them.'
    )


def resolve_service_url(environ: Mapping[str, str] | None = None) -> str:
    """Resolve the ads service without relying on module import state.

    Tests pass an environment mapping directly, so covering a combination
    never reloads this module (and its process-wide registration lock).
    """
    env = os.environ if environ is None else environ
    demo = env.get('VIBE_DEMO_MODE', '').lower() in ('1', 'true', 'yes')
    configured = env.get('VIBE_ADS_SERVICE_URL') or ''
    if demo and configured and _is_production_url(configured):
        raise ValueError(
            'VIBE_DEMO_MODE cannot use the production ads service. '
            'Leave VIBE_ADS_SERVICE_URL unset for the local '
            f'stand-in at {DEMO_SERVICE_URL}, or point it at another '
            'test service.'
        )
    return configured or (DEMO_SERVICE_URL if demo else PRODUCTION_SERVICE_URL)


SERVICE_URL = resolve_service_url()

KEY_KEY = 'ads_service_api_key_enc'

DEFAULT_TIMEOUT = 60.0

#: Paths the client itself owns. The agent's pass-through refuses them:
#: binding is a person's decision made in the UI, not something an agent
#: talks itself into.
RESERVED_PREFIXES = (
    '/me',
    '/auth-url',
    '/assignments',
    '/ads-binding',
    '/installations',
    '/console',
)

#: Serialises every registration — the first one, and the one that
#: replaces a key the service stopped recognising — so two requests
#: racing do not each mint a key and keep the second.
_REGISTERING = LoopLock()

#: The service's answer for a key it does not know or no longer honours
#: (one answer for both, on purpose: a revoked key must not confirm it
#: was ever real). Distinct from its ``Missing X-Api-Key.``, which means
#: we sent no key at all and says nothing about the stored one.
_DEAD_KEY_DETAIL = 'Unknown or revoked API key.'

#: Appended to an error raised after the key was replaced: the stores'
#: authorizations belonged to the old key and did not come along.
_REREGISTERED_NOTE = (
    'The ads service no longer recognized this installation, so it '
    'registered again. Authorize the stores again in Settings → '
    'Integrations.'
)

#: How the service says it has no such path. Two spellings: FastAPI's
#: own ``{"detail": "Not Found"}``, and the newer one that names the
#: missing route and points at the service's own list of them. A route
#: that 404s on purpose carries its own words instead — nothing else
#: the service writes starts this way.
_ROUTE_ABSENT = {'detail': 'Not Found'}
#: The newer spelling's opening words.
_NO_ROUTE = 'No route '

#: The version of the skill the service is serving, on **every** answer
#: it gives (documented with the service's API). Reading it here is
#: what lets a machine notice a skill change on the call it was already
#: making, instead of at tomorrow's scheduled check.
SKILL_VERSION_HEADER = 'X-Skill-Version'

#: The two calls the refresh makes about itself. Their answer carries
#: the very version we are moving to, so treating their header as a
#: mismatch would have every refresh notice itself and schedule the
#: next one — a download that starts a download. Skipped by name, and
#: only for these two paths: every other answer is news.
_OWN_SKILL_PATHS = frozenset({'/skill/version', '/skill/bundle'})


@dataclass(frozen=True)
class AdsFile:
    """An answer the service sent as a file because it was too large.

    The service answers a list whole and switches to a file above a size
    an agent can read in its context. ``meta`` is the framing the JSON
    would have carried — ``as_of``, ``window``, the row count.
    """

    filename: str
    content: bytes
    meta: dict


class AdsServiceError(RuntimeError):
    """The ads service is unreachable, unconfigured, or said no.

    ``status`` is the service's HTTP status when it answered, else None.

    ``unknown_route`` says the service has no such path — as opposed to
    answering 404 about something the path points at. The body decides,
    never the status: the same 404 is how the service says "no such
    store" and how FastAPI says "no such route", and only the second
    one means the caller invented a path. Default False, so every other
    raiser of this error (the registration below, ``resolve_store_key``)
    keeps its meaning unchanged.
    """

    def __init__(
        self,
        message: str,
        status: int | None = None,
        unknown_route: bool = False,
        code: str | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.unknown_route = unknown_route
        #: The service's error-envelope code (``app/ads_envelope.py``).
        self.code = code


async def get_config(session) -> dict[str, Any]:
    """Whether this installation has registered. The key is never returned."""
    key = await session.get(AppSettings, KEY_KEY)
    return {'configured': bool(key and key.value)}


async def _put(session, key: str, value: str) -> None:
    row = await session.get(AppSettings, key)
    if row is None:
        session.add(AppSettings(key=key, value=value))
    else:
        row.value = value


async def _credentials(session) -> tuple[str, str]:
    key = await session.get(AppSettings, KEY_KEY)
    if key and key.value:
        return SERVICE_URL, decrypt_password(key.value)
    return SERVICE_URL, await _register(session)


# An opaque CI/test-run label, never a hostname, account name, or free-form
# description. Keeping it short and character-bounded also makes it safe to
# use in service-side logs and database indexes.
_TEST_RUN_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')


def _registration_details(test_run_id: str | None) -> dict[str, str]:
    details = {'environment': 'test' if DEMO_MODE else 'production'}
    if DEMO_MODE and test_run_id:
        if not _TEST_RUN_ID_RE.fullmatch(test_run_id):
            raise AdsServiceError(
                'Invalid VIBE_TEST_RUN_ID: use 1-64 ASCII letters, digits, '
                'dots, underscores, or hyphens, starting with a letter or '
                'digit. Use an opaque test-run id, not a machine or user name.'
            )
        details['test_run_id'] = test_run_id
    return details


async def _register(session) -> str:
    """Mint this installation's key with the service, once, and keep it.

    The key only says which installation is calling. What lets the
    service act on a store is the store owner's Amazon consent, so there
    is nothing for a person to hand out or type in — and nothing is sent
    until somebody actually opens the ads settings.
    """
    async with _REGISTERING:
        current = await _stored_key(session)
        if current:
            return current
        return await _mint(session)


async def _stored_key(session) -> str | None:
    """The key as the database holds it now, not as this session last
    saw it: another request may have replaced it since."""
    row = await session.get(AppSettings, KEY_KEY, populate_existing=True)
    return decrypt_password(row.value) if row and row.value else None


async def _mint(session) -> str:
    """Register with the service and store the key. Hold _REGISTERING."""
    _refuse_production(SERVICE_URL)
    details = _registration_details(os.environ.get('VIBE_TEST_RUN_ID'))
    # The decided network path for the service host (release_client,
    # like every other outbound request): the production service rides
    # the user's working proxy, the local stand-in's loopback drops
    # every proxy candidate and goes direct.
    async with await release_client(SERVICE_URL) as client:
        try:
            response = await client.post(
                f'{SERVICE_URL}/installations',
                # The id shown under the version: what a person quotes
                # to support, and what the service files us under.
                json={
                    'installation_id': telemetry.stable_install_id(),
                    **details,
                },
                timeout=DEFAULT_TIMEOUT,
            )
        except httpx.RequestError as exc:
            raise AdsServiceError(
                f'Could not reach the ads service at {SERVICE_URL}: {exc}'
            )
    if response.status_code >= 400:
        raise AdsServiceError(
            f'Registering with the ads service failed '
            f'({response.status_code}): {response.text[:400]}'
        )
    api_key = response.json()['api_key']
    await _put(session, KEY_KEY, encrypt_password(api_key))
    await session.commit()
    return api_key


async def _replace_dead_key(session, dead_key: str) -> str:
    """Drop a key the service no longer recognises and register again.

    Only the key that actually failed is dropped: when several requests
    fail on it at once, the first one through the lock registers and the
    rest find the new key already stored and use it.

    The stores' authorizations were the old key's (the service binds a
    consent to the installation that obtained it), so they are cleared
    with it, in the same commit — the new registration holds none, and a
    store left marked authorized would only fail later in a task. The
    next store sync uploads the stores to the new registration.
    """
    async with _REGISTERING:
        current = await _stored_key(session)
        if current and current != dead_key:
            return current
        logger.warning(
            'ads service no longer recognizes the stored key; registering '
            'this installation again'
        )
        row = await session.get(AppSettings, KEY_KEY)
        if row is not None:
            await session.delete(row)
        for store in (await session.execute(select(Store))).scalars():
            store.ads_store_keys = '{}'
            store.ads_authorized = False
        await session.commit()
        return await _mint(session)


def _is_dead_key(response: httpx.Response) -> bool:
    """Whether the service refused the key we sent as unknown/revoked."""
    if response.status_code != 401:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get('detail') == _DEAD_KEY_DETAIL


def _is_unknown_route(response: httpx.Response) -> bool:
    """Whether the service answered that it has no such path.

    A 404 status alone cannot say: the same status is how the service
    answers for a store, a campaign or a search term it does not have,
    and reading those as missing paths pushes the agent off a route
    that works. The body decides: FastAPI's own answer for an unrouted
    path is exactly ``{"detail": "Not Found"}``, and the service's
    newer one opens by naming the missing route — any other body,
    including one that is not JSON at all, is the route talking.
    """
    if response.status_code != 404:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    if body == _ROUTE_ABSENT:
        return True
    return (
        isinstance(body, dict)
        and isinstance(body.get('detail'), str)
        and body['detail'].startswith(_NO_ROUTE)
    )


def _note_skill_version(path: str, headers: Any) -> None:
    """Hand the service's skill version to the module that owns it.

    Read from **every** answer that came back from the service, 2xx and
    4xx/5xx alike: the refusal is often the news. An agent holding a
    skill that documents paths the service no longer has is exactly the
    agent that gets a 404 or a 405, and without the header it would go
    on working from that skill until the next scheduled check.

    A request that never reached the service is not one of those
    answers and is not read — the caller has already raised.

    Nothing here may break the call the agent is waiting on. The
    refresh this starts runs in a background task of
    :mod:`app.ads_skill`'s own and never inside the request, and an
    error in noticing is logged rather than allowed to replace the
    answer.
    """
    if path in _OWN_SKILL_PATHS:
        return
    version = headers.get(SKILL_VERSION_HEADER, '')
    if not version:
        # An older service, or a proxy that ate the header: no
        # information, which is not the same as "up to date".
        return
    try:
        # Imported here, not at the top: ads_skill imports this module
        # for its own transport, so a module-level import would close
        # the loop between them.
        from app import ads_skill  # noqa: PLC0415

        ads_skill.note_service_version(str(version))
    except Exception:  # noqa: BLE001 — noticing is not the call's owner
        logger.warning('ads skill version note failed', exc_info=True)


async def call(
    session,
    path: str,
    *,
    method: str = 'GET',
    params: dict | None = None,
    json_body: dict | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    """One request to the bound service, authenticated server-side.

    If the service says the stored key is unknown or revoked, the key is
    replaced (:func:`_replace_dead_key`) and the request is sent once
    more with the new one. Once: a second refusal is raised like any
    other, so a service that refuses every key is not asked forever.
    """
    host, api_key = await _credentials(session)
    _refuse_production(host)
    if not path.startswith('/'):
        path = '/' + path

    # One client on the decided path for this host, shared by the
    # send and the one reregistered retry below (see _mint for the
    # loopback/proxy reasoning).
    async with await release_client(host) as client:

        async def send(key: str) -> httpx.Response:
            try:
                response = await client.request(
                    method.upper(),
                    f'{host}{path}',
                    params=params,
                    json=json_body,
                    headers={'X-Api-Key': key},
                    timeout=timeout,
                )
            except httpx.RequestError as exc:
                raise AdsServiceError(
                    f'Could not reach the ads service at {host}: {exc}'
                )
            # Before the status is acted on: an answer this module is
            # about to turn into an exception is still an answer from
            # the service.
            _note_skill_version(path, response.headers)
            return response

        response = await send(api_key)
        reregistered = _is_dead_key(response)
        if reregistered:
            response = await send(await _replace_dead_key(session, api_key))

    if response.status_code >= 400:
        note = f' {_REREGISTERED_NOTE}' if reregistered else ''
        raise AdsServiceError(
            f'{method.upper()} {path} failed ({response.status_code}): '
            f'{response.text[:400]}{note}',
            status=response.status_code,
            unknown_route=_is_unknown_route(response),
            code=error_code(response),
        )
    if not response.content:
        return None
    disposition = response.headers.get('content-disposition', '')
    if 'attachment' in disposition:
        match = re.search(r'filename="?([^";]+)"?', disposition)
        try:
            meta = json.loads(response.headers.get('x-meta') or '{}')
        except ValueError:
            meta = {}
        return AdsFile(
            filename=(match.group(1) if match else 'ads-data.csv'),
            content=response.content,
            meta=meta,
        )
    try:
        return response.json()
    except ValueError:
        return response.text


async def sync_stores(session) -> list[dict]:
    """Upload this deployment's stores and record what came back.

    The upload carries an id and a name per store and **nothing about
    marketplaces**: where a store sells is not where it holds an
    advertising account, and only the service can establish the latter —
    it reads them off the profiles the advertiser actually granted.
    """
    stores = (await session.execute(select(Store))).scalars().all()
    payload = {'stores': [{'local_id': s.id, 'name': s.name} for s in stores]}
    body = await _read_stores(session, payload)
    if body is None:
        body = await call(
            session, '/me/stores', method='POST', json_body=payload
        )
        await _put(
            session, UPLOADED_KEY, await _stores_fingerprint(session, payload)
        )
        await session.commit()
    rows = _ours(stores, (body or {}).get('stores', []))
    await _apply(session, stores, rows, (body or {}).get('workspace'))
    return rows


#: The fingerprint of the store list last uploaded, under the key that
#: uploaded it. Opening the ads settings used to upload the whole list
#: every time — the only way it had to ask which stores were authorized
#: — so reading a status wrote to the service on every visit and every
#: "I've authorized it" click. Now the list is uploaded only when it
#: changed, and otherwise read.
UPLOADED_KEY = 'ads_stores_uploaded'


async def _stores_fingerprint(session, payload: dict) -> str:
    """The list and the key it belongs to: a new key is a new upload."""
    _, api_key = await _credentials(session)
    stores = sorted(
        (s['local_id'], s['name']) for s in payload.get('stores', [])
    )
    raw = json.dumps({
        'key': hashlib.sha256(api_key.encode()).hexdigest(),
        'stores': stores,
    })
    return hashlib.sha256(raw.encode()).hexdigest()


async def _read_stores(session, payload: dict) -> dict | None:
    """What the service has for our stores, when uploading is not needed.

    None means upload: the list changed since the last upload, the key
    was replaced while reading (a new registration holds no stores yet),
    or the read itself failed. The read only saves an upload, so it may
    never make the panel worse than uploading would: a service that
    predates it (404 or 405, in whatever words), or one failing just now,
    gets the upload — and if the service is down, the upload says so.
    """
    wanted = await _stores_fingerprint(session, payload)
    row = await session.get(AppSettings, UPLOADED_KEY)
    if row is None or row.value != wanted:
        return None
    try:
        body = await call(session, '/me/stores')
    except AdsServiceError:
        return None
    if await _stores_fingerprint(session, payload) != wanted:
        return None
    return body


async def unbind(session, store_id: str, *, purge: bool = False) -> dict:
    """Drop one store's Amazon authorization with the service.

    ``purge`` also deletes its history — unless another installation still
    manages the same advertiser, whose history it also is; the service
    keeps those and says so in ``kept_shared``.
    """
    body = await call(
        session,
        f'/me/stores/{store_id}/unbind',
        method='POST',
        json_body={'purge': purge},
    )
    stores = (await session.execute(select(Store))).scalars().all()
    body = dict(body or {})
    body['stores'] = _ours(stores, body.get('stores', []))
    await _apply(session, stores, body['stores'], body.get('workspace'))
    return body


def _ours(stores, rows: list[dict]) -> list[dict]:
    """The service's rows for stores this deployment still has, by their
    local names.

    The service keeps a row for every store id it was ever sent and never
    learns that a store was deleted here, or that the database it came
    from was replaced — so its list can name stores that no longer exist,
    and the same store twice under an old id and a new one. Only the
    local store list says what exists.
    """
    names = {s.id: s.name for s in stores}
    return [
        {**row, 'name': names[row['local_id']]}
        for row in rows
        if row.get('local_id') in names
    ]


async def _apply(session, stores, rows: list[dict], workspace=None) -> None:
    """Record the service's view of the stores and the workspace."""
    by_local: dict[str, dict[str, str]] = {}
    for row in rows:
        if row.get('authorized') and row.get('store_key'):
            by_local.setdefault(row['local_id'], {})[
                row.get('marketplace') or ''
            ] = row['store_key']

    for store in stores:
        keys = by_local.get(store.id, {})
        store.ads_store_keys = json.dumps(keys, sort_keys=True)
        store.ads_authorized = bool(keys)
        ads_auth_state.record(
            store, [r for r in rows if r.get('local_id') == store.id]
        )
        record_marketplaces(store, [m for m in keys if m])
    await ads_workspace_state.record(session, workspace)
    await session.commit()


def record_marketplaces(store: Store, marketplaces: list[str]) -> bool:
    """Add Amazon and the marketplaces the store advertises on to its
    platform and country lists. Returns whether anything changed.

    An authorized Ads profile is Amazon's own word that the store is on
    Amazon in that marketplace — firmer than the lists, which a person or
    an AI guessed. So they are added. Nothing is ever removed: advertising
    nowhere is not the same as selling nowhere, and an unbound or expired
    authorization says nothing about where the store sells.
    """
    if not marketplaces:
        return False
    platforms = _json_list(store.platforms)
    countries = _json_list(store.countries)
    try:
        by_platform = json.loads(store.platform_countries or '{}')
    except (ValueError, TypeError):
        by_platform = {}
    if not isinstance(by_platform, dict):
        by_platform = {}
    amazon = list(by_platform.get('amazon') or [])

    before = (list(platforms), list(countries), list(amazon))
    if 'amazon' not in platforms:
        platforms.append('amazon')
    for code in sorted({m.upper() for m in marketplaces}):
        if code not in countries:
            countries.append(code)
        if code not in amazon:
            amazon.append(code)
    if (platforms, countries, amazon) == before:
        return False

    by_platform['amazon'] = amazon
    store.platforms = json.dumps(platforms)
    store.countries = json.dumps(countries)
    store.platform_countries = json.dumps(by_platform)
    return True


def _json_list(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or '[]')
    except (ValueError, TypeError):
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


async def auth_url(
    session, store_id: str, region: str = 'EU', *, browser_backend: str
) -> dict:
    return await call(
        session,
        '/auth-url',
        params={
            'local_id': store_id,
            'region': region,
            'browser_backend': browser_backend,
            'client_version': telemetry.APP_VERSION,
        },
    )


def store_keys(store: Store) -> dict[str, str]:
    """``{marketplace: store_key}`` for a store, or empty if unbound."""
    try:
        return json.loads(store.ads_store_keys or '{}')
    except (ValueError, TypeError):
        return {}


def resolve_store_key(store: Store, marketplace: str | None) -> str:
    """The key for one marketplace of *store*.

    Raises:
        AdsServiceError: when the store is unbound, or when it has
            several marketplaces and the caller named none. Picking one
            silently is how a report about one marketplace ends up
            labelled as another.
    """
    keys = store_keys(store)
    if not keys:
        raise AdsServiceError(
            f'Store {store.name!r} is not authorized with the ads '
            f'service. Authorize it in Settings → Integrations.'
        )
    if marketplace:
        code = marketplace.strip().upper()
        if code not in keys:
            raise AdsServiceError(
                f'Store {store.name!r} has no authorized marketplace '
                f'{code!r}. Authorized: {", ".join(sorted(keys))}.'
            )
        return keys[code]
    if len(keys) == 1:
        return next(iter(keys.values()))
    raise AdsServiceError(
        f'Store {store.name!r} is authorized on '
        f'{", ".join(sorted(keys))} — name the marketplace.'
    )


_CALL_TIMES: list = []


def note_api_call() -> None:
    """Record one /call invocation (24h sliding window, in-memory)."""
    now = time.time()
    _CALL_TIMES.append(now)
    cutoff = now - 86400
    _CALL_TIMES[:] = [t for t in _CALL_TIMES if t >= cutoff]


def api_calls_last_24h() -> int:
    cutoff = time.time() - 86400
    _CALL_TIMES[:] = [t for t in _CALL_TIMES if t >= cutoff]
    return len(_CALL_TIMES)
