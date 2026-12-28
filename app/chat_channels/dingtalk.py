"""DingTalk (钉钉) app robot, Stream mode.

Protocol: open-dingtalk.github.io/developerpedia/docs/learn/stream/protocol
and the official SDK ``dingtalk-stream``. ``connections/open`` hands out a
one-use ticket for a websocket that pushes robot messages and card button
clicks; everything sent back goes over HTTPS. DingTalk spreads messages over every open connection
of an app, so a second install is never evicted — it just takes some.
"""

import asyncio
from collections import OrderedDict
import io
import json
import logging
from pathlib import PurePosixPath
import time
from urllib.parse import quote_plus
import uuid
import zipfile

import httpx
import websockets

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
from app.chat_channels.endpoints import api_url, fetch, is_loopback, ws_proxy
from app.chat_channels.wecom import split_text
from app.update_check import release_client

API_URL = 'https://api.dingtalk.com'
OAPI_URL = 'https://oapi.dingtalk.com'
ROBOT_TOPIC = '/v1.0/im/bot/messages/get'
CARD_TOPIC = '/v1.0/card/instances/callback'
#: DingTalk's own card template (the official SDK's), so nobody has to
#: build one: a text and buttons that call back over the stream.
CARD_TEMPLATE = '382e4302-551d-4880-bf29-a30acfab2e71.schema'
#: A card variable holds 1 KB (a CJK character is three bytes).
CARD_TEXT_CHARS = 300
#: Caption columns a button shows on a phone, with two buttons and with
#: more. Cautious: not measured on a real client yet.
CARD_WIDE_BUTTON = 12
CARD_NARROW_BUTTON = 8
#: Cards whose chat is remembered, so a click can be answered there.
_CARDS_KEPT = 500
#: Kept under both documented limits (5000 characters of markdown,
#: 15000 bytes of ``msgParam``).
MAX_BYTES = 5000
#: ``sampleFile`` accepts these only; anything else is sent zipped.
FILE_TYPES = frozenset({'xlsx', 'pdf', 'zip', 'rar', 'doc', 'docx'})
#: Platform limit on an uploaded file.
MAX_UPLOAD = 20 * 1024 * 1024
#: Ours: an inbound file is held in memory.
MAX_DOWNLOAD = 100 * 1024 * 1024
HTTP_TIMEOUT = 30

logger = logging.getLogger(__name__)


class DingTalkError(Exception):
    """A platform call failed. Never carries the URL (tokens in it)."""


def parse_message(data: dict) -> Inbound | None:
    """The message in a robot callback's ``data``, or None to ignore it."""
    msgtype = data.get('msgtype')
    content = data.get('content') or {}
    text, files = '', []
    voice = msgtype == 'audio'
    if msgtype == 'text':
        text = (data.get('text') or {}).get('content', '')
    elif msgtype == 'audio':
        # content.recognition carries the platform's speech recognition
        # text (open.dingtalk.com/document/orgapp/receive-message). An
        # empty recognition still reaches the server so it can say voice
        # is not read here instead of dropping the message.
        text = content.get('recognition', '')
    elif msgtype == 'richText':
        texts = []
        for item in content.get('richText') or []:
            if item.get('downloadCode'):
                name = f'image-{len(files) + 1}.png'
                files.append(Attachment(name, item['downloadCode']))
            elif item.get('text'):
                texts.append(item['text'])
        text = ''.join(texts)
    elif msgtype in ('file', 'picture', 'video') and content.get(
        'downloadCode'
    ):
        fallback = {
            'file': 'file',
            'picture': 'image.png',
            'video': f'video.{content.get("videoType", "mp4")}',
        }[msgtype]
        name = PurePosixPath(content.get('fileName') or fallback).name
        files.append(Attachment(name or fallback, content['downloadCode']))
    is_group = data.get('conversationType') == '2'
    # An outside member of a group has no staff id; a private chat needs
    # one, because it is the address a later push is sent to.
    staff_id = data.get('senderStaffId')
    sender = staff_id or (data.get('senderId') if is_group else None)
    text = text.strip()
    if not sender or not (text or files or voice):
        return None
    return Inbound(
        message_id=data.get('msgId') or uuid.uuid4().hex,
        sender_id=sender,
        chat_id=data.get('conversationId', '') if is_group else sender,
        is_group=is_group,
        text=text,
        reply_to=json.dumps({
            'url': data.get('sessionWebhook', ''),
            'expires': data.get('sessionWebhookExpiredTime', 0),
        }),
        files=tuple(files),
        voice=voice,
        voice_unread=voice and not text,
    )


def _card_data(card: Card, note: str = '') -> dict:
    """The template's variables; with *note*, the answered card."""
    buttons = [
        {'text': label, 'id': str(index), 'color': 'blue', 'request': True}
        for index, label in enumerate(card.buttons)
    ]
    text = f'{card.text}\n\n{note}' if note else card.text
    layout = {
        'order': ['msgTitle', 'staticMsgContent', 'msgButtons'],
        'msgButtons': [] if note else buttons,
    }
    return {
        'cardParamMap': {
            'flowStatus': '3',  # finished: no typing animation
            'msgTitle': card.title,
            # DingTalk markdown drops a lone newline.
            'staticMsgContent': text.replace('\n', '  \n'),
            'sys_full_json_obj': json.dumps(layout, ensure_ascii=False),
        }
    }


def _clicked_button(content: dict, buttons: tuple[str, ...]) -> int | None:
    """Which of *buttons* a card callback's ``content`` names, or None.

    With DingTalk's own template ``actionIds`` can name the template's
    button component rather than the button's ``id``, which then comes in
    ``params`` (its ``id``, or its caption as ``text``).
    """
    private = content.get('cardPrivateData') or {}
    params = private.get('params') or {}
    for value in (params.get('id'), *(private.get('actionIds') or [])):
        if str(value).isdigit() and int(value) < len(buttons):
            return int(value)
    text = params.get('text')
    return buttons.index(text) if text in buttons else None


def _markdown(text: str) -> dict:
    title = text.strip().split('\n', 1)[0].lstrip('#> ').strip()[:40]
    # DingTalk markdown drops a lone newline.
    return {
        'title': title or 'Vibe Seller',
        'text': text.replace('\n', '  \n'),
    }


def _zipped(name: str, data: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, data)
    return buffer.getvalue()


def _checked(response: httpx.Response, what: str) -> dict:
    """The JSON body of a successful call (both API styles)."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400 or body.get('errcode'):
        reason = body.get('code') or body.get('errmsg') or ''
        raise DingTalkError(f'{what}: HTTP {response.status_code} {reason}')
    return body


def _token_expired(response: httpx.Response) -> bool:
    """Refused because the cached access token is no longer accepted."""
    if response.status_code == 401:
        return True
    try:
        body = response.json()
    except ValueError:
        return False
    if not isinstance(body, dict):
        return False
    code = str(body.get('code') or '')
    return code in ('InvalidAuthentication', 'invalidToken') or (
        body.get('errcode') in (40014, 42001)
    )


_SEND_PERMISSION_TEXT = (
    'accessdenied',
    'permissiondenied',
    'permission denied',
    'no permission',
    'not authorized',
    '无权限',
    '没有调用该接口的权限',
)


def _is_send_permission(error: DingTalkError) -> bool:
    """DingTalk refused an outgoing call for a missing permission."""
    text = str(error).lower()
    return any(words in text for words in _SEND_PERMISSION_TEXT)


def _raise_send(error: DingTalkError) -> None:
    if _is_send_permission(error):
        raise SendRefused(SEND_PERMISSION_DENIED, str(error)) from error
    raise error


class DingTalkAdapter(ChatAdapter):
    platform = 'dingtalk'
    fields = (
        CredentialField('client_id', 'Client ID'),
        CredentialField('client_secret', 'Client Secret', secret=True),
    )
    # A reply's session webhook outlives this comfortably.
    reply_window = 60 * 60
    card_text_chars = CARD_TEXT_CHARS

    def button_width(self, count: int) -> int:
        return CARD_WIDE_BUTTON if count <= 2 else CARD_NARROW_BUTTON

    def __init__(self, credentials: dict[str, str]):
        super().__init__(credentials)
        # One stand-in answers for both of DingTalk's API hosts.
        self.api = api_url(self.platform, API_URL)
        self.oapi = api_url(self.platform, OAPI_URL)
        self._token = ''
        self._token_expires = 0.0
        self._progressed: set[str] = set()
        #: card id -> (chat id, is_group, captions): a click does not say
        #: where it was, nor always which button.
        self._cards: OrderedDict[str, tuple[str, bool, tuple[str, ...]]] = (
            OrderedDict()
        )
        self._jobs: set[asyncio.Task] = set()

    # ── HTTP ─────────────────────────────────────────────

    async def _request(
        self, method: str, url: str, what: str, **kwargs
    ) -> httpx.Response:
        try:
            if is_loopback(url):
                # A local stand-in: reached directly, never by a proxy.
                local = httpx.AsyncClient  # bare-client-ok: stand-in
                client = local(trust_env=False)
            else:
                client = await release_client(url)
            async with client:
                return await client.request(
                    method, url, timeout=HTTP_TIMEOUT, **kwargs
                )
        except httpx.HTTPError as error:
            raise DingTalkError(f'{what}: {type(error).__name__}') from None

    async def _access_token(self, *, force: bool = False) -> str:
        # Wall clock: ``time.monotonic`` stops while the machine sleeps,
        # so after a long sleep it would still vouch for an expired token.
        if not force and time.time() < self._token_expires:
            return self._token
        response = await self._request(
            'POST',
            f'{self.api}/v1.0/oauth2/accessToken',
            'access token',
            json={
                'appKey': self.credentials['client_id'],
                'appSecret': self.credentials['client_secret'],
            },
        )
        body = _checked(response, 'access token')
        self._token = body['accessToken']
        self._token_expires = time.time() + body['expireIn'] - 300
        return self._token

    def _forget_token(self) -> None:
        self._token, self._token_expires = '', 0.0

    async def _api(self, path: str, body: dict, method: str = 'POST') -> dict:
        for attempt in range(2):
            token = await self._access_token(force=attempt > 0)
            response = await self._request(
                method,
                f'{self.api}{path}',
                path,
                json=body,
                headers={'x-acs-dingtalk-access-token': token},
            )
            if attempt == 0 and _token_expired(response):
                self._forget_token()
                continue
            return _checked(response, path)
        raise AssertionError('unreachable')

    async def _post(
        self, chat_id: str, is_group: bool, key: str, param: dict
    ) -> None:
        body = {
            'robotCode': self.credentials['client_id'],
            'msgKey': key,
            'msgParam': json.dumps(param, ensure_ascii=False),
        }
        try:
            if is_group:
                await self._api(
                    '/v1.0/robot/groupMessages/send',
                    {**body, 'openConversationId': chat_id},
                )
                return
            result = await self._api(
                '/v1.0/robot/oToMessages/batchSend',
                {**body, 'userIds': [chat_id]},
            )
        except DingTalkError as error:
            _raise_send(error)
        if result.get('invalidStaffIdList'):
            raise DingTalkError('send: the recipient is unknown to the bot')

    # ── Connection ───────────────────────────────────────

    async def _open(self) -> str:
        """A websocket URL; its ticket is good for one connection."""
        response = await self._request(
            'POST',
            f'{self.api}/v1.0/gateway/connections/open',
            'open connection',
            headers={'Accept': 'application/json'},
            json={
                'clientId': self.credentials['client_id'],
                'clientSecret': self.credentials['client_secret'],
                'subscriptions': [
                    {'type': 'CALLBACK', 'topic': topic}
                    for topic in (ROBOT_TOPIC, CARD_TOPIC)
                ],
                'ua': 'vibe-seller',
            },
        )
        if response.status_code in (400, 401, 403):
            raise ChannelRefused('bad_credentials', response.text[:200])
        body = _checked(response, 'open connection')
        return f'{body["endpoint"]}?ticket={quote_plus(body["ticket"])}'

    async def run(self, on_ready: OnReady, on_message: OnMessage) -> None:
        url = await self._open()
        async with websockets.connect(url, proxy=await ws_proxy(url)) as ws:
            logger.info(
                'DingTalk stream open, subscribed: %s',
                ', '.join((ROBOT_TOPIC, CARD_TOPIC)),
            )
            on_ready()
            async for raw in ws:
                frame = json.loads(raw)
                headers = frame.get('headers') or {}
                topic = headers.get('topic')
                if topic != 'ping':
                    # Kind and topic only: never the data.
                    logger.info(
                        'DingTalk frame: type=%s topic=%s',
                        frame.get('type'),
                        topic,
                    )
                if frame.get('type') == 'SYSTEM':
                    if topic == 'disconnect':
                        return
                    data = frame.get('data', '{}')  # ping: echo it back
                else:
                    data = '{"response": {}}'
                # Ack first: an unanswered callback is pushed again.
                await ws.send(
                    json.dumps({
                        'code': 200,
                        'headers': {
                            'messageId': headers.get('messageId'),
                            'contentType': 'application/json',
                        },
                        'message': 'OK',
                        'data': data,
                    })
                )
                if frame.get('type') != 'CALLBACK':
                    continue
                body = json.loads(frame.get('data', '{}'))
                message = None
                if topic == ROBOT_TOPIC:
                    message = parse_message(body)
                elif topic == CARD_TOPIC:
                    message = self._parse_click(body, headers.get('messageId'))
                else:
                    logger.warning('DingTalk topic not handled: %s', topic)
                if message:
                    # Never block the read loop on an answer.
                    job = asyncio.create_task(on_message(message))
                    self._jobs.add(job)
                    job.add_done_callback(self._jobs.discard)

    def _parse_click(self, data: dict, message_id: str) -> Inbound | None:
        """A card button click, or None when it cannot be placed."""
        content = json.loads(data.get('content') or '{}')
        card_id = data.get('outTrackId', '')
        sender = data.get('userId', '')
        card = self._cards.get(card_id)
        choice = _clicked_button(content, card[2]) if card else None
        if card is None or not sender or choice is None:
            private = content.get('cardPrivateData') or {}
            # Field names and component ids, never what anyone typed.
            logger.warning(
                'DingTalk card click ignored: card %s, user %s, fields %s, '
                'actionIds %s, params %s',
                'known' if card else 'unknown',
                'given' if sender else 'missing',
                sorted(data),
                private.get('actionIds'),
                sorted(private.get('params') or {}),
            )
            return None
        chat_id, is_group, _ = card
        return Inbound(
            message_id=message_id or uuid.uuid4().hex,
            sender_id=sender,
            chat_id=chat_id,
            is_group=is_group,
            text='',
            reply_to='',
            picked=Pick(card_id, choice),
        )

    # ── Cards ────────────────────────────────────────────

    async def send_question(
        self, chat_id: str, is_group: bool, card: Card
    ) -> bool:
        robot = self.credentials['client_id']
        space = 'IM_GROUP' if is_group else 'IM_ROBOT'
        deliver = (
            {'imGroupOpenDeliverModel': {'robotCode': robot}}
            if is_group
            else {'imRobotOpenDeliverModel': {'spaceType': 'IM_ROBOT'}}
        )
        self._cards[card.id] = (chat_id, is_group, card.buttons)
        while len(self._cards) > _CARDS_KEPT:
            self._cards.popitem(last=False)
        try:
            body = await self._api(
                '/v1.0/card/instances/createAndDeliver',
                {
                    'cardTemplateId': CARD_TEMPLATE,
                    'outTrackId': card.id,
                    'callbackType': 'STREAM',
                    'cardData': _card_data(card),
                    'userIdType': 1,
                    'openSpaceId': f'dtv1.card//{space}.{chat_id}',
                    'imGroupOpenSpaceModel': {'supportForward': False},
                    'imRobotOpenSpaceModel': {'supportForward': False},
                    **deliver,
                },
            )
        except DingTalkError as error:
            # Most often the card permission was not granted.
            logger.warning('DingTalk card not sent: %s', error)
            return False
        results = (body.get('result') or {}).get('deliverResults') or []
        return bool(results) and all(r.get('success') for r in results)

    async def settle_question(
        self, message: Inbound, card: Card, note: str
    ) -> None:
        try:
            await self._api(
                '/v1.0/card/instances',
                {
                    'outTrackId': card.id,
                    'cardData': _card_data(card, note),
                    'userIdType': 1,
                },
                'PUT',
            )
        except DingTalkError as error:
            _raise_send(error)

    # ── Messages ─────────────────────────────────────────

    async def reply(self, message: Inbound, text: str, *, final: bool) -> None:
        # A sent message cannot be edited (that needs an interactive
        # card), so progress is one short message, not one per update.
        if final:
            self._progressed.discard(message.message_id)
        elif message.message_id in self._progressed:
            return
        else:
            self._progressed.add(message.message_id)
        webhook = json.loads(message.reply_to or '{}')
        if not webhook.get('url') or time.time() * 1000 >= webhook['expires']:
            await self.send(message.chat_id, message.is_group, text)
            return
        for part in split_text(text, MAX_BYTES):
            response = await self._request(
                'POST',
                webhook['url'],
                'reply',
                json={'msgtype': 'markdown', 'markdown': _markdown(part)},
            )
            try:
                _checked(response, 'reply')
            except DingTalkError as error:
                _raise_send(error)

    async def send(self, chat_id: str, is_group: bool, text: str) -> None:
        for part in split_text(text, MAX_BYTES):
            await self._post(
                chat_id, is_group, 'sampleMarkdown', _markdown(part)
            )

    # ── Files ────────────────────────────────────────────

    async def download(self, attachment: Attachment) -> bytes:
        result = await self._api(
            '/v1.0/robot/messageFiles/download',
            {
                'downloadCode': attachment.ref,
                'robotCode': self.credentials['client_id'],
            },
        )
        data, _ = await fetch(result['downloadUrl'], max_bytes=MAX_DOWNLOAD)
        return data

    async def send_file(
        self, chat_id: str, is_group: bool, name: str, data: bytes
    ) -> None:
        kind = PurePosixPath(name).suffix.lstrip('.').lower()
        if kind not in FILE_TYPES:
            data = await asyncio.to_thread(_zipped, name, data)
            name, kind = f'{name}.zip', 'zip'
        if len(data) > MAX_UPLOAD:
            raise DingTalkError('upload: the file is over 20 MB')
        for attempt in range(2):
            token = await self._access_token(force=attempt > 0)
            response = await self._request(
                'POST',
                f'{self.oapi}/media/upload',
                'upload',
                params={'access_token': token},
                data={'type': 'file'},
                files={'media': (name, data)},
            )
            if attempt == 0 and _token_expired(response):
                self._forget_token()
                continue
            try:
                media_id = _checked(response, 'upload')['media_id']
            except DingTalkError as error:
                _raise_send(error)
            break
        await self._post(
            chat_id,
            is_group,
            'sampleFile',
            {'mediaId': media_id, 'fileName': name, 'fileType': kind},
        )
