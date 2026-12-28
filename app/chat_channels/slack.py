"""Slack app in Socket Mode: events over a WebSocket, replies over HTTP.

Protocol: docs.slack.dev/apis/events-api/using-socket-mode. Slack may
hand an event to any of an app's open connections, so one app token
belongs to one Vibe Seller install.
"""

import asyncio
import json
import logging
import re
from urllib.parse import urlsplit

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
from app.update_check import release_client

logger = logging.getLogger(__name__)

API_URL = 'https://slack.com/api'
FILE_HOST = 'files.slack.com'
#: ``markdown_text`` limit of chat.postMessage / chat.update.
MAX_CHARS = 12000
#: File transfers; the other calls are small.
TIMEOUT_S = 60.0
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
#: A section holds 3000 characters, the task's name included.
CARD_TITLE_CHARS = 200
CARD_TEXT_CHARS = 2700
RETRIES = 3
#: What Slack reads as a mention or a channel link in message text; a
#: task's words must not ping anyone.
_CONTROL = re.compile(r'<(?=[!@#])')
#: Errors a reconnect cannot fix.
_REFUSALS = {
    'account_inactive',
    'invalid_auth',
    'missing_scope',
    'not_allowed_token_type',
    'not_authed',
    'token_expired',
    'token_revoked',
}


#: The token itself is refused: the open socket is of no use either.
_TOKEN_REFUSALS = _REFUSALS - {'missing_scope'}
#: Chat API answers that mean the bot may not send (missing OAuth scope).
_SEND_REFUSAL_CODES = frozenset({'missing_scope'})


def _literal(text: str) -> str:
    return _CONTROL.sub('&lt;', text)


class SlackError(Exception):
    """A Web API call answered ``ok: false``."""

    def __init__(self, method: str, code: str):
        super().__init__(f'Slack {method} failed: {code}')
        self.method = method
        self.code = code


def split_text(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Cut *text* into pieces of at most *limit* characters."""
    return [text[i : i + limit] for i in range(0, len(text), limit)] or ['']


def plain_text(text: str, bot_id: str) -> str:
    """What the user typed, from Slack's wire markup."""
    text = re.sub(rf'<@{re.escape(bot_id)}(\|[^>]*)?>', '', text)
    text = re.sub(r'<#\w+\|([^>]*)>', r'#\1', text)
    text = re.sub(r'<(@\w+)(\|[^>]*)?>', r'\1', text)
    text = re.sub(r'<((?:https?|mailto):[^|>]+)\|([^>]*)>', r'\2 (\1)', text)
    text = re.sub(r'<((?:https?|mailto):[^>]+)>', r'\1', text)
    for entity, char in (('&lt;', '<'), ('&gt;', '>'), ('&amp;', '&')):
        text = text.replace(entity, char)
    return text.strip()


#: Audio file types Slack voice notes / audio clips arrive as (a voice
#: note is a message file_share with an audio file; the message event
#: carries no transcript — docs.slack.dev/reference/objects/file-object
#: lists transcription fields on the File object, not on the event).
_AUDIO_FILETYPES = frozenset({
    'm4a',
    'mp3',
    'wav',
    'ogg',
    'opus',
    'webm',
    'aac',
    'flac',
    'amr',
})


def _is_audio(item: dict) -> bool:
    if str(item.get('mimetype', '')).lower().startswith('audio/'):
        return True
    return str(item.get('filetype', '')).lower() in _AUDIO_FILETYPES


def parse_event(payload: dict, bot_id: str) -> Inbound | None:
    """A DM to the bot or a channel message that mentions it."""
    event = payload.get('event') or {}
    kind = event.get('type')
    is_group = kind == 'app_mention'
    if not is_group and not (
        kind == 'message' and event.get('channel_type') == 'im'
    ):
        return None
    # Other subtypes are edits, joins and bot posts, not requests.
    if event.get('subtype') not in (None, 'file_share'):
        return None
    sender = event.get('user')
    if not sender or sender == bot_id or event.get('bot_id'):
        return None
    text = plain_text(event.get('text') or '', bot_id)
    shared = [
        item
        for item in event.get('files') or ()
        if item.get('mode') not in ('tombstone', 'hidden_by_limit')
    ]
    voice = any(_is_audio(item) for item in shared)
    files = tuple(
        Attachment(name=item.get('name') or item['id'], ref=item['id'])
        for item in shared
        if not _is_audio(item)
    )
    if not text and not files and not voice:
        return None
    # A mention is answered in its thread; a DM stays flat unless the
    # user wrote inside a thread.
    thread = event.get('thread_ts') or (event['ts'] if is_group else '')
    return Inbound(
        message_id=f'{event["channel"]}:{event["ts"]}',
        sender_id=sender,
        chat_id=event['channel'],
        is_group=is_group,
        text=text,
        reply_to=thread,
        files=files,
        voice=voice,
        voice_unread=voice,
    )


def parse_click(payload: dict) -> Inbound | None:
    """A click on one of a card's buttons, or None."""
    if payload.get('type') != 'block_actions':
        return None
    action = (payload.get('actions') or [{}])[0]
    # Our own value: card id, button index, group or private.
    parts = str(action.get('value', '')).split(':')
    sender = payload.get('user', {}).get('id')
    channel = payload.get('channel', {}).get('id')
    if len(parts) != 3 or not parts[1].isdigit() or not (sender and channel):
        return None
    card_id, choice, chat_type = parts
    ts = payload.get('container', {}).get('message_ts', '')
    return Inbound(
        message_id=f'{channel}:{ts}:{action.get("action_ts", "")}',
        sender_id=sender,
        chat_id=channel,
        is_group=chat_type == 'group',
        text='',
        # The card's own message, to settle it.
        reply_to=ts,
        picked=Pick(card_id, int(choice)),
    )


def _card_text(card: Card) -> str:
    return f'{card.title[:CARD_TITLE_CHARS]}\n{card.text}'


def _section(text: str) -> dict:
    # plain_text: a question's words are never read as markup.
    return {'type': 'section', 'text': {'type': 'plain_text', 'text': text}}


async def _client(url: str) -> httpx.AsyncClient:
    if is_loopback(url):
        return httpx.AsyncClient(trust_env=False)  # bare-client-ok: loopback
    return await release_client(url)


class SlackAdapter(ChatAdapter):
    platform = 'slack'
    default_language = 'en'
    fields = (
        CredentialField('bot_token', 'Bot User OAuth Token', secret=True),
        CredentialField('app_token', 'App-Level Token', secret=True),
    )
    reply_window = 30 * 60
    card_text_chars = CARD_TEXT_CHARS

    @classmethod
    def bot_identity(cls, credentials: dict[str, str]) -> tuple:
        """The workspace and bot a bot token names, and the app an app
        token names: all but the secret part of each. A token of an
        unknown shape counts whole, so it reads as another bot."""
        found = []
        for key, secret_parts in (('bot_token', 1), ('app_token', 2)):
            parts = (credentials.get(key) or '').split('-')
            known = len(parts) > secret_parts + 2
            found.append('-'.join(parts[:-secret_parts] if known else parts))
        return tuple(found)

    def __init__(self, credentials: dict[str, str]):
        super().__init__(credentials)
        self.api_url = api_url(self.platform, API_URL) + '/'
        self._bot_id = ''
        self._jobs: set[asyncio.Task] = set()
        # message_id -> ts of the progress message being edited.
        self._progress: dict[str, str] = {}
        #: The open socket, closed when the platform refuses the token.
        self._ws = None

    # ── Web API ──────────────────────────────────────────

    async def _post_url(
        self, url: str, token: str = '', **kwargs
    ) -> httpx.Response:
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        headers.update(kwargs.pop('headers', {}))
        async with await _client(url) as client:
            for attempt in range(RETRIES):
                response = await client.post(
                    url, headers=headers, timeout=TIMEOUT_S, **kwargs
                )
                if response.status_code != 429 or attempt == RETRIES - 1:
                    break
                await asyncio.sleep(
                    float(response.headers.get('retry-after', 1))
                )
        response.raise_for_status()
        return response

    async def _api(
        self, method: str, *, token_field: str = 'bot_token', **kwargs
    ) -> dict:
        response = await self._post_url(
            self.api_url + method,
            self.credentials[token_field],
            **kwargs,
        )
        data = response.json()
        if not data.get('ok'):
            error = SlackError(method, data.get('error', 'unknown_error'))
            if error.code in _TOKEN_REFUSALS:
                # A token Slack refuses will not work for the socket
                # either: drop it so the channel reconnects, gets refused
                # with the reason, and the settings page shows it stopped.
                await self._drop_socket()
            raise error
        return data

    async def _drop_socket(self) -> None:
        socket = self._ws
        if socket is not None:
            try:
                await socket.close()
            except Exception as error:
                logger.warning('Slack socket close failed: %s', error)

    async def _send_api(self, method: str, **kwargs) -> dict:
        """An outbound chat call: a missing send scope becomes a
        :class:`SendRefused` the settings row can show."""
        try:
            return await self._api(method, **kwargs)
        except SlackError as error:
            if error.code in _SEND_REFUSAL_CODES:
                raise SendRefused(SEND_PERMISSION_DENIED, str(error)) from error
            raise

    # ── Connection ───────────────────────────────────────

    async def _open(self) -> str:
        """Check both tokens; returns the socket URL."""
        try:
            self._bot_id = (await self._api('auth.test'))['user_id']
            opened = await self._api(
                'apps.connections.open', token_field='app_token'
            )
        except SlackError as error:
            if error.code in _REFUSALS:
                raise ChannelRefused('bad_credentials', str(error)) from error
            raise
        return opened['url']

    async def run(self, on_ready: OnReady, on_message: OnMessage) -> None:
        url = await self._open()
        async with websockets.connect(url, proxy=await ws_proxy(url)) as ws:
            self._ws = ws
            try:
                async for raw in ws:
                    frame = json.loads(raw)
                    kind = frame.get('type')
                    if kind == 'hello':
                        on_ready()
                    elif kind == 'disconnect':
                        if frame.get('reason') == 'link_disabled':
                            raise ChannelRefused('socket_mode_off')
                        # ``warning`` comes first; keep reading until the
                        # refresh itself.
                        if frame.get('reason') != 'warning':
                            return
                    elif envelope := frame.get('envelope_id'):
                        # Unacknowledged events are redelivered.
                        await ws.send(json.dumps({'envelope_id': envelope}))
                        if kind == 'events_api':
                            message = parse_event(
                                frame['payload'], self._bot_id
                            )
                        elif kind == 'interactive':
                            message = parse_click(frame['payload'])
                        else:
                            continue
                        if message:
                            # Never block the read loop on an answer.
                            job = asyncio.create_task(on_message(message))
                            self._jobs.add(job)
                            job.add_done_callback(self._jobs.discard)
            finally:
                self._ws = None

    # ── Messages ─────────────────────────────────────────

    async def _post(self, channel: str, text: str, thread: str = '') -> str:
        body = {'channel': channel, 'markdown_text': _literal(text)}
        if thread:
            body['thread_ts'] = thread
        return (await self._send_api('chat.postMessage', json=body))['ts']

    async def reply(self, message: Inbound, text: str, *, final: bool) -> None:
        first, *rest = split_text(text)
        ts = self._progress.get(message.message_id)
        if ts:
            await self._send_api(
                'chat.update',
                json={
                    'channel': message.chat_id,
                    'ts': ts,
                    'markdown_text': _literal(first),
                },
            )
        else:
            ts = await self._post(message.chat_id, first, message.reply_to)
        if not final:
            self._progress[message.message_id] = ts
            return
        self._progress.pop(message.message_id, None)
        for part in rest:
            await self._post(message.chat_id, part, message.reply_to)

    async def send(self, chat_id: str, is_group: bool, text: str) -> None:
        for part in split_text(text):
            await self._post(chat_id, part)

    # ── Buttons ──────────────────────────────────────────

    async def send_question(
        self, chat_id: str, is_group: bool, card: Card
    ) -> bool:
        text = _card_text(card)
        chat_type = 'group' if is_group else 'private'
        buttons = [
            {
                'type': 'button',
                'action_id': f'pick_{index}',
                'text': {'type': 'plain_text', 'text': label},
                'value': f'{card.id}:{index}:{chat_type}',
            }
            for index, label in enumerate(card.buttons)
        ]
        try:
            await self._send_api(
                'chat.postMessage',
                json={
                    'channel': chat_id,
                    # Shown in notifications.
                    'text': _literal(text),
                    'blocks': [
                        _section(text),
                        {'type': 'actions', 'elements': buttons},
                    ],
                },
            )
        except SlackError as error:
            logger.warning('Slack card not sent: %s', error)
            return False
        return True

    async def settle_question(
        self, message: Inbound, card: Card, note: str
    ) -> None:
        text = _card_text(card)
        await self._send_api(
            'chat.update',
            json={
                'channel': message.chat_id,
                'ts': message.reply_to,
                'text': _literal(f'{text}\n{note}'),
                'blocks': [
                    _section(text),
                    {
                        'type': 'context',
                        'elements': [{'type': 'plain_text', 'text': note}],
                    },
                ],
            },
        )

    # ── Files ────────────────────────────────────────────

    async def download(self, attachment: Attachment) -> bytes:
        return (await self.download_named(attachment))[1]

    async def download_named(self, attachment: Attachment) -> tuple[str, bytes]:
        # A Slack Connect file has no name or URL until asked for.
        info = await self._api('files.info', data={'file': attachment.ref})
        item = info['file']
        url = item.get('url_private_download') or item.get('url_private', '')
        # The bot token goes to Slack's file host and nowhere else.
        parts, api = urlsplit(url), urlsplit(self.api_url)
        if (parts.scheme, parts.netloc) not in (
            ('https', FILE_HOST),
            (api.scheme, api.netloc),
        ):
            raise SlackError('files.info', 'file_not_hosted_by_slack')
        data, _ = await fetch(
            url,
            max_bytes=MAX_DOWNLOAD_BYTES,
            headers={
                'Authorization': f'Bearer {self.credentials["bot_token"]}'
            },
        )
        return item.get('name') or attachment.name, data

    async def send_file(
        self, chat_id: str, is_group: bool, name: str, data: bytes
    ) -> None:
        slot = await self._send_api(
            'files.getUploadURLExternal',
            data={'filename': name, 'length': str(len(data))},
        )
        # The upload URL carries its own ticket; no token.
        await self._post_url(
            slot['upload_url'],
            content=data,
            headers={'Content-Type': 'application/octet-stream'},
        )
        await self._send_api(
            'files.completeUploadExternal',
            json={
                'files': [{'id': slot['file_id'], 'title': name}],
                'channel_id': chat_id,
            },
        )
