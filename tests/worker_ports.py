"""One CDP-proxy port band per xdist worker, for the non-e2e test tiers.

Every xdist worker is a process on the same machine, sharing one port
namespace. With the product's default proxy base (9222) every worker's
``BrowserManager`` walks the same range: a worker whose idle sweep just
stopped a browser frees its port, and the next worker starting a
browser takes that exact port before the first one's
``port_is_free`` assertion runs (workflow shard 3 failed on
``test_after_the_last_task`` that way — its worker had skipped
9222-9227, held by other workers, and landed on 9228/9229).

Each worker gets a 100-port band above Linux's ephemeral range
(32768-60999): the proxy allocator starts at the band's base
(``VIBE_CDP_PROXY_BASE``) and walks up to 64 ports, and an aux
browser's floor walk starts at the same base, so every port a worker's
tests open stays in its own band and the kernel's ephemeral pool (and
every other worker) never hands it out. Only xdist workers get a band;
a single-process run keeps the product default unchanged.

(On macOS the ephemeral range reaches 65535, so a band inside it is
still exposed to another local process; CI and Linux are fully
isolated. The band is never used by e2e, which owns its own servers.)
"""

import os
import socket

BASE_ENV = 'VIBE_CDP_PROXY_BASE'
#: First port of worker gw0's band. Above Linux's default ephemeral max
#: (60999) and inside resolve_proxy_base's 1024-65000 range.
BAND_START = 61000
#: Gap between workers' bands (> MAX_PORT_WALK).
BAND_STRIDE = 100
#: ``ProxyPortAllocator.MAX_PORT_WALK`` — the walk never leaves a band.
MAX_PORT_WALK = 64


def worker_proxy_base(worker: str | None) -> int | None:
    """The proxy base for *PYTEST_XDIST_WORKER* (``gw0``, ``gw1`` …).

    None when there is no xdist worker (a plain run keeps the product
    default) or the computed band would run past the port ceiling.
    """
    if not worker:
        return None
    digits = worker.removeprefix('gw')
    if not digits.isdigit():
        return None
    base = BAND_START + int(digits) * BAND_STRIDE
    if base + MAX_PORT_WALK >= 65536:
        return None
    return base


#: Ports for servers and browsers a test starts itself: below every OS's
#: ephemeral range, so the kernel never hands one to another process, and
#: a slice per worker, so no two workers pick the same one.
FREE_START = 10000
FREE_SLICE = 400
_next_free = 0


def free_port() -> int:
    """A port nothing listens on, from this worker's own slice.

    Not ``bind(0)``: between that probe and the real bind the kernel can
    give the port to any other socket on the machine.
    """
    global _next_free
    digits = os.environ.get('PYTEST_XDIST_WORKER', '').removeprefix('gw')
    start = FREE_START + int(digits or 0) * FREE_SLICE
    for _ in range(FREE_SLICE):
        port = start + _next_free % FREE_SLICE
        _next_free += 1
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError:
                continue
        return port
    raise RuntimeError(f'no free port from {start}')
