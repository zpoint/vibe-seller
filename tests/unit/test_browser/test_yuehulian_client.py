"""RealYuehulianClient orchestration (open_store write path) with fakes.

The real IO (powershell / inspector ws) is validated live + in e2e; here
we pin the open_store branching and error classification with scenario
fakes for the process + inspector layers. asyncio.sleep is stubbed so the
poll loops don't actually wait.
"""

import asyncio
from unittest import mock

import pytest

from app.browser.adapters import yuehulian_mac
import app.browser.adapters.yuehulian_client as mod
from app.browser.adapters.yuehulian_client import RealYuehulianClient
from app.browser.adapters.yuehulian_dom import (
    CLEAR_SELECTION_JS,
    CLICK_CLOSE_BROWSER_JS,
    CLICK_NEXT_PAGE_JS,
    CONFIRM_DIALOG_JS,
    LOGIN_HASH_JS,
    NAV_TO_STORE_LIST_JS,
    OPEN_BATCH_MENU_JS,
    SCRAPE_STORES_JS,
    click_open_js,
    row_state_js,
    select_only_row_js,
    selected_only_js,
)
from app.browser.inject.errors import (
    CdpUnreachable,
    ClientNotRunning,
    LoginRequired,
    StoreNotFound,
)

pytestmark = pytest.mark.unit

# One data row (numeric-seq first) that parses to store 'store-a'.
_ROWS = ['1\n\t\nstore-a\n\t\nMarketplaceX\n\t\nRegionA', 'Open']


class _FakeProc:
    def __init__(self, *, running=True, pid=123, port=9222, launch_ok=True):
        self._running = running
        self._pid = pid
        self._port = port
        self._launch_ok = launch_ok
        self.locate_error = None  # mirrors ProcessLayer.locate_error

    def is_running(self):
        return self._running

    def main_pid(self):
        return self._pid if self._running else None

    def launch(self):
        self._running = self._launch_ok
        return self._launch_ok

    def read_devtools_port(self, udd, newer_than=None):
        return self._port

    def terminate_kernels(self, udd):
        return []  # the Windows no-op


class _OrphanHoldingProc(_FakeProc):
    """``read_devtools_port`` answers only after the leftover kernel is
    terminated — models an orphaned kernel holding the profile's
    singleton lock: the fresh kernel spawns (the hook records its
    user-data-dir) but never writes DevToolsActivePort."""

    def __init__(self, *, killed_pids=(999,), **kw):
        super().__init__(**kw)
        self._killed_pids = list(killed_pids)
        self.terminate_calls: list[str] = []
        self._orphan_gone = False

    def terminate_kernels(self, udd):
        self.terminate_calls.append(udd)
        if self._killed_pids:
            self._orphan_gone = True
        return list(self._killed_pids)

    def read_devtools_port(self, udd, newer_than=None):
        if not self._orphan_gone:
            return None
        return self._port


class _FakeInspector:
    def __init__(self, *, logged_in=True, rows=None, click='OK:0', udd='C:\\u'):
        self.logged_in = logged_in
        self.rows = rows if rows is not None else _ROWS
        self.click = click
        self.udd = udd
        self._spawns = []
        self.installed = False
        self.uninstalled = False
        self.closed = False

    async def open(self, pid):
        pass

    async def close(self):
        self.closed = True

    async def eval_in_renderer(self, js, **kw):
        if js == LOGIN_HASH_JS:
            return '#/index' if self.logged_in else '#/login'
        if js == NAV_TO_STORE_LIST_JS:
            return 'OK'
        if js == CLICK_NEXT_PAGE_JS:
            return 'END'  # single page by default
        if js == SCRAPE_STORES_JS:
            return self.rows
        # otherwise it's the click-open JS
        if self.click.startswith('OK') and self.udd is not None:
            self._spawns.append({'udd': self.udd, 'ts': 1})
        return self.click

    async def install_spawn_hook(self):
        self.installed = True

    async def uninstall_spawn_hook(self):
        self.uninstalled = True

    async def recorded_spawns(self):
        return list(self._spawns)


class _SlowTableInspector(_FakeInspector):
    """Returns an empty store table for the first ``empty_rounds`` scrapes,
    then the populated rows — simulating the el-table rendering late on a
    freshly started / just-logged-in client."""

    def __init__(self, *, empty_rounds, **kw):
        super().__init__(**kw)
        self._empty_rounds = empty_rounds
        self.scrape_calls = 0

    async def eval_in_renderer(self, js, **kw):
        if js == SCRAPE_STORES_JS:
            self.scrape_calls += 1
            if self.scrape_calls <= self._empty_rounds:
                return []  # table not rendered yet
            return self.rows
        return await super().eval_in_renderer(js, **kw)


class _PaginatedInspector(_FakeInspector):
    """Serves one page of store rows at a time; CLICK_NEXT advances to the
    next page until the last (then 'END'), NAV resets to page 1 — models the
    el-table pagination so enumerate/open must page through."""

    def __init__(self, *, pages, **kw):
        super().__init__(**kw)
        self._pages = pages
        self._page = 0

    async def eval_in_renderer(self, js, **kw):
        if js == NAV_TO_STORE_LIST_JS:
            self._page = 0
            return 'OK'
        if js == CLICK_NEXT_PAGE_JS:
            if self._page < len(self._pages) - 1:
                self._page += 1
                return 'OK'
            return 'END'
        if js == SCRAPE_STORES_JS:
            return self._pages[self._page]
        return await super().eval_in_renderer(js, **kw)


class _LoginInspector(_FakeInspector):
    """Starts logged OUT; after the team-login form is submitted it reports
    logged-in iff ``logs_in`` — models auto-login + its failure modes.

    ``form_results`` (when given) is consumed one per form attempt —
    models a form that is not driveable YET (the tab's inputs render
    asynchronously after the tab click, seen live on the Mac client):
    NOFIELDS, NOFIELDS, then OK."""

    def __init__(
        self,
        *,
        logs_in=True,
        form_result='OK',
        form_results=None,
        **kw,
    ):
        super().__init__(logged_in=False, **kw)
        self._logs_in = logs_in
        self._form_result = form_result
        self._form_results = list(form_results or [])
        self.submitted = False
        self.form_attempts = 0

    async def eval_in_renderer(self, js, **kw):
        if js == LOGIN_HASH_JS:
            return '#/index' if (self.submitted and self._logs_in) else ''
        if '团队登录' in js:  # the fill_team_login_js payload
            self.form_attempts += 1
            if self._form_results:
                result = self._form_results.pop(0)
            else:
                result = self._form_result
            if result == 'OK':
                self.submitted = True
            return result
        return await super().eval_in_renderer(js, **kw)


class _NotReadyInspector(_FakeInspector):
    """Renderer has no BrowserWindow for the first ``not_ready_rounds``
    probes (a freshly launched client still creating its window), then it
    responds — models the cold-start gap between the MAIN process appearing
    and the renderer being driveable."""

    def __init__(self, *, not_ready_rounds, **kw):
        super().__init__(**kw)
        self._not_ready = not_ready_rounds
        self.probe_calls = 0

    async def eval_in_renderer(self, js, **kw):
        if js == LOGIN_HASH_JS:
            self.probe_calls += 1
            if self.probe_calls <= self._not_ready:
                raise RuntimeError('getAllWindows()[0] is undefined')
        return await super().eval_in_renderer(js, **kw)


@pytest.fixture(autouse=True)
def _windows_host(monkeypatch):
    """The fakes here replace the Windows layers, so the client must pick
    those whatever host runs the suite: on a Mac it otherwise drove the
    real client. The Mac pick has its own test below."""
    monkeypatch.setattr(mod, 'get_platform', lambda: 'windows')


def _patched(proc, insp):
    return (
        mock.patch.object(mod, 'ProcessLayer', return_value=proc),
        mock.patch.object(mod, 'InspectorSession', return_value=insp),
        mock.patch.object(mod.asyncio, 'sleep', new=mock.AsyncMock()),
    )


_CREDS = {
    'yuehulian_team_name': 't',
    'yuehulian_subaccount': 'a',
    'yuehulian_password': 'p',
}


async def _ensure_login(insp, cfg):
    p1, p2, p3 = _patched(_FakeProc(), insp)
    with p1, p2, p3:
        await RealYuehulianClient(cfg).ensure_logged_in()


async def _open(proc, insp, ref='store-a'):
    p1, p2, p3 = _patched(proc, insp)
    with p1, p2, p3:
        client = RealYuehulianClient({})
        return await client.open_store(ref)


async def test_open_store_happy_path():
    insp = _FakeInspector(udd='C:\\udd\\x')
    opened = await _open(_FakeProc(port=9333), insp)
    assert opened.cdp_host == '127.0.0.1'
    assert opened.cdp_port == 9333
    assert opened.user_data_dir == 'C:\\udd\\x'
    assert insp.installed and insp.uninstalled and insp.closed


async def test_open_store_unknown_store_is_store_not_found():
    insp = _FakeInspector(rows=['9\n\t\nother\n\t\nMX'])
    with pytest.raises(StoreNotFound):
        await _open(_FakeProc(), insp, ref='store-a')
    # never touched the spawn hook for a store that does not exist
    assert insp.installed is False


async def test_open_store_not_logged_in_is_login_required():
    insp = _FakeInspector(logged_in=False)
    with pytest.raises(LoginRequired):
        await _open(_FakeProc(), insp)
    assert insp.installed is False


async def test_open_store_no_spawn_is_cdp_unreachable():
    # Click "succeeds" but no kernel spawn is intercepted → unreachable,
    # and the hook is still cleaned up.
    insp = _FakeInspector(udd=None)
    with pytest.raises(CdpUnreachable):
        await _open(_FakeProc(), insp)
    assert insp.installed and insp.uninstalled


async def test_open_store_no_port_is_cdp_unreachable():
    insp = _FakeInspector(udd='C:\\udd\\x')
    with pytest.raises(CdpUnreachable):
        await _open(_FakeProc(port=None), insp)


class _StaleEnvInspector(_FakeInspector):
    """The client lists the store as 'Opened' though nothing of ours runs
    it — what a restarted client shows for an env it was killed with. Its
    own batch "close browser" (select row → menu → close → confirm) flips
    the row back to 'Open'."""

    def __init__(self, *, close_item=True, settles=('OK:0',), **kw):
        super().__init__(**kw)
        self.stale = True
        self.close_item = close_item
        # What successive read-backs of the selection return (the boxes
        # re-render asynchronously, so the first reads can lag).
        self.settles = list(settles)
        self.calls: list[str] = []

    async def eval_in_renderer(self, js, **kw):
        if js == select_only_row_js('store-a'):
            self.calls.append('select-only')
            return 'CLICKED:0'
        if js == selected_only_js('store-a'):
            return (
                self.settles.pop(0)
                if len(self.settles) > 1
                else self.settles[0]
            )
        if js == OPEN_BATCH_MENU_JS:
            self.calls.append('batch-menu')
            return 'OK'
        if js == CLICK_CLOSE_BROWSER_JS:
            self.calls.append('close')
            return 'CLICKED' if self.close_item else 'NOITEM:Delete|解绑环境'
        if js == CONFIRM_DIALOG_JS:
            self.calls.append('confirm')
            self.stale = False
            return 'CONFIRMED'
        if js == row_state_js('store-a'):
            return 'OPEN:Opened' if self.stale else 'CLOSED'
        if js == CLEAR_SELECTION_JS:
            self.calls.append('clear-selection')
            return 'OK'
        if js == click_open_js('store-a'):
            self.calls.append('click-open')
            if self.stale:
                return 'ALREADYOPEN:Opened'
        return await super().eval_in_renderer(js, **kw)


async def test_a_leftover_open_env_is_closed_in_the_client_and_reopened():
    """The user's requirement: if the 悦互联 client was closed (or crashed)
    mid-task, the next browser use must bring the browser back by itself.
    A restarted client still lists the env as 'Opened' — close it there,
    then open it again with a debug port. Was: CdpUnreachable, forever,
    until a human closed it."""
    insp = _StaleEnvInspector(udd='C:\\udd\\x')
    opened = await _open(_FakeProc(port=9444), insp)
    assert opened.cdp_port == 9444
    assert insp.calls == [
        'click-open',
        'select-only',
        'batch-menu',
        'close',
        'confirm',
        'clear-selection',
        'click-open',
    ]
    assert insp.installed and insp.uninstalled


async def test_when_the_env_cannot_be_closed_it_is_reported_clearly():
    """No close action (a client UI change): report it as CdpUnreachable —
    not a misleading StoreNotFound — leave nothing ticked, and still
    remove the spawn hook."""
    insp = _StaleEnvInspector(close_item=False)
    with pytest.raises(CdpUnreachable):
        await _open(_FakeProc(), insp)
    assert 'clear-selection' in insp.calls
    assert insp.calls.count('click-open') == 1
    assert insp.installed and insp.uninstalled
    with pytest.raises(StoreNotFound):
        await _open(_FakeProc(), _FakeInspector(click='NOTFOUND'))


async def test_a_row_that_cannot_be_ticked_alone_is_never_batch_closed():
    """The batch close acts on every ticked row; if the selection is not
    exactly this store's row, nothing is closed."""
    insp = _StaleEnvInspector(settles=('BADSELECT',))
    with pytest.raises(CdpUnreachable):
        await _open(_FakeProc(), insp)
    assert 'batch-menu' not in insp.calls and 'close' not in insp.calls


async def test_the_selection_is_read_back_until_it_settles():
    """Element-UI ticks the box asynchronously: right after the click the
    row can still read unticked. Seen live on a client that had just been
    restarted — the close was refused as BADSELECT. Read it back until it
    settles, then close."""
    insp = _StaleEnvInspector(settles=('BADSELECT', 'BADSELECT', 'OK:0'))
    opened = await _open(_FakeProc(port=9555), insp)
    assert opened.cdp_port == 9555
    assert 'close' in insp.calls


async def test_one_driver_of_the_client_gui_at_a_time():
    """Store setup's list and a task's open act on the same client window;
    their inspector sessions must not interleave."""
    real_sleep = asyncio.sleep
    events: list[str] = []

    class _Recording(_FakeInspector):
        def __init__(self, tag, **kw):
            super().__init__(**kw)
            self.tag = tag

        async def open(self, pid):
            events.append(f'open-{self.tag}')
            await real_sleep(0.05)

        async def close(self):
            await real_sleep(0.05)
            events.append(f'close-{self.tag}')

    a, b = _Recording('list'), _Recording('open', udd='C:\\u')
    with (
        mock.patch.object(mod, 'ProcessLayer', return_value=_FakeProc()),
        mock.patch.object(mod, 'InspectorSession', side_effect=[a, b]),
        mock.patch.object(mod.asyncio, 'sleep', new=mock.AsyncMock()),
    ):
        await asyncio.gather(
            RealYuehulianClient({}).list_stores(),
            RealYuehulianClient({}).open_store('store-a'),
        )
    assert events in (
        ['open-list', 'close-list', 'open-open', 'close-open'],
        ['open-open', 'close-open', 'open-list', 'close-list'],
    ), events


async def test_list_stores_waits_for_the_table_to_render():
    # The store table renders async; the first few scrapes see 0 rows. The
    # enumerate must poll until rows appear instead of reporting "no stores"
    # on a freshly started / just-logged-in client (the user-reported bug).
    insp = _SlowTableInspector(empty_rounds=3)
    p1, p2, p3 = _patched(_FakeProc(), insp)
    with p1, p2, p3:
        stores = await RealYuehulianClient({}).list_stores()
    assert [s.name for s in stores] == ['store-a']
    assert insp.scrape_calls >= 4  # polled past the empty rounds


async def test_list_stores_twist_empty_login_returns_empty_not_hang():
    # Negative control: the table never populates (a genuinely empty login)
    # → return [] after the bounded budget, never an unbounded wait.
    insp = _SlowTableInspector(empty_rounds=10_000)
    p1, p2, p3 = _patched(_FakeProc(), insp)
    with p1, p2, p3:
        stores = await RealYuehulianClient({}).list_stores()
    assert stores == []
    assert insp.scrape_calls == 15  # the attempts budget, then gives up


async def test_list_stores_collects_across_pages():
    # Enumerate must page through the el-table (user runs 5/page with >5
    # stores) — not just return page 1. Negative control: pre-pagination it
    # returned only the first page.
    p1 = ['1\n\t\npage1-a\n\t\nMX', '2\n\t\npage1-b\n\t\nMX']
    p2 = ['3\n\t\npage2-c\n\t\nMX']
    insp = _PaginatedInspector(pages=[p1, p2])
    a, b, c = _patched(_FakeProc(), insp)
    with a, b, c:
        stores = await RealYuehulianClient({}).list_stores()
    assert [s.name for s in stores] == ['page1-a', 'page1-b', 'page2-c']


async def test_list_stores_single_page_terminates():
    # Twist: one page (CLICK_NEXT → 'END') → just that page, no hang.
    insp = _FakeInspector(rows=['1\n\t\nonly-one\n\t\nMX'])
    a, b, c = _patched(_FakeProc(), insp)
    with a, b, c:
        stores = await RealYuehulianClient({}).list_stores()
    assert [s.name for s in stores] == ['only-one']


async def test_open_store_finds_store_on_page_two():
    # A store on page 2/3 must still be openable — open pages through until
    # the row is present, then clicks Open there.
    p1 = ['1\n\t\npage1-a\n\t\nMX']
    p2 = ['2\n\t\ntarget\n\t\nMX']
    insp = _PaginatedInspector(pages=[p1, p2], udd='C:\\udd\\z')
    opened = await _open(_FakeProc(port=9555), insp, ref='target')
    assert opened.cdp_port == 9555


async def test_open_store_absent_across_all_pages_is_not_found():
    # Twist: a store on no page → StoreNotFound after exhausting pages.
    p1 = ['1\n\t\npage1-a\n\t\nMX']
    p2 = ['2\n\t\npage2-b\n\t\nMX']
    insp = _PaginatedInspector(pages=[p1, p2])
    with pytest.raises(StoreNotFound):
        await _open(_FakeProc(), insp, ref='ghost')


async def test_ensure_logged_in_noop_when_already_logged_in():
    insp = _FakeInspector()  # logged_in=True by default
    await _ensure_login(insp, _CREDS)  # returns without touching the form


async def test_ensure_logged_in_auto_logs_in_when_logged_out():
    insp = _LoginInspector(logs_in=True)
    await _ensure_login(insp, _CREDS)
    assert insp.submitted  # drove the team-login form


async def test_ensure_logged_in_no_creds_raises_without_touching_form():
    insp = _LoginInspector()
    with pytest.raises(LoginRequired):
        await _ensure_login(insp, {})  # no creds in config
    assert insp.submitted is False  # no creds → never try the form


async def test_ensure_logged_in_form_not_driveable_raises():
    # Twist: the form could not be driven (UI changed) → LoginRequired.
    insp = _LoginInspector(form_result='NOFIELDS')
    with pytest.raises(LoginRequired):
        await _ensure_login(insp, _CREDS)
    assert insp.form_attempts == 10  # polled before giving up


async def test_ensure_logged_in_retries_a_form_that_mounts_late():
    """A first NOFIELDS can mean "the login tab is still rendering", not
    "the UI changed" (the inputs mount asynchronously after the tab
    click — seen live on the Mac client, a latent race on Windows).
    The client polls the same JS and logs in when it appears."""
    insp = _LoginInspector(
        logs_in=True, form_results=['NOFIELDS', 'NOFIELDS', 'OK']
    )
    await _ensure_login(insp, _CREDS)
    assert insp.submitted
    assert insp.form_attempts == 3


async def test_ensure_logged_in_submitted_but_stays_logged_out_raises():
    # Twist: form submitted OK but login never took (bad creds) → raise, not
    # a false success.
    insp = _LoginInspector(logs_in=False, form_result='OK')
    with pytest.raises(LoginRequired):
        await _ensure_login(insp, _CREDS)
    assert insp.submitted


async def test_ensure_running_launches_when_down():
    proc = _FakeProc(running=False, launch_ok=True)
    p1, p2, p3 = _patched(proc, _FakeInspector())
    with p1, p2, p3:
        await RealYuehulianClient({}).ensure_running()
    assert proc.is_running() is True


async def test_ensure_running_twist_launch_fails_is_client_not_running():
    proc = _FakeProc(running=False, launch_ok=False)
    p1, p2, p3 = _patched(proc, _FakeInspector())
    with p1, p2, p3, pytest.raises(ClientNotRunning):
        await RealYuehulianClient({}).ensure_running()


async def test_ensure_running_waits_for_renderer_ready_after_launch():
    """Cold start: ensure_running must not return until the renderer can run
    JS. The MAIN process appears at once but the BrowserWindow is created a
    few seconds later; returning early let open_store race a window-less
    renderer — the 'main browser start failed' the user hit on a client they
    had just exited. The probe must retry past the not-ready rounds."""
    proc = _FakeProc(running=False, launch_ok=True)
    insp = _NotReadyInspector(not_ready_rounds=3)
    p1, p2, p3 = _patched(proc, insp)
    with p1, p2, p3:
        await RealYuehulianClient({}).ensure_running()
    # 3 not-ready probes + 1 that succeeds = the renderer was polled, not
    # assumed ready from main_pid alone (pre-fix: 0 renderer probes).
    assert insp.probe_calls >= 4


# ── platform layer picking: macOS builds the Mac layers ─────────────


async def test_on_mac_the_client_builds_the_mac_layers():
    """``get_platform() == 'mac'`` must construct the Mac process layer
    and inspector (the DOM logic is shared); anything else keeps the
    Windows ones. Patches both branches' names, so a swap either way
    fails loudly."""
    win_proc = _FakeProc()
    mac_proc = _FakeProc()
    mac_insp = _FakeInspector()
    with (
        mock.patch.object(mod, 'get_platform', return_value='mac'),
        mock.patch.object(
            yuehulian_mac, 'MacProcessLayer', return_value=mac_proc
        ),
        mock.patch.object(
            yuehulian_mac, 'MacInspectorSession', return_value=mac_insp
        ),
        mock.patch.object(mod, 'ProcessLayer', return_value=win_proc),
        mock.patch.object(
            mod, 'InspectorSession', return_value=_FakeInspector()
        ),
        mock.patch.object(mod.asyncio, 'sleep', new=mock.AsyncMock()),
    ):
        client = RealYuehulianClient({})
        assert client._proc is mac_proc
        async with client._inspector() as insp:
            assert insp is mac_insp


async def test_off_mac_the_client_builds_the_windows_layers():
    win_proc = _FakeProc()
    win_insp = _FakeInspector()
    with (
        mock.patch.object(mod, 'get_platform', return_value='wsl'),
        mock.patch.object(mod, 'ProcessLayer', return_value=win_proc),
        mock.patch.object(mod, 'InspectorSession', return_value=win_insp),
        mock.patch.object(
            yuehulian_mac,
            'MacProcessLayer',
            side_effect=AssertionError('must not build the Mac layer'),
        ),
    ):
        client = RealYuehulianClient({})
        assert client._proc is win_proc
        async with client._inspector() as insp:
            assert insp is win_insp


# ── leftover kernels (a SIGKILLed client orphans them) ──────────────


async def test_open_store_recovers_when_a_leftover_kernel_holds_the_profile():
    """The user's requirement extended to the Mac: a client killed with
    SIGKILL leaves its kernel behind (re-parented, still holding the
    env's singleton lock), so the fresh spawn never writes
    DevToolsActivePort. When the process layer terminates leftover
    kernels for that env, open_store retries once and recovers."""
    proc = _OrphanHoldingProc(port=9555)
    insp = _FakeInspector(udd='C:\\udd\\x')
    opened = await _open(proc, insp)
    assert opened.cdp_port == 9555
    assert opened.user_data_dir == 'C:\\udd\\x'
    assert proc.terminate_calls == ['C:\\udd\\x']  # asked for THIS env
    assert len(insp._spawns) == 2  # the retry clicked Open again
    assert insp.installed and insp.uninstalled


async def test_open_store_without_leftovers_keeps_the_cdp_error():
    """Nothing to terminate (the Windows no-op) → the original
    CdpUnreachable, no retry click."""
    proc = _OrphanHoldingProc(port=9555, killed_pids=())
    insp = _FakeInspector(udd='C:\\udd\\x')
    with pytest.raises(CdpUnreachable):
        await _open(proc, insp)
    assert proc.terminate_calls == ['C:\\udd\\x']  # checked, found none
    assert len(insp._spawns) == 1  # no second click
