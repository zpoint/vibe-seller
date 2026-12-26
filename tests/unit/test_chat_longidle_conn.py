"""A bot that sat idle for hours still works: dropped sockets, half-open
connections and expired tokens are recovered, and messages and pushed
results arrive after the recovery.

Each platform adapter is driven against its own stand-in over the real
wire protocol. A local TCP proxy in front of the stand-in freezes all
bytes (neither side closed) to make the half-open case, and the
stand-ins expire the tokens they issue. WebSocket ping timings are
shortened by the ``fast_pings`` fixture: the same ping/pong path the
adapter uses with its defaults (websockets' 20 s / 20 s).
"""

import asyncio
import socket
import threading
import time

import pytest
import websockets

from app import config
from app.chat_channels import dingtalk, feishu, slack, wecom
from app.chat_channels.base import ChannelRefused
from tests.e2e import (
    chat_standin_dingtalk as ding_si,
    chat_standin_feishu as fei_si,
    chat_standin_slack as sla_si,
    chat_standin_wecom as we_si,
)

pytestmark = pytest.mark.unit

HEARD_TIMEOUT = 8.0


class FreezingProxy:
    """A local TCP relay that can stop forwarding bytes, both ways,
    without closing either socket — a half-open connection."""

    def __init__(self, host: str, port: int):
        self._target = (host, port)
        self._frozen = threading.Event()
        self._stop = threading.Event()
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(('127.0.0.1', 0))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self._open: list[socket.socket] = []
        self._thread = threading.Thread(target=self._accept, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def freeze(self) -> None:
        self._frozen.set()

    def thaw(self) -> None:
        self._frozen.clear()

    def stop(self) -> None:
        self._stop.set()
        self._frozen.set()
        for item in list(self._open):
            try:
                item.close()
            except OSError:
                pass
        try:
            self._sock.close()
        except OSError:
            pass

    def _accept(self) -> None:
        self._sock.settimeout(0.1)
        while not self._stop.is_set():
            try:
                client, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                upstream = socket.create_connection(self._target, timeout=5)
            except OSError:
                client.close()
                continue
            self._open += [client, upstream]
            for src, dst in ((client, upstream), (upstream, client)):
                threading.Thread(
                    target=self._pump, args=(src, dst), daemon=True
                ).start()

    def _pump(self, src: socket.socket, dst: socket.socket) -> None:
        src.settimeout(0.05)
        while not self._stop.is_set():
            if self._frozen.is_set():
                time.sleep(0.02)
                continue
            try:
                data = src.recv(65536)
            except TimeoutError:
                continue
            except OSError:
                break
            if not data:
                break
            try:
                dst.sendall(data)
            except OSError:
                break
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


@pytest.fixture
def fast_pings(monkeypatch):
    """The adapters' websockets.connect with short ping timings."""
    real = websockets.connect

    def connect(url, *args, **kwargs):
        kwargs.setdefault('ping_interval', 0.15)
        kwargs.setdefault('ping_timeout', 0.15)
        kwargs.setdefault('close_timeout', 0.2)
        kwargs.setdefault('open_timeout', 1.0)
        return real(url, *args, **kwargs)

    monkeypatch.setattr(websockets, 'connect', connect)


class Platform:
    """One stand-in + adapter factory with the small differences used
    by the long-idle scenarios."""

    name: str
    platform: str

    def __init__(self, monkeypatch):
        monkeypatch.setattr(config, 'DEMO_MODE', True)
        self.monkeypatch = monkeypatch
        self.proxy: FreezingProxy | None = None

    # Subclasses: server class/start, adapter factory, chat id, say.
    def route(self, proxy: FreezingProxy | None) -> None:
        raise NotImplementedError

    def adapter(self):
        raise NotImplementedError

    def say(self, text: str) -> None:
        raise NotImplementedError

    @property
    def chat(self) -> str:
        raise NotImplementedError

    @property
    def connections(self) -> int:
        raise NotImplementedError

    def expire_token(self) -> None:
        raise NotImplementedError

    def drop(self) -> None:
        raise NotImplementedError

    def texts(self) -> list[str]:
        raise NotImplementedError

    def start(self, proxy: bool = False) -> None:
        self.server = self._make()
        self.server.start()
        if proxy:
            host, port = self._address()
            self.proxy = FreezingProxy(host, port)
            self.proxy.start()
        self.route(self.proxy)

    def stop(self) -> None:
        if self.proxy:
            self.proxy.stop()
        self.server.stop()


class WeCom(Platform):
    name = 'wecom'

    def _make(self):
        return we_si.WeComStandIn()

    def _address(self):
        return '127.0.0.1', self.server._port

    def route(self, proxy):
        url = f'ws://127.0.0.1:{proxy.port}' if proxy else self.server.url
        self.monkeypatch.setenv('VIBE_WECOM_API_URL', url)

    def adapter(self):
        return wecom.WeComAdapter(dict(self.server.credentials))

    def say(self, text):
        self.server.deliver('acme-user', text=text)

    @property
    def chat(self):
        return 'acme-user'

    @property
    def connections(self):
        return self.server.subscriptions

    def expire_token(self):
        # No token in the long-connection flow: the credential itself is
        # refused when a wrong secret subscribes.
        pass

    def drop(self):
        self.server.drop()

    def texts(self):
        return self.server.texts(self.chat)


class Slack(Platform):
    name = 'slack'

    def _make(self):
        return sla_si.SlackStandIn()

    def _address(self):
        return '127.0.0.1', self.server._port

    def route(self, proxy):
        origin = (
            f'http://127.0.0.1:{proxy.port}' if proxy else self.server._origin
        )
        self.server.public_origin = origin if proxy else ''
        self.monkeypatch.setenv('VIBE_SLACK_API_URL', f'{origin}/api')

    def adapter(self):
        return slack.SlackAdapter(dict(self.server.credentials))

    def say(self, text):
        self.server.deliver('acme-user', text=text)

    @property
    def chat(self):
        return f'{sla_si.DM_PREFIX}acme-user'

    @property
    def connections(self):
        return self.server.connections

    def expire_token(self):
        self.server.expire_bot_token()

    def drop(self):
        self.server.drop()

    def texts(self):
        return self.server.texts('acme-user')


class Feishu(Platform):
    name = 'feishu'

    def _make(self):
        return fei_si.FeishuStandIn()

    def _address(self):
        port = int(self.server.url.rsplit(':', 1)[1])
        return '127.0.0.1', port

    def route(self, proxy):
        url = f'http://127.0.0.1:{proxy.port}' if proxy else self.server.url
        self.server.public_url = url if proxy else ''
        self.monkeypatch.setenv('VIBE_FEISHU_API_URL', url)

    def adapter(self):
        return feishu.FeishuAdapter(dict(self.server.credentials))

    def say(self, text):
        self.server.say(text)

    @property
    def chat(self):
        return fei_si.USER

    @property
    def connections(self):
        return self.server.connections

    def expire_token(self):
        self.server.rotate_token()

    def drop(self):
        self.server.drop()

    def texts(self):
        return self.server.shown(self.chat)


class DingTalk(Platform):
    name = 'dingtalk'

    def _make(self):
        return ding_si.DingTalkStandIn()

    def _address(self):
        return '127.0.0.1', self.server._ws_port

    def route(self, proxy):
        # DingTalk's HTTP API and its stream listen on two ports: the
        # HTTP API stays direct and only the stream crosses the proxy.
        self.server.public_ws_url = (
            f'ws://127.0.0.1:{proxy.port}' if proxy else ''
        )
        self.monkeypatch.setenv('VIBE_DINGTALK_API_URL', self.server.url)

    def adapter(self):
        return dingtalk.DingTalkAdapter(dict(self.server.credentials))

    def say(self, text):
        self.server.deliver('acme-user', text=text)

    @property
    def chat(self):
        return 'acme-user'

    @property
    def connections(self):
        return self.server.connections

    def expire_token(self):
        self.server.expire_tokens()

    def drop(self):
        self.server.drop()

    def texts(self):
        return self.server.texts(self.chat)


PLATFORM_CLASSES = [WeCom, Feishu, DingTalk, Slack]


@pytest.fixture(params=PLATFORM_CLASSES, ids=lambda c: c.name)
def platform(request, monkeypatch):
    item = request.param(monkeypatch)
    item.start()
    try:
        yield item
    finally:
        item.stop()


class Bot:
    """One adapter run and the messages it heard."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.ready = asyncio.Event()
        self.task: asyncio.Task | None = None

    async def __aenter__(self):
        await self.connect()
        return self

    async def connect(self) -> None:
        self.ready.clear()
        self.task = asyncio.create_task(
            self.adapter.run(self.ready.set, self.inbox.put)
        )
        await asyncio.wait_for(self.ready.wait(), HEARD_TIMEOUT)

    async def close(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def __aexit__(self, *exc):
        await self.close()

    async def heard(self, timeout: float = HEARD_TIMEOUT):
        return await asyncio.wait_for(self.inbox.get(), timeout)

    async def connection_ended(self, timeout: float = 6.0) -> None:
        """Wait for run() to return or raise: the drop was detected."""
        done, _ = await asyncio.wait({self.task}, timeout=timeout)
        assert done, 'the adapter did not notice the broken connection'
        if not self.task.cancelled():
            self.task.exception()  # consume


async def _until(predicate, timeout: float = HEARD_TIMEOUT):
    deadline = time.monotonic() + timeout
    while not (value := predicate()):
        assert time.monotonic() < deadline, 'condition not reached'
        await asyncio.sleep(0.02)
    return value


async def _push_and_check(platform: Platform, bot: Bot, text: str) -> None:
    """An inbound message is heard, a server push (a task result) and a
    reply both reach the chat."""
    await asyncio.to_thread(platform.say, text)
    message = await bot.heard()
    assert message.text == text
    await bot.adapter.reply(message, f're: {text}', final=True)
    await bot.adapter.send(platform.chat, message.is_group, f'pushed: {text}')
    await _until(lambda: f're: {text}' in platform.texts())
    await _until(lambda: f'pushed: {text}' in platform.texts())


async def test_a_dropped_socket_reconnects_and_both_messages_arrive(platform):
    """(a) The platform closes the socket: run() returns, a new run()
    connects, and an inbound message, the reply and a pushed task result
    all arrive."""
    bot = Bot(platform.adapter())
    async with bot:
        await _push_and_check(platform, bot, 'before the drop')
        before = platform.connections
        await asyncio.to_thread(platform.drop)
        await bot.connection_ended()
    # Same adapter instance, as the manager's reconnect loop reuses it.
    await bot.connect()
    async with bot:
        await _until(lambda: platform.connections > before)
        await _push_and_check(platform, bot, 'after the drop')


async def test_a_half_open_connection_is_detected_through_a_freeze(
    platform, fast_pings
):
    """(b) The path goes silent without a close (a proxy freezing bytes,
    so no pong returns): websockets' ping timeout ends the run; after
    the path recovers a new run() works and messages arrive."""
    platform.stop()
    platform.start(proxy=True)
    assert platform.proxy is not None
    bot = Bot(platform.adapter())
    async with bot:
        await _push_and_check(platform, bot, 'before the freeze')
        before = platform.connections
        platform.proxy.freeze()
        await bot.connection_ended()
    platform.proxy.thaw()
    await bot.connect()
    async with bot:
        await _until(lambda: platform.connections > before)
        await _push_and_check(platform, bot, 'after the freeze')


async def test_an_expired_token_recovers_without_stopping_the_bot(
    platform, monkeypatch
):
    """(c) The token the adapter cached is no longer accepted (expired
    while the machine slept or rotated by the platform): the next reply
    and push still arrive, and a reconnect still identifies the bot."""
    if isinstance(platform, Slack):
        await _slack_revoked_token(platform)
        return
    bot = Bot(platform.adapter())
    async with bot:
        await _push_and_check(platform, bot, 'prime')
        await asyncio.to_thread(platform.expire_token)
        if isinstance(platform, WeCom):
            # No token: a wrong credential stops for good and is reported.
            wrong = wecom.WeComAdapter({
                **platform.server.credentials,
                'secret': 'wrong',
            })
            with pytest.raises(ChannelRefused) as refused:
                await wrong.run(lambda: None, asyncio.Queue().put)
            assert refused.value.code == 'bad_credentials'
            return
        await _push_and_check(platform, bot, 'after expiry')
        # A reconnect (new process after sleep) identifies with a fresh
        # token even though the cached one is refused.
        await asyncio.to_thread(platform.drop)
        await bot.connection_ended()
        await asyncio.to_thread(platform.expire_token)
    await bot.connect()
    async with bot:
        await _push_and_check(platform, bot, 'after reconnect')


async def _slack_revoked_token(platform: Slack):
    """Slack tokens do not expire by themselves; a rotated/revoked token
    fails every call. The socket is dropped so reconnect refuses it for
    good (the channel stops and Settings says why); a valid token saved
    again connects."""
    bot = Bot(platform.adapter())
    async with bot:
        await _push_and_check(platform, bot, 'prime')
        await asyncio.to_thread(platform.expire_token)
        await asyncio.to_thread(platform.say, 'needs a reply')
        message = await bot.heard()
        with pytest.raises(slack.SlackError):
            await bot.adapter.reply(message, 'cannot', final=True)
        await bot.connection_ended()
    with pytest.raises(ChannelRefused) as refused:
        await platform.adapter().run(lambda: None, asyncio.Queue().put)
    assert refused.value.code == 'bad_credentials'
    await asyncio.to_thread(platform.server.restore_tokens)
    async with Bot(platform.adapter()) as fresh:
        await _push_and_check(platform, fresh, 'token replaced')


async def test_the_wecom_heartbeat_ping_runs_while_the_connection_is_quiet(
    monkeypatch,
):
    """WeCom closes a long connection that sends no heartbeat: the
    adapter's 30 s ``ping`` keeps it alive."""
    monkeypatch.setattr(wecom, 'HEARTBEAT_SECONDS', 0.05)
    case = WeCom(monkeypatch)
    case.start()
    try:
        bot = Bot(case.adapter())
        async with bot:
            await _push_and_check(case, bot, 'with heartbeat')
            await _until(lambda: case.server.pings >= 2, timeout=2.0)
    finally:
        case.stop()
