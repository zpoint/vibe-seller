"""Switching "run browsers in the background" reaches the aux browser.

A store's aux browser keeps running between calls, so a start after the
switch must open a new one in the new mode, not hand out the old one.
"""

import pytest

from app.browser import aux_browser

pytestmark = pytest.mark.workflow


class _FakeAux:
    def __init__(self, log):
        self._log = log

    async def start(self, config):
        self._log.append(('start', config['headless']))

    async def stop(self, info=None):
        self._log.append(('stop',))


async def test_switching_headless_restarts_a_running_aux_browser(
    admin_client, monkeypatch
):
    log = []

    async def _alive(port):
        return True

    monkeypatch.delenv('CI', raising=False)
    monkeypatch.setattr(aux_browser, '_backends', {})
    monkeypatch.setattr(aux_browser, '_ports', {})
    monkeypatch.setattr(aux_browser, '_alive', _alive)
    monkeypatch.setattr(aux_browser, 'ChromeBackend', lambda: _FakeAux(log))

    resp = await admin_client.post(
        '/api/stores', json={'name': 'acme', 'browser_backend': 'ziniao'}
    )
    assert resp.status_code in (200, 201), resp.text
    start = f'/api/stores/{resp.json()["id"]}/browser/aux/start'

    assert (await admin_client.post(start)).status_code == 200
    resp = await admin_client.put(
        '/api/settings', json={'browser_headless': True}
    )
    assert resp.status_code == 200, resp.text
    assert (await admin_client.post(start)).status_code == 200

    assert log == [('start', False), ('stop',), ('start', True)]
