"""The shipped sign-in script, run on a real Chromium by the harness.

Each case plays one way a store's browser fills (or does not fill) a
sign-in page. What matters is what reached the site: a password or code
goes out once and complete, or not at all.
"""

import asyncio
import functools
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid

from playwright.async_api import async_playwright
import psutil
import pytest
import pytest_asyncio

from app.browser.bu_binary import resolve_harness
from tests.integration import signin_site as s
from tests.integration.conftest import _free_port

pytestmark = pytest.mark.asyncio(loop_scope='module')

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / 'app/skills_v2/browser-harness/scripts/bh_signin.py'
_HELPERS = _ROOT / 'app/browser/bh_agent_helpers.py'


@pytest_asyncio.fixture(scope='module', loop_scope='module')
async def store_browser():
    """Chromium as the product starts it: ``navigator.webdriver`` false."""
    port = _free_port()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=[
                f'--remote-debugging-port={port}',
                '--disable-blink-features=AutomationControlled',
            ],
        )
        yield port
        await browser.close()


@pytest.fixture(scope='module')
def harness_dirs():
    # Short: the daemon's unix socket path has a length limit.
    base = tempfile.mkdtemp(
        prefix='bhs', dir=None if os.name == 'nt' else '/tmp'
    )
    agent = Path(base, 'a')
    agent.mkdir()
    shutil.copy(_HELPERS, agent / 'agent_helpers.py')
    yield base, agent
    shutil.rmtree(base, ignore_errors=True)


_TO_FRONT = '    activate_tab(current_tab())\n'
# A minimized window hides its page the way a locked screen does.
_MINIMIZE = (
    "    _w = cdp('Browser.getWindowForTarget')['windowId']\n"
    "    cdp('Browser.setWindowBounds', windowId=_w, "
    "bounds={'windowState': 'minimized'})\n"
    "    assert js('return document.hidden')\n"
)


def _run(browser_port, dirs, url, button='', hidden=False, before=''):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f'http://127.0.0.1:{browser_port}/json/version') as r:
        ws = json.load(r)['webSocketDebuggerUrl']
    base, agent = dirs
    env = {
        **os.environ,
        'BU_NAME': f's{uuid.uuid4().hex[:6]}',
        'BU_CDP_WS': ws,
        'BH_RUNTIME_DIR': base,
        'BH_TMP_DIR': base,
        'BH_AGENT_WORKSPACE': str(agent),
        'BH_TAB_MARKER': '0',
        'BH_TELEMETRY': '0',
        'BH_UPDATE_CHECK': '0',
        'NO_PROXY': '127.0.0.1',
        'no_proxy': '127.0.0.1',
        'LOGIN_URL': url,
        'SIGNIN_BUTTON': button,
    }
    script = before + _SCRIPT.read_text(encoding='utf-8')
    if hidden:
        assert script.count(_TO_FRONT) == 1
        script = script.replace(_TO_FRONT, _TO_FRONT + _MINIMIZE)
    binary = resolve_harness(Path(sys.executable).parent)
    try:
        done = subprocess.run(
            [binary],
            input=script,
            env=env,
            capture_output=True,
            encoding='utf-8',
            timeout=110,
        )
    finally:
        subprocess.run([binary, '--reload'], env=env, capture_output=True)
    lines = [x for x in done.stdout.splitlines() if x.startswith('RESULT ')]
    assert len(lines) == 1, done.stdout + done.stderr
    return json.loads(lines[0][len('RESULT ') :])


async def _sign_in(browser_port, dirs, site, **how):
    return await asyncio.to_thread(
        functools.partial(_run, browser_port, dirs, site.url, **how)
    )


@pytest.mark.parametrize(
    'code',
    [s.SLOW_CODE, s.SLOW_CODE_NO_MAX, s.BOXES, s.EXPIRED_CODE],
    ids=['digit-by-digit', 'no-maxlength', 'one-box-per-digit', 'expired'],
)
async def test_code_is_submitted_once_and_whole(
    store_browser, harness_dirs, code
):
    with s.Site(s.pages(code)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('password', s.PASSWORD), ('code', s.CODE)]
    assert out['ok'] is True and out['steps'] == ['password', 'code']
    # Said where it can be acted on: a saved note may describe another way.
    assert 'What worked here: password, code' in out['reason']


async def test_the_button_is_pressed_when_enter_did_nothing(
    store_browser, harness_dirs
):
    with s.Site(s.pages(password=s.ENTER_IGNORED)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('password', s.PASSWORD), ('code', s.CODE)]
    assert out['ok'] is True


async def test_a_page_only_its_button_submits(store_browser, harness_dirs):
    pages = {'/home': '/login', '/login': s.APP}
    with s.Site(pages) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('password', s.PASSWORD)]
    assert out['ok'] is True


@pytest.mark.parametrize('layout', s.LAYOUTS)
async def test_where_the_form_is_drawn_does_not_matter(
    store_browser, harness_dirs, layout
):
    pages = {'/home': '/login', '/login': s.LAYOUTS[layout]}
    with s.Site(pages) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('password', s.PASSWORD)], out
    assert out['ok'] is True


@pytest.mark.parametrize(
    'code', [s.EMPTY_CODE, s.HALF_CODE], ids=['empty', 'three-digits']
)
async def test_a_code_the_browser_did_not_fill_is_not_sent(
    store_browser, harness_dirs, code
):
    with s.Site(s.pages(code)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.codes() == []
    assert (out['ok'], out['needs'], out['field']) == (
        False,
        'not_filled',
        'code',
    )


async def test_a_refused_code_is_not_sent_again(store_browser, harness_dirs):
    with s.Site(s.pages(), accepts_code=False) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.codes() == [s.CODE]
    assert (out['needs'], out['field']) == ('rejected', 'code')


async def test_an_expired_code_is_followed_by_the_next_one(
    store_browser, harness_dirs
):
    with s.Site(s.pages(s.next_code(s.CODE))) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.codes() == [s.OLD_CODE, s.CODE]
    assert out['ok'] is True


async def test_two_refused_codes_are_the_end(store_browser, harness_dirs):
    with s.Site(s.pages(s.next_code('864209'))) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.codes() == [s.OLD_CODE, '864209']
    assert (out['needs'], out['field']) == ('rejected', 'code')


@pytest.mark.parametrize(
    ('password', 'needs'),
    [(s.PASSKEY, 'passkey'), (s.SLIDER, 'unknown')],
    ids=['passkey', 'slider'],
)
async def test_a_step_for_someone_else_is_handed_back(
    store_browser, harness_dirs, password, needs
):
    with s.Site(s.pages(password=password)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == []
    assert (out['ok'], out['needs']) == (False, needs)


@pytest.mark.parametrize(
    'page',
    [s.HOSTED_PASSKEY, s.PASSKEY_ONLY, s.SILENT_PASSKEY],
    ids=['popup', 'popup-no-password', 'no-popup'],
)
async def test_the_browsers_own_passkey_is_used_once(
    store_browser, harness_dirs, page
):
    with s.Site(s.pages(password=page)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('passkey', '1')]
    assert out['ok'] is True and out['steps'] == ['passkey']


@pytest.mark.parametrize(
    'accounts',
    [['demo@example.com'], ['other@example.com', 'demo@example.com']],
    ids=['one-account', 'the-account-on-the-page'],
)
async def test_the_account_is_picked_in_a_passkey_list(
    store_browser, harness_dirs, accounts
):
    with s.Site(s.pages(password=s.chooser(*accounts))) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('passkey', 'demo@example.com')], out
    assert out['ok'] is True


async def test_a_browser_that_stops_answering_still_gets_a_result(
    store_browser, harness_dirs
):
    silent = (
        "def click_at_xy(*_a, **_k):\n    raise TimeoutError('no answer')\n"
    )
    with s.Site(s.pages(password=s.PASSKEY_ONLY)) as site:
        out = await _sign_in(store_browser, harness_dirs, site, before=silent)
    assert site.submits == []
    assert (out['ok'], out['needs']) == (False, 'stuck')
    assert 'Already submitted: nothing' in out['reason']


async def test_this_browser_is_trusted_for_the_next_time(
    store_browser, harness_dirs
):
    with s.Site(s.pages(s.CODE_WITH_BOXES)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert out['ok'] is True and site.codes() == [s.CODE]
    assert site.boxes == ['opt1']


async def test_a_picture_code_is_not_taken_for_a_2fa_code(
    store_browser, harness_dirs
):
    page = (
        s.PICTURE_CODE
        + s.fill('[name=userName]', 'demo')
        + s.fill('#ap_password', s.PASSWORD)
    )
    with s.Site(s.pages(password=page)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == []
    assert out['needs'] == 'picture_code'


async def test_the_popup_is_pressed_on_a_hidden_page(
    store_browser, harness_dirs
):
    with s.Site(s.pages(password=s.PASSKEY_ONLY)) as site:
        out = await _sign_in(store_browser, harness_dirs, site, hidden=True)
    assert site.submits == [('passkey', '1')]
    assert out['ok'] is True


async def test_a_button_with_new_words_is_read_and_then_named(
    store_browser, harness_dirs
):
    with s.Site(s.pages(password=s.RENAMED_PASSKEY)) as site:
        first = await _sign_in(store_browser, harness_dirs, site)
        assert site.submits == []
        again = await _sign_in(
            store_browser, harness_dirs, site, button=s.RENAMED_BUTTON
        )
    assert first['needs'] == 'passkey'
    assert s.RENAMED_BUTTON in first['panel']
    assert 'SIGNIN_BUTTON' in first['reason']
    assert site.submits == [('passkey', '1')]
    assert again['ok'] is True and again['steps'] == ['passkey']
    assert 'was needed' in again['reason']


async def test_a_named_button_the_script_knows_by_now_is_dropped(
    store_browser, harness_dirs
):
    with s.Site(s.pages(password=s.PASSKEY_ONLY)) as site:
        out = await _sign_in(
            store_browser, harness_dirs, site, button=s.RENAMED_BUTTON
        )
    assert site.submits == [('passkey', '1')]
    assert out['ok'] is True
    assert 'was not needed' in out['reason']


async def test_a_passkey_window_outside_the_page_is_pressed(
    store_browser, harness_dirs, tmp_path
):
    """The press is a file Vibe Seller installs beside its helpers.

    This one answers like the vendor's window does. It gets the browser's
    process, so that it never touches the window of another store.
    """
    shutil.copy(_HELPERS, tmp_path / 'agent_helpers.py')
    (tmp_path / 'demo_passkey_window.py').write_text(
        'from browser_harness import helpers\n'
        'def press(pid):\n'
        '    helpers.js(\'fetch("/ap/passkey",{method:"POST",body:"passkey=\''
        '+str(pid)+\'"}).then(()=>location.href="/orders");return 1;\')\n'
        '    return True\n',
        encoding='utf-8',
    )
    dirs = harness_dirs[0], tmp_path
    with s.Site(s.pages(password=s.PASSKEY)) as site:
        out = await _sign_in(store_browser, dirs, site)
    [(step, pid)] = site.submits
    assert step == 'passkey'
    assert 'type=' not in ' '.join(psutil.Process(int(pid)).cmdline())
    assert out['ok'] is True and out['steps'] == ['passkey']


async def test_an_unclear_passkey_list_is_left_to_the_user(
    store_browser, harness_dirs
):
    page = s.chooser('a@example.com', 'b@example.com')
    with s.Site(s.pages(password=page)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == []
    assert out['needs'] == 'passkey'


async def test_a_filled_password_wins_over_the_passkey(
    store_browser, harness_dirs
):
    page = s.HOSTED_PASSKEY + s.fill('#ap_password', s.PASSWORD)
    with s.Site(s.pages(password=page)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert out['steps'] == ['password', 'code']


async def test_without_a_hosted_passkey_the_password_gets_its_chance(
    store_browser, harness_dirs
):
    page = s.PASSWORD_AFTER_PASSKEY
    with s.Site(s.pages(password=page)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert out['steps'] == ['password', 'code'] and out['ok'] is True


async def test_a_form_in_a_frame_of_another_site_is_not_signed_in(
    store_browser, harness_dirs
):
    """The page itself has no field and no word of a login in its address."""
    with s.Site({'/login': s.PASSWORD_PAGE}) as other:
        frame = other.url.replace('/home', '/login')
        page = f'<h1>Welcome</h1><iframe height=300 src="{frame}"></iframe>'
        with s.Site({'/home': page}) as site:
            out = await _sign_in(store_browser, harness_dirs, site)
    assert (out['ok'], out['needs']) == (False, 'unknown'), out


async def test_a_signed_in_page_is_left_alone(store_browser, harness_dirs):
    with s.Site({'/home': '<h1>Orders</h1>'}) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert out['ok'] is True and out['steps'] == []


async def test_a_password_field_alone_is_not_a_sign_in(
    store_browser, harness_dirs
):
    """Opening a settings page must not send the password filled there."""
    with s.Site({'/home': s.SETTING}) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == []
    assert (out['ok'], out['needs']) == (False, 'unknown'), out


@pytest.mark.parametrize(
    ('code', 'sent'),
    [
        (s.WIDE_CODE, [s.CODE]),
        (s.REPLACED_CODE, [s.CODE]),
        (s.NEXT_CODE_BY_DIGIT, [s.OLD_CODE, s.CODE]),
    ],
    ids=['field-wider-than-code', 'replaced-before-enter', 'next-by-digit'],
)
async def test_only_a_settled_code_is_sent(
    store_browser, harness_dirs, code, sent
):
    with s.Site(s.pages(code)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.codes() == sent, out
    assert out['ok'] is True


async def test_a_login_sent_by_a_script_is_not_sent_twice(
    store_browser, harness_dirs
):
    pages = {**s.pages(password=s.SLOW_CALL)}
    with s.Site(pages) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert site.submits == [('password', s.PASSWORD)], out
    assert out['ok'] is True


async def test_of_two_trust_boxes_none_is_ticked(store_browser, harness_dirs):
    with s.Site(s.pages(s.TWO_TRUST_BOXES)) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert out['ok'] is True and site.boxes == []


@pytest.mark.parametrize(
    'pages',
    [
        {'/home': '/start', '/start': s.ACCOUNT_FIRST},
        {'/home': '/oauth2/authorize', '/oauth2/authorize': s.ACCOUNT_FIRST},
        {
            '/home': '<h1>Hi</h1><iframe height=300 src=/form></iframe>',
            '/form': s.PASSWORD_PAGE,
        },
    ],
    ids=['account-first', 'oauth', 'form-in-a-plain-frame'],
)
async def test_an_open_sign_in_is_not_reported_as_done(
    store_browser, harness_dirs, pages
):
    with s.Site(pages) as site:
        out = await _sign_in(store_browser, harness_dirs, site)
    assert out['ok'] is False and site.submits == [], out


async def test_another_account_in_a_passkey_list_is_not_used(
    store_browser, harness_dirs
):
    """Also when it is the only one, or its name contains ours."""
    for accounts in (['other@example.com'], ['demo@example.co', 'a@b.co']):
        page = s.chooser(*accounts)
        with s.Site(s.pages(password=page)) as site:
            out = await _sign_in(store_browser, harness_dirs, site)
        assert site.submits == [], accounts
        assert out['needs'] == 'passkey'


async def test_a_named_button_is_pressed_only_where_the_browser_draws(
    store_browser, harness_dirs
):
    with s.Site(s.pages(password=s.OWN_BUTTON)) as site:
        out = await _sign_in(
            store_browser, harness_dirs, site, button=s.RENAMED_BUTTON
        )
    assert site.submits == [], out
    assert out['needs'] == 'passkey'
