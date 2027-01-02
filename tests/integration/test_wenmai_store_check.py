"""稳卖's store-entry page in a real Chromium.

The page checks the store's network before 打开店铺 works. The stand-in
below copies the live page's buttons, their order and their states
(client kernel 146, macOS): a failed check puts 重新检测 and 智能修复
before 打开店铺, and 智能修复 moves the store to another network line.
"""

import asyncio
from types import SimpleNamespace

from aiohttp import web
from playwright.async_api import async_playwright
import pytest

from app.browser.adapters import wenmai_cdp
from app.browser.inject.client import OpenedStore
from app.browser.inject.errors import StoreUnavailable
from tests.integration.conftest import _free_port

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

# ``checks``: whether the 1st, 2nd, … network check passes; null never ends.
_PAGE = """<!doctype html><meta charset=utf-8><body><script>
const checks=@CHECKS@;window.did=[];
function draw(state){
  const failed=state==='检测失败';
  document.body.innerHTML='<h3>'+state+'</h3>'+(failed
    ?'<button type=button class=btn-default>重新检测</button>'
     +'<button type=button class=btn-primary>智能修复</button>':'')
    +'<section><span>demo-store</span><button class=btn-primary'
    +(state==='检测成功'?'':' disabled')+'>打开店铺</button></section>';
  document.querySelectorAll('button').forEach(b=>b.onclick=()=>{
    window.did.push(b.textContent);
    if(b.textContent==='重新检测')check();
    if(b.textContent==='打开店铺')window.open('@STORE@');
  });
}
function check(){
  draw('检测中…');
  const ok=checks.length>1?checks.shift():checks[0];
  if(ok!==null)setTimeout(()=>draw(ok?'检测成功':'检测失败'),200);
}
check();
</script>"""


async def _enter(tmp_path, checks):
    """Run click_open_store on the page; (error, buttons pressed, store)."""
    free_port = _free_port()
    app = web.Application()

    async def store(_request):
        return web.Response(text='store')

    app.router.add_get('/', store)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 0).start()
    store_url = f'http://127.0.0.1:{runner.addresses[0][1]}/'
    folder = tmp_path / 'middlePage'
    folder.mkdir()
    page_file = folder / 'index.html'
    page_file.write_text(
        _PAGE.replace('@CHECKS@', checks).replace('@STORE@', store_url),
        encoding='utf-8',
    )
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                args=[f'--remote-debugging-port={free_port}']
            )
            page = await browser.new_page()
            await page.goto(page_file.as_uri())
            error = None
            try:
                await asyncio.wait_for(
                    wenmai_cdp.click_open_store(
                        OpenedStore('127.0.0.1', free_port)
                    ),
                    20,
                )
            except StoreUnavailable as e:
                error = e
            did = await page.evaluate('window.did')
            opened = any(
                p.url == store_url
                for context in browser.contexts
                for p in context.pages
            )
            await browser.close()
    finally:
        await runner.cleanup()
    return error, did, opened


async def test_a_passed_check_opens_the_store(tmp_path):
    error, did, opened = await _enter(tmp_path, '[true]')
    assert error is None
    assert did == ['打开店铺']
    assert opened


async def test_a_line_that_comes_up_late_is_checked_again(tmp_path):
    error, did, opened = await _enter(tmp_path, '[false,true]')
    assert error is None
    assert did == ['重新检测', '打开店铺']
    assert opened


async def test_a_failed_check_is_said_and_the_line_is_never_changed(
    tmp_path,
):
    error, did, opened = await _enter(tmp_path, '[false]')
    assert error is not None and error.code == 'STORE_UNAVAILABLE'
    assert '网络检测没有通过' in str(error)
    assert did == ['重新检测']  # one more check, and never 智能修复
    assert not opened


@pytest.fixture
def quick_polls(monkeypatch):
    """The click loop's own 2 s pauses, shortened; nothing else."""
    monkeypatch.setattr(
        wenmai_cdp,
        'asyncio',
        SimpleNamespace(
            sleep=lambda _s: asyncio.sleep(0.3), wait_for=asyncio.wait_for
        ),
    )


async def test_a_press_that_did_not_land_is_not_the_second_check(
    tmp_path, quick_polls, monkeypatch
):
    real, lost = wenmai_cdp.cdp_eval, []

    async def first_press_is_lost(target, js):
        if js == wenmai_cdp.RECHECK_JS and not lost:
            lost.append(js)
            return 'EVALFAIL'
        return await real(target, js)

    monkeypatch.setattr(wenmai_cdp, 'cdp_eval', first_press_is_lost)
    error, did, opened = await _enter(tmp_path, '[false,true]')
    assert lost and error is None
    assert did == ['重新检测', '打开店铺']
    assert opened


@pytest.mark.parametrize('checks', ['[null]', '[false,null]'])
async def test_a_check_that_never_ends_is_not_a_dead_browser(
    tmp_path, quick_polls, checks
):
    error, did, opened = await _enter(tmp_path, checks)
    assert error is not None and error.code == 'STORE_UNAVAILABLE'
    assert '一直没有完成' in str(error)
    assert '打开店铺' not in did and '智能修复' not in did
    assert not opened
