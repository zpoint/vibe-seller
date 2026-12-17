"""The explicit upstream switch: workplace-CLI downloads under one fake.

``VIBE_CLI_UPSTREAM_URL`` (``app/cli_integrations/download.py``) points
every release, registry and archive URL at a local fake upstream —
so the e2e suite installs a stand-in CLI through the real install path
with no outside network. Unset, the vendor hosts stand unchanged.
"""

import urllib.request

import pytest

from app.cli_integrations import download, skills
from app.cli_integrations.base import host_platform
from app.cli_integrations.registry import INTEGRATIONS
from tests.e2e import fake_cli_upstream

pytestmark = pytest.mark.unit

UPSTREAM_ENV = 'VIBE_CLI_UPSTREAM_URL'


def test_upstream_override_keeps_every_platform_on_the_local_fake(monkeypatch):
    server = fake_cli_upstream.serve()
    seen: list[str] = []

    def guarded(request, timeout):
        url = request if isinstance(request, str) else request.full_url
        seen.append(url)
        if not url.startswith(server.base + '/'):
            raise OSError(f'outbound request escaped the fake: {url}')
        # Direct to loopback — no proxy probe in the test process.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(request, timeout=timeout)

    monkeypatch.setenv(UPSTREAM_ENV, server.base)
    monkeypatch.setattr(download.system_proxy, 'urlopen', guarded)
    try:
        for key, integ in INTEGRATIONS.items():
            version = integ.latest_version()
            assert version == fake_cli_upstream.VERSIONS[integ.binary], key
            asset = integ.binary_asset(version, host_platform())
            data, _url = download.fetch(asset.urls, verify=asset.verify)
            body = download.archive_member(data, asset.member)
            assert body, f'{key}: the archive carries no binary'
            subs = skills.select(integ.fetch_skills(version), integ.layout)
            assert subs, f'{key}: the skill archive is empty'
    finally:
        server.shutdown()
        server.server_close()
    assert seen
    assert all(url.startswith(server.base + '/') for url in seen)
    # Every request went through the proxy-aware path, not a bare client.
    assert any('/registry.npmjs.org/' in url for url in seen)
    assert any('/releases/download/' in url for url in seen)
    assert any(
        '.tar.gz' in url or '.tgz' in url or '.zip' in url for url in seen
    )


def test_without_the_override_the_vendor_hosts_stand(monkeypatch):
    monkeypatch.delenv(UPSTREAM_ENV, raising=False)
    url = 'https://github.com/googleworkspace/cli/releases/download/v1/a.tar.gz'
    assert download.resolve_upstream(url) == url
