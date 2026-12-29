"""Per-xdist-worker CDP-proxy port bands (``tests/worker_ports.py``).

gives every xdist worker its own band above Linux's ephemeral range, so
one worker's fresh allocator can never take a port another worker's
idle sweep just freed (workflow shard 3 on ``test_after_the_last_task``).
"""

import os
import socket

import pytest

from app.browser.manager import BrowserManager
from tests import worker_ports

pytestmark = pytest.mark.unit


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('127.0.0.1', port))
        except OSError:
            return False
        return True


class TestWorkerBands:
    def test_each_worker_gets_a_distinct_band(self):
        bases = [worker_ports.worker_proxy_base(f'gw{i}') for i in range(8)]
        assert all(b is not None for b in bases)
        assert bases[0] == worker_ports.BAND_START
        assert len(set(bases)) == len(bases)
        assert all(
            bases[i + 1] - bases[i] == worker_ports.BAND_STRIDE
            for i in range(len(bases) - 1)
        )

    def test_a_band_holds_the_whole_allocator_walk(self):
        for i in range(8):
            base = worker_ports.worker_proxy_base(f'gw{i}')
            assert (
                base + worker_ports.MAX_PORT_WALK
                < base + worker_ports.BAND_STRIDE
            )
            assert base + worker_ports.BAND_STRIDE <= 65536

    def test_bands_sit_above_linux_ephemeral(self):
        # Linux's default ip_local_port_range ends at 60999: nothing the
        # kernel hands to an outgoing connection can land in a band.
        assert worker_ports.BAND_START > 60999

    def test_no_worker_or_bad_name_gets_no_band(self):
        for value in (None, '', 'main', 'gw', 'worker1'):
            assert worker_ports.worker_proxy_base(value) is None

    def test_past_the_port_ceiling_gets_no_band(self):
        assert worker_ports.worker_proxy_base('gw9999') is None

    def test_a_run_under_an_xdist_worker_uses_its_band(self):
        worker = os.environ.get('PYTEST_XDIST_WORKER')
        if not worker:
            pytest.skip('only meaningful in an xdist worker')
        expected = worker_ports.worker_proxy_base(worker)
        assert os.environ.get(worker_ports.BASE_ENV) == str(expected)

    async def test_another_workers_allocator_cannot_take_a_freed_port(
        self, monkeypatch
    ):
        """The shard-3 race, deterministically: worker A allocates and
        releases a proxy port, then worker B's fresh allocator runs.
        With per-worker bands B lands in its own band and A's port stays
        free — the assertion that failed."""
        base_a = worker_ports.worker_proxy_base('gw0')
        base_b = worker_ports.worker_proxy_base('gw1')
        monkeypatch.setenv(worker_ports.BASE_ENV, str(base_a))
        mgr_a = BrowserManager()
        port_a = await mgr_a.ports.allocate('store-a')
        assert mgr_a.ports.pop('store-a') == port_a
        assert _port_is_free(port_a)

        monkeypatch.setenv(worker_ports.BASE_ENV, str(base_b))
        mgr_b = BrowserManager()
        port_b = await mgr_b.ports.allocate('store-b')
        assert port_b != port_a
        assert port_b >= base_b
        # A's just-freed port is still free for A's own next allocation.
        assert _port_is_free(port_a)
