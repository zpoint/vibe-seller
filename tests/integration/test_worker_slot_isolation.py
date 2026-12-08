"""Worker slots against a REAL browser, through the REAL wrapper.

The existing mux integration tests (``test_cdp_mux_proxy.py``,
``test_cdp_mux_browser_use.py``) already prove that N clients with
distinct ids get isolated tabs on one Chromium. They do it by
*fabricating* the ids — ``/client-task-a``, ``/client-task-b``.

That leaves the half this feature actually added unproven: that
``browser-use --worker N``, run out of the generated per-store wrapper
with ONE shared ``VIBE_TASK_ID`` (what a parent agent and its subagents
really have), is what produces those distinct ids. A wrapper bug that
handed two concurrent callers the same client id would sail through
every existing test and silently merge two agents onto one tab.

So this drives the genuine artefact end to end:

    write_browser_use_wrapper()  ->  bash wrapper  ->  browser-use
      ->  browser_harness daemon  ->  CDPMuxProxy  ->  real Chromium

No vibe-seller server is needed: the wrapper's auto-start probe really
runs (REAL curl against the harness's own mux, which serves the shared
instance id), and because it answers as ours the start API is never
called. A mux serving a DIFFERENT id is refused — pinned by
``test_a_foreign_proxy_is_refused_by_the_wrapper`` below.

Ownership is asserted against the live proxy OBJECT (``_clients``,
``_target_to_client``, ``_session_to_client``) rather than parsed out of
logs — in-process, so it is exact.
"""

import asyncio
import http.server
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import tempfile
import threading
import uuid

import pytest

from app.browser.cdp_mux_proxy import CDPMuxProxy
import app.browser.wrapper as wrapper_mod
from app.browser.wrapper import write_browser_use_wrapper
from tests.integration.conftest import cleanup_browser_tabs

SLUG = 'wslot'
# The server-instance id shared by the harness's proxy and the wrapper
# it bakes: since wrapper v9 the liveness probe is an OWNERSHIP probe
# (the mux must answer /vibe/instance with the baked id), so a harness
# proxy without the id reads as foreign and the wrapper refuses it.
# Same id on both sides = "this server's own proxy", which is what the
# slot-isolation contract is about.
INSTANCE_ID = 'wslot-test-instance'
# One page per concurrent driver. Distinct tokens are what turn a
# silent cross-read into a hard assertion failure.
PAGES = {
    '/alpha': 'TOKEN_ALPHA',
    '/beta': 'TOKEN_BETA',
    '/gamma': 'TOKEN_GAMMA',
}
_HTML = '<!doctype html><title>{t}</title><p id="tok">{t}</p>'


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        tok = PAGES.get(self.path)
        if not tok:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(_HTML.format(t=tok).encode())

    def log_message(self, *a):
        pass


@pytest.fixture(scope='module')
def site():
    # Threading: three browsers hit this at once, and a serialising
    # server would make the test slow for a reason unrelated to it.
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_address[1]}'
    srv.shutdown()
    srv.server_close()


@pytest.fixture
async def slot_env(_browser, tmp_path):
    """Proxy on the shared Chromium + a real wrapper pointed at it."""
    pp = _free_port()
    proxy = CDPMuxProxy(
        listen_port=pp,
        target_port=_browser,
        cleanup_grace=0,
        instance_id=INSTANCE_ID,
    )
    await proxy.start()

    bin_dir = tmp_path / 'bin'
    real_bin, wrapper_mod._BIN_DIR = wrapper_mod._BIN_DIR, bin_dir
    try:
        write_browser_use_wrapper(
            SLUG,
            'chrome',
            pp,
            api_port=_free_port(),
            store_id='wslot-store',
            slug=SLUG,
            instance_id=INSTANCE_ID,
        )
    finally:
        wrapper_mod._BIN_DIR = real_bin

    path = bin_dir / SLUG / 'browser-use'

    yield {'proxy': proxy, 'wrapper': path, 'port': pp}

    await proxy.stop()
    await cleanup_browser_tabs(_browser)


async def _drive(wrapper: Path, task_id: str, url: str, *flags: str) -> str:
    """Async shim — see :func:`_drive_blocking`.

    The proxy under test runs on THIS event loop, so a blocking wait
    here would stop it serving: the daemon's CDP handshake then times
    out and the test fails for a reason that has nothing to do with
    slots. Hand the blocking work to a thread and keep the loop free.
    """
    return await asyncio.get_running_loop().run_in_executor(
        None, _drive_blocking, wrapper, task_id, url, *flags
    )


def _drive_blocking(wrapper: Path, task_id: str, url: str, *flags: str) -> str:
    """Open ``url`` and read its token back in ONE wrapper call.

    Output goes to files, never pipes: a call that starts a daemon
    leaves a detached ``browser_harness`` process holding the inherited
    stdout, so ``capture_output=True`` would block on an EOF that only
    arrives when that daemon dies.
    """
    code = (
        f'new_tab("{url}")\n'
        'wait_for_load()\n'
        'print("TOKEN=" + (js("document.getElementById(\'tok\').textContent")'
        ' or "NONE"))\n'
    )
    env = {**os.environ, 'VIBE_TASK_ID': task_id}
    for v in ('BU_NAME', 'BU_CDP_WS', 'BU_CDP_URL'):
        env.pop(v, None)
    with tempfile.TemporaryDirectory() as tmp:
        out, err = Path(tmp) / 'o', Path(tmp) / 'e'
        with (
            open(out, 'w+', encoding='utf-8') as fo,
            open(err, 'w+', encoding='utf-8') as fe,
            open(Path(tmp) / 'i', 'w+', encoding='utf-8') as fi,
        ):
            fi.write(code)
            fi.seek(0)
            proc = subprocess.Popen(
                [str(wrapper), *flags],
                stdin=fi,
                stdout=fo,
                stderr=fe,
                env=env,
                start_new_session=True,
            )
            try:
                rc = proc.wait(timeout=180)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                proc.wait(timeout=30)
                raise AssertionError(
                    f'{flags or "(main)"} hung >180s'
                ) from None
        so, se = (
            out.read_text(errors='replace', encoding='utf-8'),
            err.read_text(errors='replace', encoding='utf-8'),
        )
    assert rc == 0, f'{flags or "(main)"} rc={rc}\n{so[-600:]}\n{se[-600:]}'
    m = re.search(r'TOKEN=(\S+)', so)
    assert m, f'no token: {so[-600:]}'
    return m.group(1)


def _run_wrapper_probe(
    wrapper: Path, task_id: str
) -> subprocess.CompletedProcess:
    """Invoke the wrapper's arg guard and capture its verdict.

    Blocking, like :func:`_drive_blocking`: the caller hands it to a
    thread so the proxy under test keeps serving.
    """
    return subprocess.run(
        [str(wrapper), '--worker', '99'],
        input='print("nope")\n',
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, 'VIBE_TASK_ID': task_id},
        encoding='utf-8',
    )


def _run_wrapper_once(
    wrapper: Path, task_id: str
) -> subprocess.CompletedProcess:
    """One plain wrapper call (runs the auto-start ownership probe)."""
    return subprocess.run(
        [str(wrapper)],
        input='print("nope")\n',
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, 'VIBE_TASK_ID': task_id},
        encoding='utf-8',
    )


@pytest.mark.integration
class TestWorkerSlotIsolationRealBrowser:
    async def test_three_concurrent_drivers_keep_their_own_tabs(
        self, slot_env, site
    ):
        """Main + two slots, one shared task id, one real Chromium.

        Asserts the two things that matter together: each driver reads
        the page IT opened (no cross-read), and the proxy's ownership
        maps partition cleanly (no shared tab or CDP session).
        """
        proxy, wrapper = slot_env['proxy'], slot_env['wrapper']
        task_id = str(uuid.uuid4())
        plan = [
            ((), f'{site}/alpha', 'TOKEN_ALPHA'),
            (('--worker', '1'), f'{site}/beta', 'TOKEN_BETA'),
            (('--worker', '2'), f'{site}/gamma', 'TOKEN_GAMMA'),
        ]
        got = await asyncio.wait_for(
            asyncio.gather(
                *(
                    _drive(wrapper, task_id, url, *flags)
                    for flags, url, _ in plan
                )
            ),
            timeout=300,
        )

        for (flags, _, want), actual in zip(plan, got, strict=True):
            assert actual == want, (
                f'{flags or "(main)"} read {actual!r}, expected {want!r} — '
                "a driver was looking at another driver's tab"
            )

        # --- the ids the WRAPPER minted, not ids we invented ---
        expected = {task_id, f'{task_id}-w1', f'{task_id}-w2'}
        seen = set(proxy._clients) | set(proxy._deferred_cleanups)
        assert expected <= seen, f'missing slot clients: {expected - seen}'

        # --- ownership partitions ---
        owners = {}
        for tid, cid in proxy._target_to_client.items():
            owners.setdefault(cid, set()).add(tid)
        for a in expected:
            for b in expected:
                if a < b:
                    assert not (owners.get(a, set()) & owners.get(b, set())), (
                        f'{a} and {b} share a tab'
                    )
        sess = {}
        for sid, cid in proxy._session_to_client.items():
            sess.setdefault(cid, set()).add(sid)
        for a in expected:
            for b in expected:
                if a < b:
                    assert not (sess.get(a, set()) & sess.get(b, set())), (
                        f'{a} and {b} share a CDP session'
                    )

    async def test_flagless_callers_share_one_client(self, slot_env, site):
        """Contrast case — the slot is what creates the separation.

        Without it, two callers on one task id resolve to a single
        daemon and a single mux client. If this ever starts producing
        two clients, the ids stopped deriving from VIBE_TASK_ID.
        """
        proxy, wrapper = slot_env['proxy'], slot_env['wrapper']
        task_id = str(uuid.uuid4())
        await _drive(wrapper, task_id, f'{site}/alpha')
        await _drive(wrapper, task_id, f'{site}/beta')
        ids = {
            c
            for c in set(proxy._clients) | set(proxy._deferred_cleanups)
            if c.startswith(task_id)
        }
        assert ids == {task_id}, f'expected one client, got {ids}'

    async def test_out_of_range_slot_never_reaches_the_proxy(
        self, slot_env, site
    ):
        """The bound is enforced before a connection is ever made."""
        proxy, wrapper = slot_env['proxy'], slot_env['wrapper']
        task_id = str(uuid.uuid4())
        proc = await asyncio.get_running_loop().run_in_executor(
            None, _run_wrapper_probe, wrapper, task_id
        )
        assert proc.returncode == 1
        assert 'ERROR: --worker' in proc.stderr
        assert not [
            c
            for c in set(proxy._clients) | set(proxy._deferred_cleanups)
            if c.startswith(task_id)
        ]

    async def test_a_foreign_proxy_is_refused_by_the_wrapper(
        self, _browser, tmp_path, site
    ):
        """The ownership half of the v9 probe, against a REAL mux.

        A mux serving ANOTHER server instance's id (here: a different
        constant) on the wrapper's baked port must read as "down": the
        wrapper errors out instead of attaching, and the foreign proxy
        never gains a client. Before PR C1 the liveness probe accepted
        any 200-answer and the daemon attached straight to it.
        """
        pp = _free_port()
        proxy = CDPMuxProxy(
            listen_port=pp,
            target_port=_browser,
            cleanup_grace=0,
            instance_id='some-other-server',
        )
        await proxy.start()
        try:
            bin_dir = tmp_path / 'bin'
            real_bin, wrapper_mod._BIN_DIR = wrapper_mod._BIN_DIR, bin_dir
            try:
                write_browser_use_wrapper(
                    SLUG,
                    'chrome',
                    pp,
                    api_port=_free_port(),
                    store_id='wslot-store',
                    slug=SLUG,
                    instance_id=INSTANCE_ID,
                )
            finally:
                wrapper_mod._BIN_DIR = real_bin
            wrapper = bin_dir / SLUG / 'browser-use'

            task_id = str(uuid.uuid4())
            proc = await asyncio.get_running_loop().run_in_executor(
                None,
                _run_wrapper_once,
                wrapper,
                task_id,
            )
            # Refused loudly, never attached: no daemon handshake, no
            # client on the foreign proxy.
            assert proc.returncode == 1
            assert 'ERROR' in proc.stderr
            assert not [
                c
                for c in set(proxy._clients) | set(proxy._deferred_cleanups)
                if c.startswith(task_id)
            ]
        finally:
            await proxy.stop()
            await cleanup_browser_tabs(_browser)
