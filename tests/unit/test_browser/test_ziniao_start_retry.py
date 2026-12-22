"""A failed Ziniao start must clean up its own env before an immediate retry.

The transport and CDP proxy are fakes. The peer env and shared-client launch /
kill sentinels pin the isolation contract: recovery closes only the store whose
start failed.
"""

from unittest import mock

import pytest

from app.browser import ziniao as zmod
from app.browser.base import BrowserSessionInfo
from app.browser.ziniao import ZiniaoBackend

pytestmark = pytest.mark.unit

TARGET = 'target-oauth'
PEER = 'peer-oauth'


class FakeZiniaoTransport:
    """Per-profile env state behind the fake Ziniao control API."""

    def __init__(self):
        self.open_envs = {PEER}
        self.actions = []
        self.starts = 0
        self.timeouts = []

    async def connect(self, port, data, timeout):
        action = data['action']
        oauth = data.get('browserOauth')
        self.actions.append((action, oauth))
        self.timeouts.append((action, timeout))
        if action == 'stopBrowser':
            self.open_envs.discard(oauth)
            return {'statusCode': '0'}, '127.0.0.1'
        assert action == 'startBrowser'
        if oauth in self.open_envs:
            return (
                {'statusCode': '-1', 'message': 'browser already running'},
                '127.0.0.1',
            )
        self.starts += 1
        self.open_envs.add(oauth)
        return (
            {'statusCode': '0', 'debuggingPort': 5000 + self.starts},
            '127.0.0.1',
        )


@pytest.fixture
def cfg(cdp_version_port):
    return {
        'company': 'fake-company',
        'username': 'fake-user',
        'password': 'fake-password',
        'socket_port': 16851,
        'browser_oauth': TARGET,
        'proxy_port': cdp_version_port,
        'store_slug': 'fake-store',
    }


def _common_patches(transport, tmp_path):
    return (
        mock.patch.object(zmod, 'update_ziniao_core', new=mock.AsyncMock()),
        mock.patch.object(
            zmod,
            'try_connect_ziniao',
            new=mock.AsyncMock(side_effect=transport.connect),
        ),
        mock.patch.object(
            ZiniaoBackend,
            '_instrumentation_live',
            new=mock.AsyncMock(return_value=True),
        ),
        mock.patch.object(
            ZiniaoBackend,
            '_wait_for_target_stability',
            new=mock.AsyncMock(),
        ),
        mock.patch('app.browser.downloads.DOWNLOADS_DIR', tmp_path),
        mock.patch('app.browser.ziniao_startup.kill_all_ziniao'),
        mock.patch('app.browser.ziniao_startup.launch_ziniao'),
    )


async def test_final_unhealthy_attempt_closes_env_and_allows_retry(
    cfg, tmp_path
):
    """Four stale launches leave no fifth, already-open env for the retry."""
    transport = FakeZiniaoTransport()
    reachable = mock.AsyncMock(side_effect=[False, False, False, False, True])
    patches = _common_patches(transport, tmp_path)
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patches[5] as kill_client,
        patches[6] as launch_client,
        mock.patch.object(ZiniaoBackend, '_cdp_port_reachable', new=reachable),
        mock.patch.object(zmod, 'CDPMuxProxy') as proxy_cls,
    ):
        proxy_cls.return_value.start = mock.AsyncMock()
        proxy_cls.return_value.stop = mock.AsyncMock()
        proxy_cls.return_value.has_active_clients.return_value = False
        proxy_cls.return_value.instance_id = 'fake-instance'

        with pytest.raises(RuntimeError, match='never came up healthy'):
            await ZiniaoBackend().start(cfg)

        # The last opened env is cleaned up too, not just attempts 1-3.
        assert transport.actions == [
            item
            for _ in range(4)
            for item in (
                ('startBrowser', TARGET),
                ('stopBrowser', TARGET),
            )
        ]
        assert TARGET not in transport.open_envs
        assert transport.open_envs == {PEER}

        # BrowserManager discards the failed backend, so retry with a fresh one.
        info = await ZiniaoBackend().start(cfg)
        assert info.cdp_port == 5005
        assert transport.open_envs == {PEER, TARGET}
        kill_client.assert_not_called()
        launch_client.assert_not_called()


async def test_proxy_start_failure_closes_proxy_and_env_before_retry(
    cfg, tmp_path
):
    """A half-started mux is stopped along with the env it was fronting."""
    transport = FakeZiniaoTransport()
    proxies = []

    class FakeProxy:
        def __init__(self, **kwargs):
            self.instance_id = kwargs.get('instance_id')
            self.running = False
            self.stop_calls = 0
            proxies.append(self)

        async def start(self):
            self.running = True
            if len(proxies) == 1:
                raise OSError('fake proxy bind failed')

        async def stop(self):
            self.running = False
            self.stop_calls += 1

        def has_active_clients(self):
            return False

    patches = _common_patches(transport, tmp_path)
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patches[5] as kill_client,
        patches[6] as launch_client,
        mock.patch.object(
            ZiniaoBackend,
            '_cdp_port_reachable',
            new=mock.AsyncMock(return_value=True),
        ),
        mock.patch.object(zmod, 'CDPMuxProxy', FakeProxy),
    ):
        with pytest.raises(OSError, match='fake proxy bind failed'):
            await ZiniaoBackend().start(cfg)

        assert len(proxies) == 1
        assert proxies[0].stop_calls == 1
        assert not proxies[0].running
        assert TARGET not in transport.open_envs
        assert transport.open_envs == {PEER}

        retry_backend = ZiniaoBackend()
        info = await retry_backend.start(cfg)
        assert info.cdp_port == 5002
        assert len(proxies) == 2
        assert proxies[1].running
        assert transport.open_envs == {PEER, TARGET}
        kill_client.assert_not_called()
        launch_client.assert_not_called()

        await retry_backend.stop(BrowserSessionInfo())
        assert transport.open_envs == {PEER}


async def test_start_browser_call_waits_100_s(cfg, tmp_path):
    """One ``startBrowser`` may take 100 s: Ziniao's guide asks for
    more, and the wrapper's 110 s start phase caps it from above."""
    transport = FakeZiniaoTransport()
    transport.open_envs = {PEER, TARGET}  # first start is refused
    patches = _common_patches(transport, tmp_path)
    with (
        patches[0],
        patches[1],
        patches[2],
        patches[3],
        patches[4],
        patches[5],
        patches[6],
        mock.patch.object(
            ZiniaoBackend,
            '_cdp_port_reachable',
            new=mock.AsyncMock(return_value=True),
        ),
        mock.patch.object(zmod, 'CDPMuxProxy') as proxy_cls,
    ):
        proxy_cls.return_value.start = mock.AsyncMock()
        proxy_cls.return_value.instance_id = 'fake-instance'
        await ZiniaoBackend().start(cfg)
    starts = [t for action, t in transport.timeouts if action == 'startBrowser']
    # The refused first call and the one after stopBrowser.
    assert starts == [100, 100]
