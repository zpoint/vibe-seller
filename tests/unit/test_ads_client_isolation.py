"""Ads-service selection is safe without reloading module state."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import urlsplit

import pytest

from app import ads_client

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('demo', ['1', 'true', 'TRUE', 'yes'])
def test_demo_defaults_to_the_local_service(demo):
    assert ads_client.resolve_service_url({'VIBE_DEMO_MODE': demo}) == (
        ads_client.DEMO_SERVICE_URL
    )


def test_production_needs_no_environment():
    assert ads_client.resolve_service_url({}) == (
        ads_client.PRODUCTION_SERVICE_URL
    )


def test_an_explicit_test_service_still_wins_in_demo_mode():
    override = 'http://127.0.0.1:18081/ads-api'
    assert (
        ads_client.resolve_service_url({
            'VIBE_DEMO_MODE': '1',
            'VIBE_ADS_SERVICE_URL': override,
        })
        == override
    )


def test_production_keeps_the_existing_explicit_override():
    override = 'https://ads.example/ads-api'
    assert (
        ads_client.resolve_service_url({'VIBE_ADS_SERVICE_URL': override})
        == override
    )


@pytest.mark.parametrize(
    'production_url',
    [
        ads_client.PRODUCTION_SERVICE_URL,
        ads_client.PRODUCTION_SERVICE_URL.upper(),
        ads_client.PRODUCTION_SERVICE_URL + '/another-path',
    ],
)
def test_demo_refuses_the_production_service(production_url):
    with pytest.raises(ValueError, match='cannot use the production'):
        ads_client.resolve_service_url({
            'VIBE_DEMO_MODE': '1',
            'VIBE_ADS_SERVICE_URL': production_url,
        })


def test_demo_allows_a_non_production_test_host():
    override = 'https://ads.example/ads-api'
    assert (
        ads_client.resolve_service_url({
            'VIBE_DEMO_MODE': 'true',
            'VIBE_ADS_SERVICE_URL': override,
        })
        == override
    )


def test_the_test_process_never_points_at_the_production_service():
    """The suite-level pin: tests/conftest.py sets VIBE_ADS_SERVICE_URL
    to a dead local address before any app import, so the latched
    ``SERVICE_URL`` can never be the production host — an accidental
    registration fails with a local connection error instead of a live
    HTTP POST. Tests that need the service fake the HTTP client or
    point the variable at their own stand-in; this is the floor under
    everything else."""
    host = (urlsplit(ads_client.SERVICE_URL).hostname or '').lower()
    production = (
        urlsplit(ads_client.PRODUCTION_SERVICE_URL).hostname or ''
    ).lower()
    assert host != production and not host.endswith(f'.{production}'), (
        f'the test process resolves the production ads service '
        f"({ads_client.SERVICE_URL}) — is tests/conftest.py's "
        'VIBE_ADS_SERVICE_URL pin missing?'
    )


# ── A test process refuses the production service outright ──────────
#
# The pins above (conftest's dead port, demo mode on a spawned server)
# all live at a call site that can be forgotten. app/ads_client.py now
# refuses the production URL whenever the process itself is a test —
# in-process under pytest, or a spawned server carrying the markers it
# inherited from the pytest/CI process that started it.


class _FakeResponse:
    """The pieces of an httpx.Response the client reads."""

    status_code = 200
    content = b'{}'
    text = '{}'
    headers: dict[str, str] = {}

    def json(self) -> dict:
        return {'api_key': 'vas_test', 'rows': []}


class _RecordingClient:
    """Stands in for httpx.AsyncClient: records every request, answers
    200, and never opens a socket — so a test that fails on origin/main
    (where the request IS made) still cannot reach the network."""

    requests: list[tuple[str, str]] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> _RecordingClient:
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    async def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.requests.append(('POST', url))
        return _FakeResponse()

    async def request(
        self, method: str, url: str, **kwargs: Any
    ) -> _FakeResponse:
        self.requests.append((method, url))
        return _FakeResponse()


@pytest.fixture
def recording_http(monkeypatch):
    """Every httpx client the ads module builds records into one list."""
    _RecordingClient.requests = []
    monkeypatch.setattr(ads_client.httpx, 'AsyncClient', _RecordingClient)
    monkeypatch.setattr(
        ads_client, 'SERVICE_URL', ads_client.PRODUCTION_SERVICE_URL
    )
    return _RecordingClient.requests


async def test_registration_refuses_the_production_service(recording_http):
    """The first sync of a test process must fail loudly, not register.

    On origin/main this POSTs to ``/installations`` on the production
    host and mints a key; here the refusal raises before any request
    and names the environment variables that fix it."""
    session = MagicMock()
    session.get = AsyncMock(return_value=None)
    session.commit = AsyncMock()
    with pytest.raises(
        ads_client.AdsServiceError, match='production ads service'
    ) as raised:
        await ads_client.call(session, '/facts/rollup')
    assert 'VIBE_DEMO_MODE' in str(raised.value)
    assert 'VIBE_ADS_SERVICE_URL' in str(raised.value)
    assert not recording_http, (
        f'a request left for the production ads service: {recording_http}'
    )


async def test_a_call_with_a_stored_key_refuses_too(
    recording_http, monkeypatch
):
    """A key minted before the process became a test changes nothing:
    every call through the production URL is refused the same way."""

    async def fake_credentials(_session):
        return ads_client.PRODUCTION_SERVICE_URL, 'vas_test'

    monkeypatch.setattr(ads_client, '_credentials', fake_credentials)
    with pytest.raises(
        ads_client.AdsServiceError, match='production ads service'
    ):
        await ads_client.call(MagicMock(), '/facts/rollup')
    assert not recording_http


#: Read defensively so a RENAMED constant fails the explicit test below
#: instead of erroring the whole file at collection — every other test
#: here should still run and fail on its own.
_MARKERS = getattr(ads_client, '_TEST_PROCESS_ENV_MARKERS', ())


def test_the_marker_list_exists():
    """The contract the spawned-server leg stands on: the client names
    the environment markers that make a process count as a test."""
    assert isinstance(ads_client._TEST_PROCESS_ENV_MARKERS, tuple)
    assert 'PYTEST_CURRENT_TEST' in ads_client._TEST_PROCESS_ENV_MARKERS
    assert 'VIBE_TEST_E2E' in ads_client._TEST_PROCESS_ENV_MARKERS
    assert 'VIBE_TEST_FORCED_HOME' in ads_client._TEST_PROCESS_ENV_MARKERS
    assert 'CI' in ads_client._TEST_PROCESS_ENV_MARKERS
    assert 'GITHUB_ACTIONS' in ads_client._TEST_PROCESS_ENV_MARKERS


@pytest.mark.parametrize('marker', _MARKERS)
def test_every_spawned_test_marker_is_recognized(marker):
    """A server a test spawns inherits its spawner's environment, so
    each of these markers must make the spawned process count as a
    test — that is what reaches a server whose own env forgot demo
    mode."""
    assert ads_client._test_process_marker({marker: '1'}) == marker


def test_a_clean_environment_is_only_a_test_in_process():
    """With no markers in the environment, the in-process leg decides:
    under pytest the module is loaded, so this process is a test."""
    assert ads_client._test_process_marker({}) == 'pytest'


def test_a_real_install_is_not_refused(tmp_path):
    """A real user install — no pytest, no CI, no inherited markers —
    must resolve and use the production service exactly as before.

    Probed in a subprocess (the one way to run app code without pytest
    in ``sys.modules`` from inside pytest), with every test marker
    scrubbed from its environment.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ads_client._TEST_PROCESS_ENV_MARKERS
    }
    env['VIBE_HOME'] = str(tmp_path)
    probe = (
        'from app import ads_client\n'
        'assert ads_client._test_process_marker() is None\n'
        'ads_client._refuse_production(ads_client.PRODUCTION_SERVICE_URL)\n'
        'print("real install unaffected")\n'
    )
    done = subprocess.run(
        [sys.executable, '-c', probe],
        env=env,
        cwd=Path(ads_client.__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
        encoding='utf-8',
    )
    assert done.returncode == 0, done.stderr
    assert 'real install unaffected' in done.stdout
