"""Live smoke test for the 飞跨 (Feikua) list / open / close flow.

Runs against the REAL client on Windows, WSL (driving Windows over
127.0.0.1) or macOS. NOT a CI test: it pins the coupling to the
client's local API and its store-check page. It reads the ``feikua``
section of the gitignored ``test.yaml`` and SKIPS without it:

    python tests/e2e/feikua_live_smoke.py            # first store
    python tests/e2e/feikua_live_smoke.py --store f0000000001

Scenarios: the client is found or started; signed in (Windows: by the
saved account when needed); list; unknown store; open → the check page
is passed and the store tab is in front; screenshot; open again while
open → closed and reopened; close.

Exit 0 ⇒ all passed; 1 ⇒ one failed.
"""

import argparse
import asyncio
import base64
from pathlib import Path
import sys
import time

import aiohttp
import yaml

from app.browser.adapters import feikua_cdp as cdp
from app.browser.adapters.feikua import FeikuaClient
from app.browser.inject.errors import InjectError, StoreNotFound
from app.browser.ziniao_utils import get_platform

_TEST_YAML = Path(__file__).resolve().parents[2] / 'test.yaml'
#: As long as the adapter itself waits before it opens a store again.
CLOSE_LIMIT_S = 10.0
_failed = []


def _record(name: str, passed: bool, detail: str = '') -> None:
    if not passed:
        _failed.append(name)
    mark = 'PASS' if passed else 'FAIL'
    print(f'  [{mark}] {name}' + (f' - {detail}' if detail else ''), flush=True)


async def _look(port: int) -> tuple[str, object, int]:
    """(first page's URL host, navigator.webdriver, screenshot bytes)."""
    async with aiohttp.ClientSession() as session:
        page = (await cdp.pages(session, '127.0.0.1', port))[0]
        async with session.ws_connect(
            page['webSocketDebuggerUrl'], max_msg_size=0
        ) as ws:
            tab = cdp.CdpSession(ws)
            # As the CDP proxy does for an agent (draw_while_hidden).
            await tab.call('Page.startScreencast', format='jpeg', quality=1)
            shot = await tab.call('Page.captureScreenshot')
            return (
                page['url'].split('/')[2],
                await tab.evaluate('navigator.webdriver'),
                len(base64.b64decode(shot['data'])),
            )


async def main(store: str) -> int:
    cfg = {}
    if _TEST_YAML.is_file():
        data = yaml.safe_load(_TEST_YAML.read_text(encoding='utf-8')) or {}
        cfg = data.get('feikua') or {}
    if not cfg:
        print('SKIP: no feikua section in test.yaml')
        return 0
    print('platform:', get_platform())
    client = FeikuaClient({f'feikua_{k}': v for k, v in cfg.items()})
    try:
        started = time.monotonic()
        await client.ensure_running()
        await client.ensure_logged_in()
        _record(
            'running and signed in',
            True,
            f'{time.monotonic() - started:.1f}s',
        )
        stores = await client.list_stores()
        _record('list', bool(stores), f'{len(stores)} store(s)')
        try:
            await client.open_store('f9999999999')
            _record('unknown store is refused', False)
        except StoreNotFound:
            _record('unknown store is refused', True)
        ref = store or (stores[0].ref if stores else '')
        if not ref:
            return 1
        for step in ('open', 'open while open'):
            started = time.monotonic()
            opened = await client.open_store(ref)
            try:
                await client.after_open(opened)
                host, webdriver, size = await _look(opened.cdp_port)
                _record(
                    step,
                    not webdriver and size > 5000,
                    f'{time.monotonic() - started:.1f}s port='
                    f'{opened.cdp_port} at {host} webdriver={webdriver} '
                    f'screenshot={size}B',
                )
            except (IndexError, *cdp.CDP_ERRORS) as e:
                _record(step, False, repr(e))
        await client.close_store(ref)
        started = time.monotonic()
        running = True
        while running and time.monotonic() - started < CLOSE_LIMIT_S:
            running = await client._is_running(ref)
            await asyncio.sleep(0.2)
        _record('close', not running, f'{time.monotonic() - started:.1f}s')
    except InjectError as e:
        _record(type(e).__name__, False, str(e)[:200])
    return 1 if _failed else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--store', default='')
    sys.exit(asyncio.run(main(parser.parse_args().store)))
