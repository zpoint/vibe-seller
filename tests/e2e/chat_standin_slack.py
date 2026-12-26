"""A local Slack that speaks the Socket Mode and Web API wire protocol.

Shapes follow docs.slack.dev. What Slack would refuse is answered the
way Slack refuses it (``ok: false``).
"""

import asyncio
import itertools
import json
import logging
import threading
import time

from aiohttp import WSMsgType, web

from app.chat_channels import texts
from tests.e2e.chat_standin import ChatStandIn

logger = logging.getLogger(__name__)

BOT_TOKEN = 'xoxb-test-bot-token'
APP_TOKEN = 'xapp-test-app-token'
BOT_ID = 'U0BOT0001'
#: A DM channel is this prefix plus the person's user id.
DM_PREFIX = 'D-'


class SlackStandIn(ChatStandIn):
    platform = 'slack'
    cards_supported = True
    credentials = {'bot_token': BOT_TOKEN, 'app_token': APP_TOKEN}

    def __init__(self):
        super().__init__()
        #: channel -> messages the bot posted, oldest first.
        self.messages: dict[str, list[dict]] = {}
        self.acks: list[str] = []
        self._channels: set[str] = set()
        #: card id -> the message that carries it.
        self._card_messages: dict[str, dict] = {}
        self._files_by_id: dict[str, dict] = {}
        self._uploads: dict[str, dict] = {}
        self._sockets: list[web.WebSocketResponse] = []
        #: Where clients reach this stand-in (a proxy), '' = its own URL.
        self.public_origin = ''
        #: Accepted tokens; rotated values make the old ones refused.
        self.bot_token = BOT_TOKEN
        self.app_token = APP_TOKEN
        #: Connections accepted on Socket Mode, in total.
        self.connections = 0
        self._ids = itertools.count(1)
        self._loop = asyncio.new_event_loop()
        self._runner: web.AppRunner | None = None
        self._port = 0

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self._port}/api'

    @property
    def _origin(self) -> str:
        return self.url.removesuffix('/api')

    def start(self) -> None:
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self._run(self._serve())

    def stop(self) -> None:
        async def close():
            for socket in list(self._sockets):
                await socket.close()
            await self._runner.cleanup()

        self._run(close())
        self._loop.call_soon_threadsafe(self._loop.stop)

    def _run(self, coroutine):
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        return future.result(30)

    async def _serve(self) -> None:
        app = web.Application(client_max_size=32 * 1024 * 1024)
        app.router.add_get('/socket', self._socket)
        app.router.add_post('/api/{method}', self._api)
        app.router.add_post('/upload/{file_id}', self._upload)
        app.router.add_get('/files-pri/{file_id}', self._download)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, '127.0.0.1', 0)
        await site.start()
        self._port = self._runner.addresses[0][1]

    # ── What a person does in Slack ──────────────────────

    def deliver(
        self, sender, *, text='', group=None, file=None, voice=None
    ) -> str:
        """A DM, or an @mention in *group*. Returns the message ``ts``."""
        number = next(self._ids)
        if voice is not None:
            # A Slack voice note arrives as a file_share with an audio
            # file (no transcript text in the message event).
            data = voice if isinstance(voice, bytes) else b'audio-clip'
            file = ('voice.m4a', data)
        # Like Slack's, a ts never repeats; the server dedups on it.
        ts = f'{time.time():.6f}'
        channel = group or f'{DM_PREFIX}{sender}'
        self._channels.add(channel)
        event = {
            'type': 'app_mention' if group else 'message',
            'user': sender,
            'text': f'<@{BOT_ID}> {text}' if group else text,
            'ts': ts,
            'event_ts': ts,
            'channel': channel,
        }
        if not group:
            event['channel_type'] = 'im'
        if file:
            name, data = file
            file_id = f'F{next(self._ids):08d}'
            self._files_by_id[file_id] = {'name': name, 'data': data}
            event['files'] = [self.file_object(file_id)]
            if not group:
                event['subtype'] = 'file_share'
        self.frame({
            'type': 'events_api',
            'envelope_id': f'envelope-{number}',
            'accepts_response_payload': False,
            'payload': {
                'type': 'event_callback',
                'team_id': 'T0TEAM001',
                'event_id': f'Ev-{number}',
                'event': event,
            },
        })
        return ts

    def click(self, sender, card_id, choice, *, group=None) -> None:
        card = self._card_messages[card_id]
        number = next(self._ids)
        channel = card['channel']
        button = card['buttons'][choice]
        self.frame({
            'type': 'interactive',
            'envelope_id': f'envelope-{number}',
            'accepts_response_payload': True,
            'payload': {
                'type': 'block_actions',
                'user': {'id': sender},
                'channel': {'id': channel},
                'container': {
                    'type': 'message',
                    'channel_id': channel,
                    'message_ts': card['ts'],
                },
                'actions': [
                    {
                        'type': 'button',
                        'action_id': button['action_id'],
                        'block_id': 'b1',
                        'value': button['value'],
                        'action_ts': f'{time.time():.6f}',
                    }
                ],
            },
        })

    def frame(self, frame: dict) -> None:
        self._run(self._sockets[-1].send_str(json.dumps(frame)))

    def drop(self) -> None:
        """Close every open Socket Mode connection."""

        async def close_all():
            for socket in list(self._sockets):
                await socket.close()

        if self._sockets:
            self._run(close_all())

    def expire_bot_token(self) -> None:
        """Refuse the bot token the client holds (``token_expired``)."""
        self.bot_token = f'xoxb-rotated-{next(self._ids)}'

    def restore_tokens(self) -> None:
        self.bot_token, self.app_token = BOT_TOKEN, APP_TOKEN

    def file_object(self, file_id: str) -> dict:
        item = self._files_by_id[file_id]
        name = item['name']
        filetype = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
        mimetype = {
            'm4a': 'audio/mp4',
            'mp3': 'audio/mpeg',
            'wav': 'audio/wav',
            'csv': 'text/csv',
            'txt': 'text/plain',
        }.get(filetype, 'application/octet-stream')
        return {
            'id': file_id,
            'name': name,
            'size': len(item['data']),
            'mode': 'hosted',
            'mimetype': mimetype,
            'filetype': filetype,
            'url_private_download': f'{self._origin}/files-pri/{file_id}',
        }

    # ── Server side ──────────────────────────────────────

    def _chat_of(self, channel: str) -> str:
        return channel.removeprefix(DM_PREFIX)

    async def _socket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self._sockets.append(socket)
        self.connections += 1
        await socket.send_json({
            'type': 'hello',
            'num_connections': len(self._sockets),
            'connection_info': {'app_id': 'A0APP0001'},
            'debug_info': {'approximate_connection_time': 18060},
        })
        async for message in socket:
            if message.type == WSMsgType.TEXT:
                self.acks.append(json.loads(message.data)['envelope_id'])
        self._sockets.remove(socket)
        return socket

    async def _api(self, request: web.Request) -> web.Response:
        method = request.match_info['method']
        logger.info('slack api %s', method)
        token = request.headers.get('Authorization', '')
        wanted = (
            self.app_token
            if method == 'apps.connections.open'
            else self.bot_token
        )
        if token != f'Bearer {wanted}':
            error = (
                'invalid_auth'
                if method == 'apps.connections.open'
                else 'token_expired'
            )
            logger.info('slack api %s refused: %s', method, error)
            return web.json_response({'ok': False, 'error': error})
        if request.content_type == 'application/json':
            # These two are documented as form-encoded only.
            if method in ('files.getUploadURLExternal', 'files.info'):
                error = {'ok': False, 'error': 'invalid_arguments'}
                logger.info('slack api %s refused: invalid_arguments', method)
                return web.json_response(error)
            body = await request.json()
        else:
            body = dict(await request.post())
        handler = getattr(self, '_' + method.replace('.', '_'), None)
        if handler is None:
            logger.info('slack api %s refused: unknown_method', method)
            return web.json_response({'ok': False, 'error': 'unknown_method'})
        answer = handler(body)
        if not answer.get('ok', True):
            logger.info('slack api %s refused: %s', method, answer.get('error'))
        return web.json_response(answer)

    def _auth_test(self, body: dict) -> dict:
        return {'ok': True, 'user_id': BOT_ID, 'team_id': 'T0TEAM001'}

    def _apps_connections_open(self, body: dict) -> dict:
        origin = self.public_origin or self._origin
        ws = origin.replace('http://', 'ws://')
        return {'ok': True, 'url': f'{ws}/socket?ticket=t1'}

    def _check_text(self, body: dict) -> str | None:
        if body.get('channel') not in self._channels:
            return 'channel_not_found'
        text = body.get('markdown_text')
        if not text:
            return 'no_text'
        return 'msg_too_long' if len(text) > 12000 else None

    def _post_card(self, body: dict) -> dict:
        channel = body.get('channel')
        if channel not in self._channels:
            return {'ok': False, 'error': 'channel_not_found'}
        if not body.get('text'):
            return {'ok': False, 'error': 'no_text'}
        buttons = next(
            b['elements'] for b in body['blocks'] if b['type'] == 'actions'
        )
        ids = {b['action_id'] for b in buttons}
        if len(ids) != len(buttons) or len(buttons) > 25:
            return {'ok': False, 'error': 'invalid_blocks'}
        labels = [b['text']['text'] for b in buttons]
        if any(len(label) > 75 for label in labels):
            return {'ok': False, 'error': 'invalid_blocks'}
        ts = f'1700000001.{next(self._ids):06d}'
        card_id = buttons[0]['value'].split(':')[0]
        self._card_messages[card_id] = {
            'channel': channel,
            'ts': ts,
            'buttons': buttons,
        }
        # Below the task's name, which has its own line.
        section = body['blocks'][0]['text']['text']
        self.card_bodies.append(section.split('\n', 1)[1])
        self.record_card(self._chat_of(channel), card_id, labels)
        return {'ok': True, 'channel': channel, 'ts': ts}

    def _settle_card(self, body: dict) -> dict:
        for card in self._card_messages.values():
            if (card['channel'], card['ts']) == (body['channel'], body['ts']):
                context = body['blocks'][-1]['elements'][0]['text']
                self.settled.append(context)
                return {'ok': True, 'ts': card['ts']}
        return {'ok': False, 'error': 'message_not_found'}

    def _chat_postMessage(self, body: dict) -> dict:
        if 'blocks' in body:
            return self._post_card(body)
        if error := self._check_text(body):
            return {'ok': False, 'error': error}
        channel, text = body['channel'], body['markdown_text']
        ts = f'1700000001.{next(self._ids):06d}'
        self.messages.setdefault(channel, []).append({
            'ts': ts,
            'text': text,
            'thread_ts': body.get('thread_ts', ''),
            'edits': 0,
        })
        if text not in texts.WORKING:
            self.record_text(self._chat_of(channel), text)
            logger.info('slack postMessage %s: recorded %r', channel, text[:80])
        else:
            logger.info(
                'slack postMessage %s: skipped placeholder %r',
                channel,
                text,
            )
        return {'ok': True, 'channel': channel, 'ts': ts}

    def _chat_update(self, body: dict) -> dict:
        if 'blocks' in body:
            return self._settle_card(body)
        if error := self._check_text(body):
            return {'ok': False, 'error': error}
        channel = body['channel']
        for message in self.messages.get(channel, []):
            if message['ts'] == body.get('ts'):
                message['text'] = body['markdown_text']
                message['edits'] += 1
                self.record_text(self._chat_of(channel), message['text'])
                logger.info(
                    'slack update %s ts=%s: recorded %r',
                    channel,
                    message['ts'],
                    message['text'][:80],
                )
                return {'ok': True, 'ts': message['ts']}
        return {'ok': False, 'error': 'message_not_found'}

    def _files_info(self, body: dict) -> dict:
        if body.get('file') not in self._files_by_id:
            return {'ok': False, 'error': 'file_not_found'}
        return {'ok': True, 'file': self.file_object(body['file'])}

    def _files_getUploadURLExternal(self, body: dict) -> dict:
        length = int(body.get('length') or 0)
        if not body.get('filename') or length < 1:
            return {'ok': False, 'error': 'invalid_arguments'}
        file_id = f'F{next(self._ids):08d}'
        self._uploads[file_id] = {'name': body['filename'], 'length': length}
        return {
            'ok': True,
            'file_id': file_id,
            'upload_url': f'{self._origin}/upload/{file_id}',
        }

    def _files_completeUploadExternal(self, body: dict) -> dict:
        channel = body.get('channel_id')
        if channel not in self._channels:
            return {'ok': False, 'error': 'channel_not_found'}
        for item in body['files']:
            upload = self._uploads.pop(item['id'], None)
            if upload is None or 'data' not in upload:
                return {'ok': False, 'error': 'file_not_found'}
            self.record_file(
                self._chat_of(channel), upload['name'], upload['data']
            )
        return {'ok': True, 'files': body['files']}

    async def _upload(self, request: web.Request) -> web.Response:
        upload = self._uploads.get(request.match_info['file_id'])
        data = await request.read()
        if upload is None or len(data) != upload['length']:
            return web.Response(status=400)
        upload['data'] = data
        return web.Response(text=f'OK - {len(data)}')

    async def _download(self, request: web.Request) -> web.Response:
        if request.headers.get('Authorization') != f'Bearer {self.bot_token}':
            return web.Response(status=403)
        item = self._files_by_id[request.match_info['file_id']]
        return web.Response(body=item['data'])
