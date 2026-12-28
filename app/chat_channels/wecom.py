"""WeCom (企业微信) smart bot, long-connection API mode.

Protocol: developer.work.weixin.qq.com/document/path/101463. One
connection per bot — a second subscriber evicts the first, which is why
eviction is :class:`ChannelRefused` and not a reason to reconnect.
"""

import asyncio
import base64
from dataclasses import replace
import hashlib
import json
import logging
from urllib.parse import unquote
import uuid

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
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
from app.chat_channels.endpoints import api_url, fetch, ws_proxy
from app.chat_channels.texts import Line

logger = logging.getLogger(__name__)

#: For the socket: at DEBUG websockets logs each frame, and the end of the
#: subscribe frame is the bot's secret.
_SOCKET_LOG = logging.getLogger(f'{__name__}.socket')
_SOCKET_LOG.setLevel(logging.INFO)
#: Errcodes that mean the bot may not send a message (API forbidden /
#: no privilege to access the API).
_SEND_PERMISSION_CODES = {48001, 48002, 60011, 301002}
_SEND_PERMISSION_TEXT = (
    'permission',
    'forbidden',
    'unauthorized',
    '无权限',
    '禁止',
)

ENDPOINT = 'wss://openws.work.weixin.qq.com'
HEARTBEAT_SECONDS = 30
#: Platform limit on one markdown / stream body.
MAX_BYTES = 20480
#: Template card (button_interaction) body the client shows in full, and
#: what a caption may take before it is cut (seen on the client: three
#: buttons show about four columns each).
CARD_TEXT_CHARS = 112
CARD_WIDE_BUTTON = 8
CARD_NARROW_BUTTON = 4
#: Platform limits: an inbound file, an outbound one, one upload chunk
#: (before base64), and how long a command may take to be acknowledged.
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 512 * 1024
ACK_SECONDS = 30


#: The card's own words.
_HINT = Line('点按钮，或直接回复文字', 'Tap a button, or just type your reply')
_CHOSEN = Line('已选择', 'Selected')


def split_text(text: str, limit: int = MAX_BYTES) -> list[str]:
    """Cut *text* into pieces of at most *limit* UTF-8 bytes."""
    parts, current, size = [], [], 0
    for char in text:
        width = len(char.encode())
        if size + width > limit:
            parts.append(''.join(current))
            current, size = [], 0
        current.append(char)
        size += width
    parts.append(''.join(current))
    return parts


def decrypt_media(data: bytes, aes_key: str) -> bytes:
    """Decrypt a downloaded file: AES-256-CBC, IV = the key's first 16
    bytes, PKCS#7 padded to a multiple of 32 bytes."""
    key = base64.b64decode(aes_key + '=' * (-len(aes_key) % 4))
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    plain = decryptor.update(data) + decryptor.finalize()
    pad = plain[-1] if plain else 0
    if not 1 <= pad <= 32 or plain[-pad:] != bytes([pad]) * pad:
        raise ValueError('WeCom file could not be decrypted')
    return plain[:-pad]


def _attachment(kind: str, item: dict) -> Attachment:
    #: The name is only known from the download's headers.
    ref = json.dumps({'url': item.get('url'), 'aeskey': item.get('aeskey')})
    return Attachment(name='image.png' if kind == 'image' else 'file', ref=ref)


def parse_message(frame: dict, bot_name: str = '') -> Inbound | None:
    """The message in a callback frame, or None for kinds not handled."""
    body = frame.get('body') or {}
    msgtype = body.get('msgtype')
    items = [body]
    if msgtype == 'mixed':
        items = body.get('mixed', {}).get('msg_item') or []
    words, files, voice = [], [], False
    for item in items:
        kind = item.get('msgtype')
        if kind == 'voice':
            # WeCom's smart bot sends the speech-to-text transcript as
            # voice.content (single chat only); an empty one still reaches
            # the server so it can say voice is not read here.
            voice = True
            words.append(item.get(kind, {}).get('content', ''))
        elif kind == 'text':
            words.append(item.get(kind, {}).get('content', ''))
        elif kind in ('file', 'image'):
            files.append(_attachment(kind, item.get(kind, {})))
    is_group = body.get('chattype') == 'group'
    text = '\n'.join(words).strip()
    if is_group and text.startswith('@'):
        # "@bot-name question" — the mention is addressing, not content.
        prefix = f'@{bot_name}' if bot_name else text.split(maxsplit=1)[0]
        text = text.removeprefix(prefix).strip()
    sender = body.get('from', {}).get('userid', '')
    if not sender or not (text or files or voice):
        return None
    return Inbound(
        message_id=body.get('msgid') or uuid.uuid4().hex,
        sender_id=sender,
        chat_id=body.get('chatid') if is_group else sender,
        is_group=is_group,
        text=text,
        reply_to=frame.get('headers', {}).get('req_id', ''),
        files=tuple(files),
        voice=voice,
        voice_unread=voice and not text,
    )


def parse_click(frame: dict) -> Inbound | None:
    """A template card button click, or None for another event."""
    body = frame.get('body') or {}
    event = body.get('event') or {}
    if event.get('eventtype') != 'template_card_event':
        return None
    data = event.get('template_card_event') or event
    key = str(data.get('event_key') or data.get('eventkey') or '')
    sender = body.get('from', {}).get('userid', '')
    if not sender or not data.get('task_id') or not key.isdigit():
        return None
    is_group = body.get('chattype') == 'group'
    return Inbound(
        message_id=body.get('msgid') or uuid.uuid4().hex,
        sender_id=sender,
        chat_id=body.get('chatid') if is_group else sender,
        is_group=is_group,
        text='',
        reply_to=frame.get('headers', {}).get('req_id', ''),
        picked=Pick(str(data['task_id']), int(key)),
    )


def _card(card: Card, desc: str, buttons: list[tuple[str, str]]) -> dict:
    return {
        'card_type': 'button_interaction',
        'main_title': {'title': card.title[:26], 'desc': desc},
        'sub_title_text': card.text,
        'button_list': [
            {'text': label, 'style': 1, 'key': key} for label, key in buttons
        ],
        'task_id': card.id,
    }


def _disposition_name(header: str) -> str:
    """The filename in a ``Content-Disposition`` header, or ''."""
    plain = ''
    for part in header.split(';'):
        key, _, value = part.strip().partition('=')
        if key.lower() == 'filename*':
            return unquote(value.split("''", 1)[-1])
        if key.lower() == 'filename':
            plain = unquote(value.strip('"'))
    return plain


class WeComAdapter(ChatAdapter):
    platform = 'wecom'
    fields = (
        CredentialField('bot_id', 'Bot ID'),
        CredentialField('secret', 'Secret', secret=True),
    )
    reply_window = 9 * 60
    card_text_chars = CARD_TEXT_CHARS

    def button_width(self, count: int) -> int:
        return CARD_WIDE_BUTTON if count <= 2 else CARD_NARROW_BUTTON

    def __init__(self, credentials: dict[str, str]):
        super().__init__(credentials)
        self._ws = None
        self._jobs: set[asyncio.Task] = set()
        self._acks: dict[str, asyncio.Future] = {}

    async def _frame(
        self, cmd: str, body: dict | None = None, req_id: str | None = None
    ) -> None:
        if self._ws is None:
            raise ConnectionError('WeCom is not connected')
        frame = {'cmd': cmd, 'headers': {'req_id': req_id or uuid.uuid4().hex}}
        if body is not None:
            frame['body'] = body
        await self._ws.send(json.dumps(frame, ensure_ascii=False))

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            await self._frame('ping')

    async def _call(
        self, cmd: str, body: dict, req_id: str | None = None
    ) -> dict:
        """Send a command and wait for its acknowledgement's body; raises
        ``ConnectionError`` when the platform refuses it. A reply goes
        under the message's own *req_id*."""
        req_id = req_id or f'{cmd}_{uuid.uuid4().hex}'
        ack = asyncio.get_running_loop().create_future()
        self._acks[req_id] = ack
        try:
            await self._frame(cmd, body, req_id)
            async with asyncio.timeout(ACK_SECONDS):
                frame = await ack
        finally:
            self._acks.pop(req_id, None)
        if frame.get('errcode') != 0:
            code = frame.get('errcode')
            message = str(frame.get('errmsg') or '')
            if code in _SEND_PERMISSION_CODES or any(
                word in message.lower() for word in _SEND_PERMISSION_TEXT
            ):
                raise SendRefused(
                    SEND_PERMISSION_DENIED,
                    f'WeCom {cmd} failed: {code} {message}',
                )
            raise ConnectionError(f'WeCom {cmd} failed: {code} {message}')
        return frame.get('body') or {}

    async def run(self, on_ready: OnReady, on_message: OnMessage) -> None:
        url = api_url(self.platform, ENDPOINT)
        async with websockets.connect(
            url, proxy=await ws_proxy(url), logger=_SOCKET_LOG
        ) as ws:
            self._ws = ws
            heartbeat = None
            try:
                await self._frame(
                    'aibot_subscribe',
                    {
                        'bot_id': self.credentials['bot_id'],
                        'secret': self.credentials['secret'],
                    },
                    'subscribe',
                )
                async for raw in ws:
                    frame = json.loads(raw)
                    req_id = frame.get('headers', {}).get('req_id')
                    cmd = frame.get('cmd')
                    if not cmd and req_id in self._acks:
                        if not self._acks[req_id].done():
                            self._acks[req_id].set_result(frame)
                    elif req_id == 'subscribe' and not cmd:
                        if frame.get('errcode') != 0:
                            raise ChannelRefused(
                                'bad_credentials', str(frame.get('errmsg'))
                            )
                        heartbeat = asyncio.create_task(self._heartbeat())
                        on_ready()
                    elif cmd == 'aibot_msg_callback':
                        message = parse_message(frame)
                        if message:
                            # Never block the read loop on an answer.
                            job = asyncio.create_task(on_message(message))
                            self._jobs.add(job)
                            job.add_done_callback(self._jobs.discard)
                    elif cmd == 'aibot_event_callback':
                        event = frame.get('body', {}).get('event', {})
                        if event.get('eventtype') == 'disconnected_event':
                            raise ChannelRefused('replaced')
                        clicked = parse_click(frame)
                        if clicked:
                            job = asyncio.create_task(on_message(clicked))
                            self._jobs.add(job)
                            job.add_done_callback(self._jobs.discard)
            finally:
                self._ws = None
                for ack in self._acks.values():
                    if not ack.done():
                        ack.set_exception(ConnectionError('WeCom dropped'))
                if heartbeat:
                    heartbeat.cancel()

    async def reply(self, message: Inbound, text: str, *, final: bool) -> None:
        first, *rest = split_text(text)
        await self._call(
            'aibot_respond_msg',
            {
                'msgtype': 'stream',
                'stream': {
                    'id': f'vs-{message.message_id}',
                    'finish': final,
                    'content': first,
                },
            },
            message.reply_to,
        )
        if final:
            for part in rest:
                await self.send(message.chat_id, message.is_group, part)

    async def send(self, chat_id: str, is_group: bool, text: str) -> None:
        for part in split_text(text):
            await self._call(
                'aibot_send_msg',
                {
                    'chatid': chat_id,
                    'chat_type': 2 if is_group else 1,
                    'msgtype': 'markdown',
                    'markdown': {'content': part},
                },
            )

    async def download(self, attachment: Attachment) -> bytes:
        return (await self.download_named(attachment))[1]

    async def download_named(self, attachment: Attachment) -> tuple[str, bytes]:
        ref = json.loads(attachment.ref)
        data, headers = await fetch(ref['url'], max_bytes=MAX_DOWNLOAD_BYTES)
        if ref.get('aeskey'):
            data = await asyncio.to_thread(decrypt_media, data, ref['aeskey'])
        name = _disposition_name(headers.get('content-disposition', ''))
        return name or attachment.name, data

    async def send_file(
        self, chat_id: str, is_group: bool, name: str, data: bytes
    ) -> None:
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError('file is too large for WeCom')
        chunks = [
            data[start : start + UPLOAD_CHUNK_BYTES]
            for start in range(0, len(data), UPLOAD_CHUNK_BYTES)
        ]
        init = await self._call(
            'aibot_upload_media_init',
            {
                'type': 'file',
                'filename': name,
                'total_size': len(data),
                'total_chunks': len(chunks),
                'md5': hashlib.md5(data).hexdigest(),
            },
        )
        upload_id = init['upload_id']
        for index, chunk in enumerate(chunks):
            await self._call(
                'aibot_upload_media_chunk',
                {
                    'upload_id': upload_id,
                    'chunk_index': index,
                    'base64_data': base64.b64encode(chunk).decode(),
                },
            )
        done = await self._call(
            'aibot_upload_media_finish', {'upload_id': upload_id}
        )
        await self._call(
            'aibot_send_msg',
            {
                'chatid': chat_id,
                'chat_type': 2 if is_group else 1,
                'msgtype': 'file',
                'file': {'media_id': done['media_id']},
            },
        )

    async def send_question(
        self, chat_id: str, is_group: bool, card: Card
    ) -> bool:
        buttons = [(label, str(i)) for i, label in enumerate(card.buttons)]
        try:
            await self._call(
                'aibot_send_msg',
                {
                    'chatid': chat_id,
                    'chat_type': 2 if is_group else 1,
                    'msgtype': 'template_card',
                    'template_card': _card(
                        card, _HINT.of(card.language), buttons
                    ),
                },
            )
        except (ConnectionError, TimeoutError) as error:
            logger.warning('WeCom card not sent: %s', error)
            return False
        return True

    async def settle_question(
        self, message: Inbound, card: Card, note: str
    ) -> None:
        # Within 5 seconds of the click, on the click's own request id.
        chosen = replace(card, text=note)
        await self._frame(
            'aibot_respond_update_msg',
            {
                'response_type': 'update_template_card',
                'template_card': _card(
                    chosen, '', [(_CHOSEN.of(card.language), 'done')]
                ),
            },
            message.reply_to,
        )
