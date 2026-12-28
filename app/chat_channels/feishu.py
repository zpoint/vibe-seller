"""Feishu (飞书) bot of a self-built app, over its long connection.

Events arrive on a websocket the server opens (no public address):
``POST /callback/ws/endpoint`` returns its URL, the frames are
:mod:`app.chat_channels.feishu_frame`, and every event must be
acknowledged within 3 seconds. Everything outbound is the ordinary
OpenAPI with a ``tenant_access_token``. Feishu delivers each event to
ONE of an app's connections, picked at random — a second subscriber
takes a share of the messages instead of evicting the first.

Docs: open.feishu.cn/document/server-docs/im-v1/message/events/receive
"""

import asyncio
from collections import OrderedDict
from dataclasses import replace
import json
import logging
from pathlib import PurePath
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import httpx
import websockets

from app.chat_channels import feishu_frame
from app.chat_channels.base import (
    SEND_PERMISSION_DENIED,
    Attachment,
    Card,
    ChannelRefused,
    ChatAdapter,
    CredentialField,
    Inbound,
    OnMessage,
    OnReady,
    Pick,
    SendRefused,
)
from app.chat_channels.endpoints import (
    api_url,
    fetch,
    is_loopback,
    ws_proxy,
)
from app.chat_channels.texts import Line
from app.chat_channels.wecom import split_text
from app.update_check import release_client

logger = logging.getLogger(__name__)

API_URL = 'https://open.feishu.cn'
#: A card body may not pass 30 KB; this leaves room for escaping.
MAX_BYTES = 8000
#: The card's own words.
_HINT = Line('点按钮，或直接回复文字', 'Tap a button, or just reply')
#: Platform limits on one outbound file and one inbound one.
MAX_UPLOAD_BYTES = 30 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
HTTP_TIMEOUT_SECONDS = 60
# Endpoint errors that pass by themselves; any other one will not.
_RETRY_CODES = {1, 1000040343}
_TOO_MANY_CONNECTIONS = 1000040350
#: Error codes that mean the cached tenant token is no longer accepted
#: (expired, revoked, malformed): get a fresh one and retry once.
_TOKEN_CODES = {99991661, 99991663, 99991665, 99991671, 20013}
#: Failed to obtain a tenant token: the app id / secret themselves.
_TOKEN_REFUSED = {10003, 10012, 10013, 10014}
#: Outgoing calls refused because the app lacks a send permission/scope
#: (``99991672`` is the real "Access denied. One of the following scopes
#: is required: [im:message:send_as_bot]" reply).
_SEND_PERMISSION_CODES = {99991672, 99991679, 230027}
_SEND_PERMISSION_TEXT = (
    'access denied',
    'scope is required',
    'scopes is required',
    'lack of necessary permissions',
    'permission denied',
    'no permission',
)
_REMEMBERED = 1000
_FILE_TYPES = {
    '.pdf': 'pdf',
    '.doc': 'doc',
    '.docx': 'doc',
    '.xls': 'xls',
    '.xlsx': 'xls',
    '.ppt': 'ppt',
    '.pptx': 'ppt',
}


class FeishuError(Exception):
    """An OpenAPI call Feishu answered with a non-zero code."""

    def __init__(self, code: int | None, msg: str, status: int):
        super().__init__(f'Feishu {code} (HTTP {status}): {msg}')
        self.code = code
        self.status = status


def _loopback_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False)  # bare-client-ok: loopback


def _markdown(text: str) -> dict:
    # '<' would open a tag: agent text must not be able to @ anyone.
    return {'tag': 'markdown', 'content': text.replace('<', '&#60;')}


def card(text: str, *extra: dict, title: str = '') -> str:
    """The ``content`` of an updatable markdown card."""
    value = {
        'schema': '2.0',
        'config': {'update_multi': True},
        'body': {'elements': [_markdown(text), *extra]},
    }
    if title:
        value['header'] = {'title': {'tag': 'plain_text', 'content': title}}
    return json.dumps(value, ensure_ascii=False)


def question_card(question: Card, is_group: bool) -> str:
    """A question with one callback button per choice."""
    buttons = [
        {
            'tag': 'button',
            'type': 'default',
            'width': 'fill',
            'text': {'tag': 'plain_text', 'content': label},
            # Comes back with the click; a callback does not say what
            # kind of chat it was made in.
            'behaviors': [
                {
                    'type': 'callback',
                    'value': {
                        'card': question.id,
                        'choice': index,
                        'group': is_group,
                    },
                }
            ],
        }
        for index, label in enumerate(question.buttons)
    ]
    return card(
        question.text,
        *buttons,
        _markdown(_HINT.of(question.language)),
        title=question.title,
    )


def parse_click(body: dict) -> Inbound | None:
    """A ``card.action.trigger`` callback for one of our buttons."""
    event = body.get('event', {})
    value = event.get('action', {}).get('value') or {}
    sender = event.get('operator', {}).get('open_id')
    context = event.get('context', {})
    click = body.get('header', {}).get('event_id')
    if not (sender and click and isinstance(value.get('choice'), int)):
        return None
    return Inbound(
        message_id=click,
        sender_id=sender,
        chat_id=context.get('open_chat_id', ''),
        is_group=bool(value.get('group')),
        text='',
        reply_to=context.get('open_message_id', ''),
        picked=Pick(str(value.get('card', '')), value['choice']),
    )


def _attachment(message_id: str, key: str, kind: str, name: str) -> Attachment:
    return Attachment(name, json.dumps([message_id, key, kind]))


def read_content(
    message_id: str, msg_type: str, raw: str
) -> tuple[str, list[Attachment]]:
    """The text and files in one message's ``content`` JSON."""
    content = json.loads(raw or '{}')
    if msg_type == 'text':
        return content.get('text', ''), []
    if msg_type == 'file':
        name = content.get('file_name') or 'file'
        return '', [_attachment(message_id, content['file_key'], 'file', name)]
    if msg_type == 'media':
        name = content.get('file_name') or 'video.mp4'
        return '', [_attachment(message_id, content['file_key'], 'file', name)]
    if msg_type == 'image':
        return '', [
            _attachment(message_id, content['image_key'], 'image', 'image.png')
        ]
    if msg_type != 'post':
        return '', []
    lines, files = [content.get('title', '')], []
    for row in content.get('content', []):
        parts = []
        for node in row:
            tag = node.get('tag')
            if tag in ('text', 'code_block', 'md'):
                parts.append(node.get('text', ''))
            elif tag == 'a':
                parts.append(f'{node.get("text", "")} {node.get("href", "")}')
            elif tag == 'at':
                # A mention placeholder, resolved like a text message's.
                parts.append(f'{node.get("user_id", "")} ')
            elif tag == 'img':
                files.append(
                    _attachment(
                        message_id, node['image_key'], 'image', 'image.png'
                    )
                )
            elif tag == 'media':
                files.append(
                    _attachment(
                        message_id, node['file_key'], 'file', 'video.mp4'
                    )
                )
        lines.append(''.join(parts))
    return '\n'.join(line for line in lines if line), files


def parse_event(event: dict, bot_open_id: str) -> Inbound | None:
    """An ``im.message.receive_v1`` event addressed to the bot, or None."""
    message = event.get('message', {})
    sender = event.get('sender', {})
    sender_id = sender.get('sender_id', {}).get('open_id')
    if sender.get('sender_type') != 'user' or not sender_id:
        return None
    is_group = message.get('chat_type') == 'group'
    mentions = message.get('mentions') or []
    mine = {
        m['key']
        for m in mentions
        if m.get('id', {}).get('open_id') == bot_open_id
    }
    # An app allowed to read every group message gets them all.
    if is_group and not mine:
        return None
    message_id = message.get('message_id', '')
    message_type = message.get('message_type', '')
    # Feishu's received audio content is only a file_key + duration: no
    # transcript, and turning it into text needs the speech_to_text:speech
    # scope and PCM conversion (a separate API). Keep the message so the
    # server can answer "send text" instead of ignoring it.
    voice = message_type == 'audio'
    text, files = read_content(
        message_id,
        message_type,
        message.get('content', ''),
    )
    # Longest first: '@_user_1' is a prefix of '@_user_10'.
    for m in sorted(mentions, key=lambda m: len(m['key']), reverse=True):
        name = '' if m['key'] in mine else f'@{m.get("name", "")}'
        text = text.replace(m['key'], name)
    text = text.strip()
    if not message_id or not (
        text or files or voice or message.get('parent_id')
    ):
        return None
    return Inbound(
        message_id=message_id,
        sender_id=sender_id,
        chat_id=message.get('chat_id', ''),
        is_group=is_group,
        text=text,
        reply_to=message_id,
        files=tuple(files),
        voice=voice,
        voice_unread=voice,
    )


class FeishuAdapter(ChatAdapter):
    platform = 'feishu'
    fields = (
        CredentialField('app_id', 'App ID'),
        CredentialField('app_secret', 'App Secret', secret=True),
    )
    # A card can be updated for 14 days after it was sent.
    reply_window = 13 * 24 * 60 * 60

    def __init__(self, credentials: dict[str, str]):
        super().__init__(credentials)
        self._http: httpx.AsyncClient | None = None
        self._token = ''
        self._token_until = 0.0
        self._bot_open_id = ''
        self._jobs: set[asyncio.Task] = set()
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._parts: OrderedDict[str, list[bytes | None]] = OrderedDict()
        #: Inbound message id -> the card that is answering it.
        self._cards: dict[str, str] = {}
        self._card_lock = asyncio.Lock()
        self._ping_seconds = 120

    # ── Network ──────────────────────────────────────────

    def _url(self, path: str) -> str:
        return api_url(self.platform, API_URL) + path

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            url = self._url('')
            if is_loopback(url):
                self._http = await asyncio.to_thread(_loopback_client)
            else:
                self._http = await release_client(url)
            self._http.timeout = httpx.Timeout(HTTP_TIMEOUT_SECONDS)
        return self._http

    async def _tenant_token(self, *, force: bool = False) -> str:
        # Wall clock: ``time.monotonic`` stops while the machine sleeps,
        # so after a long sleep it would still vouch for an expired token.
        if not force and time.time() < self._token_until:
            return self._token
        client = await self._client()
        response = await client.post(
            self._url('/open-apis/auth/v3/tenant_access_token/internal'),
            json=self._secret_body('app_id', 'app_secret'),
        )
        value = _checked(response)
        self._token = value['tenant_access_token']
        # Refreshed early: a new one is issued in the last 30 minutes.
        self._token_until = time.time() + value.get('expire', 0) - 600
        return self._token

    def _forget_token(self) -> None:
        self._token, self._token_until = '', 0.0

    def _secret_body(self, id_key: str, secret_key: str) -> dict:
        return {
            id_key: self.credentials['app_id'],
            secret_key: self.credentials['app_secret'],
        }

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        client = await self._client()
        for attempt in range(2):
            token = await self._tenant_token(force=attempt > 0)
            response = await client.request(
                method,
                self._url(path),
                headers={'Authorization': f'Bearer {token}'},
                **kwargs,
            )
            try:
                return _checked(response)
            except FeishuError as error:
                if attempt == 0 and _token_expired(error):
                    self._forget_token()
                    continue
                raise
        raise AssertionError('unreachable')

    async def _send_call(self, method: str, path: str, **kwargs) -> dict:
        """An outbound call: a missing send permission is a
        :class:`SendRefused` the settings row can show."""
        try:
            return await self._call(method, path, **kwargs)
        except FeishuError as error:
            if _is_send_permission(error):
                raise SendRefused(SEND_PERMISSION_DENIED, str(error)) from error
            raise

    # ── Connection ───────────────────────────────────────

    async def _endpoint(self) -> str:
        """The websocket URL for one connection."""
        client = await self._client()
        response = await client.post(
            self._url('/callback/ws/endpoint'),
            headers={'locale': 'zh'},
            json=self._secret_body('AppID', 'AppSecret'),
        )
        try:
            value = response.json()
        except ValueError:
            value = {}
        code = value.get('code')
        status = response.status_code
        # A 4xx with no code (not Feishu's JSON) stays refused too: the
        # same request will not pass later.
        refused = status >= 400 if code is None else code != 0
        if not _transient(status) and code not in _RETRY_CODES and refused:
            reason = (
                'connection_limit'
                if code == _TOO_MANY_CONNECTIONS
                else 'bad_credentials'
            )
            raise ChannelRefused(reason, f'{code}: {value.get("msg")}')
        if code != 0:
            raise ConnectionError(
                f'Feishu endpoint: HTTP {response.status_code}, code {code}'
            )
        data = value['data']
        self._configure(data.get('ClientConfig') or {})
        return data['URL']

    def _configure(self, settings: dict) -> None:
        self._ping_seconds = settings.get('PingInterval') or self._ping_seconds

    async def _identify(self) -> None:
        """Which mention is this bot (also proves the credentials)."""
        try:
            await self._tenant_token(force=True)
        except FeishuError as error:
            if _transient(error.status) and error.code not in _TOKEN_REFUSED:
                raise
            raise ChannelRefused('bad_credentials', str(error)) from error
        try:
            value = await self._call('GET', '/open-apis/bot/v3/info')
        except FeishuError as error:
            if _transient(error.status):
                raise
            reason = (
                'bad_credentials'
                if _token_expired(error)
                else ('bot_not_enabled')
            )
            raise ChannelRefused(reason, str(error)) from error
        self._bot_open_id = value.get('bot', {}).get('open_id', '')
        if not self._bot_open_id:
            raise ChannelRefused('bot_not_enabled')

    async def run(self, on_ready: OnReady, on_message: OnMessage) -> None:
        await self._close_http()  # the network may have changed since
        try:
            await self._hold(on_ready, on_message)
        finally:
            await self._close_http()

    async def _close_http(self) -> None:
        client, self._http = self._http, None
        if client is not None:
            await client.aclose()

    async def _hold(self, on_ready: OnReady, on_message: OnMessage) -> None:
        """One websocket connection."""
        await self._identify()
        url = await self._endpoint()
        service = int(parse_qs(urlsplit(url).query)['service_id'][0])
        try:
            async with websockets.connect(url, proxy=await ws_proxy(url)) as ws:
                on_ready()
                ping = asyncio.create_task(self._ping(ws, service))
                try:
                    async for raw in ws:
                        await self._receive(ws, raw, on_message)
                except websockets.ConnectionClosed:
                    return
                finally:
                    ping.cancel()
                    await asyncio.gather(ping, return_exceptions=True)
        except websockets.InvalidStatus as error:
            _refuse_handshake(error.response.headers)
            raise

    async def _ping(self, ws, service: int) -> None:
        frame = feishu_frame.Frame(service=service, headers={'type': 'ping'})
        while True:
            await ws.send(feishu_frame.encode(frame))
            await asyncio.sleep(self._ping_seconds)

    async def _receive(self, ws, raw: bytes, on_message: OnMessage) -> None:
        frame = feishu_frame.decode(raw)
        kind = frame.headers.get('type')
        if frame.method == feishu_frame.CONTROL:
            if kind == 'pong' and frame.payload:
                self._configure(json.loads(frame.payload))
            return
        payload = self._whole_payload(frame)
        if payload is None:
            return
        body = json.loads(payload) if kind in ('event', 'card') else {}
        event_type = body.get('header', {}).get('event_type')
        # Acknowledged first: a late ack makes Feishu send it again.
        ack = b'{"code":200}'
        if event_type == 'card.action.trigger':
            # A callback's answer: base64 of '{}', nothing to show yet.
            ack = b'{"code":200,"data":"e30="}'
        await ws.send(feishu_frame.encode(replace(frame, payload=ack)))
        if event_type == 'im.message.receive_v1':
            event = body.get('event', {})
            key = event.get('message', {}).get('message_id', '')
            work = self._deliver(event, on_message)
        elif event_type == 'card.action.trigger':
            clicked = parse_click(body)
            if clicked is None:
                return
            key, work = clicked.message_id, on_message(clicked)
        else:
            return
        if key in self._seen:
            work.close()
            return
        _remember(self._seen, key, None)
        # Never block the read loop on an answer.
        job = asyncio.create_task(work)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    def _whole_payload(self, frame: feishu_frame.Frame) -> bytes | None:
        """A large event arrives in ``sum`` pieces; None until whole."""
        total = int(frame.headers.get('sum') or 1)
        if total <= 1:
            return frame.payload
        key = frame.headers.get('message_id', '')
        parts = self._parts.get(key) or [None] * total
        parts[int(frame.headers.get('seq') or 0)] = frame.payload
        if any(part is None for part in parts):
            _remember(self._parts, key, parts)
            return None
        self._parts.pop(key, None)
        return b''.join(parts)

    async def _deliver(self, event: dict, on_message: OnMessage) -> None:
        message = parse_event(event, self._bot_open_id)
        if message is None:
            return
        parent = event.get('message', {}).get('parent_id')
        if parent and not message.files:
            message = await self._with_quoted(message, parent)
        if message.text or message.files or message.voice:
            await on_message(message)

    async def _with_quoted(self, message: Inbound, parent: str) -> Inbound:
        """*message* plus the files of the message it replies to.

        A file cannot carry an @, so in a group replying to it is how
        someone hands it to the bot.
        """
        try:
            value = await self._call(
                'GET', f'/open-apis/im/v1/messages/{parent}'
            )
            item = value['data']['items'][0]
            _, files = read_content(
                parent, item['msg_type'], item['body']['content']
            )
        except (FeishuError, httpx.HTTPError, LookupError, ValueError) as error:
            logger.warning('Feishu: quoted message not readable: %s', error)
            note = (
                '[The quoted message could not be read. If it held a file, '
                'the Feishu app lacks the permission to read group messages.]'
            )
            text = f'{message.text}\n{note}'.strip()
            return replace(message, text=text)
        return replace(message, files=tuple(files))

    # ── Outbound ─────────────────────────────────────────

    async def reply(self, message: Inbound, text: str, *, final: bool) -> None:
        first, *rest = split_text(text, MAX_BYTES)
        async with self._card_lock:
            try:
                await self._show(message, first)
            except (FeishuError, httpx.HTTPError) as error:
                if final:
                    raise
                # Progress is best effort (5 updates a second at most).
                logger.warning('Feishu: progress not shown: %s', error)
            if final:
                self._cards.pop(message.message_id, None)
        if final:
            for part in rest:
                await self._create(message.chat_id, 'interactive', card(part))

    async def _show(self, message: Inbound, text: str) -> None:
        shown = self._cards.get(message.message_id)
        if shown:
            await self._send_call(
                'PATCH',
                f'/open-apis/im/v1/messages/{shown}',
                json={'content': card(text)},
            )
            return
        value = await self._send_call(
            'POST',
            f'/open-apis/im/v1/messages/{message.reply_to}/reply',
            json={'msg_type': 'interactive', 'content': card(text)},
        )
        self._cards[message.message_id] = value['data']['message_id']

    async def _create(self, chat_id: str, msg_type: str, content: str) -> None:
        await self._send_call(
            'POST',
            '/open-apis/im/v1/messages',
            params={'receive_id_type': 'chat_id'},
            json={
                'receive_id': chat_id,
                'msg_type': msg_type,
                'content': content,
            },
        )

    async def send(self, chat_id: str, is_group: bool, text: str) -> None:
        for part in split_text(text, MAX_BYTES):
            await self._create(chat_id, 'interactive', card(part))

    async def send_question(
        self, chat_id: str, is_group: bool, card: Card
    ) -> bool:
        try:
            await self._create(
                chat_id, 'interactive', question_card(card, is_group)
            )
        except (FeishuError, httpx.HTTPError) as error:
            logger.warning('Feishu card not sent: %s', error)
            return False
        return True

    async def settle_question(
        self, message: Inbound, card: Card, note: str
    ) -> None:
        await self._send_call(
            'PATCH',
            f'/open-apis/im/v1/messages/{message.reply_to}',
            json={'content': _settled(card, note)},
        )

    async def download(self, attachment: Attachment) -> bytes:
        message_id, key, kind = json.loads(attachment.ref)
        url = self._url(
            f'/open-apis/im/v1/messages/{message_id}/resources/{key}'
            f'?type={kind}'
        )
        for attempt in range(2):
            token = await self._tenant_token(force=attempt > 0)
            try:
                data, _ = await fetch(
                    url,
                    max_bytes=MAX_DOWNLOAD_BYTES,
                    headers={'Authorization': f'Bearer {token}'},
                )
                return data
            except HTTPError as error:
                if attempt == 0 and error.code == 401:
                    self._forget_token()
                    continue
                raise
        raise AssertionError('unreachable')

    async def send_file(
        self, chat_id: str, is_group: bool, name: str, data: bytes
    ) -> None:
        if not data or len(data) > MAX_UPLOAD_BYTES:
            raise ValueError(
                f'Feishu takes files of 1 byte to 30 MB, not {len(data)} bytes'
            )
        value = await self._send_call(
            'POST',
            '/open-apis/im/v1/files',
            data={
                'file_type': _FILE_TYPES.get(
                    PurePath(name).suffix.lower(), 'stream'
                ),
                'file_name': name,
            },
            files={'file': (name, data)},
        )
        content = json.dumps({'file_key': value['data']['file_key']})
        await self._create(chat_id, 'file', content)


def _settled(question: Card, note: str) -> str:
    """The clicked card: the question and what was chosen, no buttons."""
    return card(question.text, _markdown(note), title=question.title)


def _transient(status: int) -> bool:
    """Server trouble or a rate limit: the same request may pass later."""
    return status >= 500 or status == 429


def _token_expired(error: FeishuError) -> bool:
    """The call failed because the cached tenant token is not accepted."""
    return error.status == 401 or error.code in _TOKEN_CODES


def _is_send_permission(error: FeishuError) -> bool:
    """Feishu refused an outgoing call for a missing send permission."""
    text = str(error).lower()
    return error.code in _SEND_PERMISSION_CODES or any(
        words in text for words in _SEND_PERMISSION_TEXT
    )


def _checked(response: httpx.Response) -> dict:
    try:
        value = response.json()
    except ValueError:
        value = {}
    if response.status_code != 200 or value.get('code') != 0:
        raise FeishuError(
            value.get('code'),
            value.get('msg') or response.reason_phrase,
            response.status_code,
        )
    return value


def _refuse_handshake(headers) -> None:
    """Raise when the websocket was refused for good."""
    status = headers.get('handshake-status')
    detail = headers.get('handshake-msg', '')
    if status == '403':
        raise ChannelRefused('bad_credentials', detail)
    if status == '514' and headers.get('handshake-autherrcode') == str(
        _TOO_MANY_CONNECTIONS
    ):
        raise ChannelRefused('connection_limit', detail)


def _remember(store: OrderedDict, key: str, value) -> None:
    store[key] = value
    while len(store) > _REMEMBERED:
        store.popitem(last=False)
