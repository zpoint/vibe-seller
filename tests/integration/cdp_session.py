"""A minimal CDP client for the mux-proxy integration tests.

It does what a driver of the proxy does and no more: open a websocket as
one client id, create its own tab, attach to it, navigate it and run
script in it. No browser library is involved, so the tests exercise the
proxy's routing and nothing a client library adds on top.
"""

import asyncio
from dataclasses import dataclass
import itertools
import json

import websockets

_TIMEOUT = 15


@dataclass(frozen=True)
class PageTarget:
    target_id: str


class Page:
    def __init__(self, session: 'CdpSession', target_id: str, session_id: str):
        self._session = session
        self.target_id = target_id
        self._session_id = session_id

    async def goto(self, url: str) -> None:
        await self._session.send(
            'Page.navigate', {'url': url}, session_id=self._session_id
        )
        deadline = asyncio.get_running_loop().time() + _TIMEOUT
        while asyncio.get_running_loop().time() < deadline:
            if await self.evaluate('() => document.readyState') == 'complete':
                return
            await asyncio.sleep(0.05)
        raise TimeoutError(f'{url} did not finish loading')

    async def evaluate(self, function: str):
        """Run an arrow-function source and return its value."""
        result = await self._session.send(
            'Runtime.evaluate',
            {
                'expression': f'({function})()',
                'returnByValue': True,
                'awaitPromise': True,
            },
            session_id=self._session_id,
        )
        if 'exceptionDetails' in result:
            raise RuntimeError(result['exceptionDetails'])
        return result['result'].get('value')


class CdpSession:
    """One client of the proxy, driving one tab of its own."""

    def __init__(self, cdp_url: str):
        self._url = cdp_url
        self._ws = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self._page: Page | None = None

    async def start(self) -> None:
        self._ws = await websockets.connect(
            self._url, max_size=50 * 1024 * 1024, proxy=None
        )
        self._reader = asyncio.create_task(self._read())
        created = await self.send('Target.createTarget', {'url': 'about:blank'})
        target_id = created['targetId']
        attached = await self.send(
            'Target.attachToTarget', {'targetId': target_id, 'flatten': True}
        )
        session_id = attached['sessionId']
        for domain in ('Page', 'Runtime'):
            await self.send(f'{domain}.enable', session_id=session_id)
        self._page = Page(self, target_id, session_id)

    async def get_current_page(self) -> Page:
        assert self._page is not None, 'start() first'
        return self._page

    async def get_page_targets(self) -> list[PageTarget]:
        """The page targets the proxy shows this client."""
        result = await self.send('Target.getTargets')
        return [
            PageTarget(info['targetId'])
            for info in result['targetInfos']
            if info.get('type') == 'page'
        ]

    async def send(
        self,
        method: str,
        params: dict | None = None,
        session_id: str | None = None,
    ) -> dict:
        assert self._ws is not None
        msg_id = next(self._ids)
        message: dict = {'id': msg_id, 'method': method}
        if params:
            message['params'] = params
        if session_id:
            message['sessionId'] = session_id
        future = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = future
        await self._ws.send(json.dumps(message))
        return await asyncio.wait_for(future, timeout=_TIMEOUT)

    async def kill(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
        if self._ws is not None:
            await self._ws.close()

    async def _read(self) -> None:
        assert self._ws is not None
        async for raw in self._ws:
            message = json.loads(raw)
            future = self._pending.pop(message.get('id'), None)
            if future is None or future.done():
                continue
            if 'error' in message:
                future.set_exception(RuntimeError(message['error']))
            else:
                future.set_result(message.get('result', {}))
