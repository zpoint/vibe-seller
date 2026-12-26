"""A local WeCom smart-bot service: the long-connection protocol of
developer.work.weixin.qq.com/document/path/101463, plus the encrypted
file download it hands out."""

import asyncio
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
from urllib.parse import quote
import uuid

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import websockets

from tests.e2e.chat_standin import ChatStandIn

BOT_ID = 'aib-acme-test'
SECRET = 'acme-test-secret'
BOT_NAME = 'acme-bot'


def encrypt_media(data: bytes, key: bytes) -> bytes:
    """AES-256-CBC, IV = key[:16], PKCS#7 to 32 bytes."""
    pad = 32 - len(data) % 32
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).encryptor()
    return encryptor.update(data + bytes([pad]) * pad) + encryptor.finalize()


class WeComStandIn(ChatStandIn):
    platform = 'wecom'
    cards_supported = True
    credentials = {'bot_id': BOT_ID, 'secret': SECRET}

    def __init__(self):
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._socket = None
        self._server = None
        self._port = 0
        self._chats: dict[str, str] = {}  # callback req_id -> chat id
        self._uploads: dict[str, dict] = {}
        self._media: dict[str, tuple[str, bytes]] = {}
        self._downloads: dict[str, tuple[str, bytes]] = {}
        #: Successful subscriptions, in total.
        self.subscriptions = 0
        #: Application-level heartbeat pings received, in total.
        self.pings = 0
        self._http = ThreadingHTTPServer(('127.0.0.1', 0), self._handler())

    @property
    def url(self) -> str:
        return f'ws://127.0.0.1:{self._port}'

    def start(self) -> None:
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

        async def serve():
            return await websockets.serve(self._connection, '127.0.0.1', 0)

        self._server = self._run(serve())
        self._port = self._server.sockets[0].getsockname()[1]

    def stop(self) -> None:
        self._http.shutdown()

        async def close():
            self._server.close()
            await self._server.wait_closed()

        self._run(close())
        self._loop.call_soon_threadsafe(self._loop.stop)

    def _run(self, coroutine):
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        return future.result(30)

    # ── Downloads ────────────────────────────────────────

    def _handler(self):
        downloads = self._downloads

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                found = downloads.get(self.path.lstrip('/'))
                if found is None:
                    self.send_error(404)
                    return
                name, data = found
                self.send_response(200)
                self.send_header(
                    'Content-Disposition',
                    f"attachment; filename*=utf-8''{quote(name)}",
                )
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        return Handler

    # ── Inbound ──────────────────────────────────────────

    def deliver(
        self, sender, *, text='', group=None, file=None, voice=None
    ) -> None:
        body = {
            'msgid': uuid.uuid4().hex,
            'aibotid': BOT_ID,
            'chattype': 'group' if group else 'single',
            'from': {'userid': sender},
        }
        if group:
            body['chatid'] = group
        if voice is not None:
            # The smart bot's voice callback: msgtype voice with the
            # platform transcript in voice.content (single chat only).
            body['msgtype'] = 'voice'
            body['voice'] = {'content': voice}
        elif file:
            name, data = file
            key, token = os.urandom(32), uuid.uuid4().hex
            self._downloads[token] = (name, encrypt_media(data, key))
            body['msgtype'] = 'file'
            body['file'] = {
                'url': f'http://127.0.0.1:{self._http.server_port}/{token}',
                'aeskey': base64.b64encode(key).decode().rstrip('='),
            }
        else:
            body['msgtype'] = 'text'
            mention = f'@{BOT_NAME} ' if group else ''
            body['text'] = {'content': mention + text}
        req_id = uuid.uuid4().hex
        self._chats[req_id] = group or sender
        frame = {
            'cmd': 'aibot_msg_callback',
            'headers': {'req_id': req_id},
            'body': body,
        }
        self._run(self._socket.send(json.dumps(frame, ensure_ascii=False)))

    def drop(self) -> None:
        """Close the bot's connection if there is one."""
        socket = self._socket
        if socket is not None:
            self._run(socket.close())

    def evict(self) -> None:
        """A second subscriber took over: the old one hears
        ``disconnected_event`` and is closed, as WeCom does."""
        if self._socket is None:
            return
        frame = {
            'cmd': 'aibot_event_callback',
            'headers': {'req_id': uuid.uuid4().hex},
            'body': {
                'event': {'eventtype': 'disconnected_event'},
            },
        }
        self._run(self._socket.send(json.dumps(frame)))
        self.drop()

    def click(self, sender, card_id, choice, *, group=None) -> None:
        body = {
            'msgid': uuid.uuid4().hex,
            'aibotid': BOT_ID,
            'chattype': 'group' if group else 'single',
            'from': {'userid': sender},
            'msgtype': 'event',
            'event': {
                'eventtype': 'template_card_event',
                'template_card_event': {
                    'card_type': 'button_interaction',
                    'event_key': str(choice),
                    'task_id': card_id,
                },
            },
        }
        if group:
            body['chatid'] = group
        frame = {
            'cmd': 'aibot_event_callback',
            'headers': {'req_id': uuid.uuid4().hex},
            'body': body,
        }
        self._run(self._socket.send(json.dumps(frame, ensure_ascii=False)))

    # ── The bot's commands ───────────────────────────────

    async def _connection(self, socket):
        async for raw in socket:
            frame = json.loads(raw)
            cmd, req_id = frame['cmd'], frame['headers']['req_id']
            body = frame.get('body') or {}
            code, answer = self._command(socket, cmd, req_id, body)
            reply = {
                'headers': {'req_id': req_id},
                'errcode': code,
                'errmsg': 'ok' if not code else 'refused',
            }
            if answer:
                reply['body'] = answer
            await socket.send(json.dumps(reply))

    def _command(self, socket, cmd, req_id, body) -> tuple[int, dict | None]:
        if cmd == 'aibot_subscribe':
            if body != {'bot_id': BOT_ID, 'secret': SECRET}:
                return 40001, None
            self._socket = socket
            self.subscriptions += 1
        elif cmd == 'aibot_respond_msg':
            stream = body['stream']
            if stream['finish']:
                self.record_text(self._chats[req_id], stream['content'])
        elif cmd == 'aibot_send_msg':
            if body['msgtype'] == 'template_card':
                card = body['template_card']
                self.card_bodies.append(card['sub_title_text'])
                self.record_card(
                    body['chatid'],
                    card['task_id'],
                    [b['text'] for b in card['button_list']],
                )
            elif body['msgtype'] == 'file':
                name, data = self._media[body['file']['media_id']]
                self.record_file(body['chatid'], name, data)
            else:
                self.record_text(body['chatid'], body['markdown']['content'])
        elif cmd == 'aibot_respond_update_msg':
            self.settled.append(body['template_card']['sub_title_text'])
        elif cmd == 'aibot_upload_media_init':
            upload = uuid.uuid4().hex
            self._uploads[upload] = {**body, 'chunks': {}}
            return 0, {'upload_id': upload}
        elif cmd == 'aibot_upload_media_chunk':
            data = base64.b64decode(body['base64_data'])
            self._uploads[body['upload_id']]['chunks'][body['chunk_index']] = (
                data
            )
        elif cmd == 'aibot_upload_media_finish':
            upload = self._uploads.pop(body['upload_id'])
            data = b''.join(
                upload['chunks'][i] for i in range(upload['total_chunks'])
            )
            if (
                len(data) != upload['total_size']
                or hashlib.md5(data).hexdigest() != upload['md5']
            ):
                return 40058, None
            media = uuid.uuid4().hex
            self._media[media] = (upload['filename'], data)
            return 0, {'type': upload['type'], 'media_id': media}
        elif cmd == 'ping':
            self.pings += 1
        else:
            return 40099, None
        return 0, None
