"""A local Feishu that speaks the wire protocol of the real one.

The long connection (``/callback/ws/endpoint``, protobuf frames, acks,
ping/pong) and the OpenAPI the bot calls, with the platform's rules
that matter to it: a bearer token, a group bot only hearing messages
that @ it, a file only downloadable under its own message id, cards
updatable only with ``update_multi``.

A private chat's id is its user's open_id, a group's the group name.
"""

import asyncio
import itertools
import json
import socket
import threading
import time
import uuid

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect
import uvicorn

from app.chat_channels import feishu_frame, texts
from tests.e2e.chat_standin import ChatStandIn

APP_ID = 'cli_standin'
APP_SECRET = 'standin-secret'
BOT_OPEN_ID = 'ou_bot'
USER = 'ou_user'
GROUP = 'oc_group'
SERVICE_ID = 7
_TOKEN = 't-standin'


def _error(code: int, msg: str, status: int = 400) -> JSONResponse:
    return JSONResponse({'code': code, 'msg': msg}, status_code=status)


def _ok(data: dict | None = None, **top) -> JSONResponse:
    return JSONResponse({'code': 0, 'msg': 'ok', 'data': data or {}, **top})


class FeishuStandIn(ChatStandIn):
    """One app and its bot; any number of users and groups."""

    platform = 'feishu'
    cards_supported = True
    credentials = {'app_id': APP_ID, 'app_secret': APP_SECRET}

    def __init__(self, *, may_read_group: bool = True):
        super().__init__()
        #: Whether the app holds ``im:message.group_msg``.
        self.may_read_group = may_read_group
        #: Every message in both chats, user's and bot's, by id.
        self.messages: dict[str, dict] = {}
        #: ``(message_id, content)`` of every card update, in order.
        self.updates: list[tuple[str, str]] = []
        self.acks: list[feishu_frame.Frame] = []
        self.pings = 0
        self.uploads: dict[str, tuple[str, str, bytes]] = {}
        self.resources: dict[tuple[str, str], tuple[str, bytes]] = {}
        self._ids = itertools.count(1)
        self._socket: WebSocket | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._url = ''
        self._chats: set[str] = set()
        #: card id -> (message id, each button's callback value).
        self._buttons: dict[str, tuple[str, list[dict]]] = {}
        #: The tenant token currently issued; rotate_token() invalidates it.
        self.token = _TOKEN
        #: Where clients reach this stand-in (a proxy), '' = its own URL.
        self.public_url = ''
        #: Connections accepted on the long connection, in total.
        self.connections = 0

    # ── Lifecycle ────────────────────────────────────────

    @property
    def url(self) -> str:
        return self._url

    def start(self) -> None:
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        self._url = f'http://127.0.0.1:{listener.getsockname()[1]}'
        self._server = uvicorn.Server(
            uvicorn.Config(
                self._app(),
                # The process's loggers are not the stand-in's to set.
                log_config=None,
                lifespan='off',
                ws='websockets-sansio',
            )
        )
        self._thread = threading.Thread(
            target=self._server.run,
            kwargs={'sockets': [listener]},
            daemon=True,
        )
        self._thread.start()
        self.until(lambda: self._server.started)

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)

    def until(self, ready, timeout: float = 10.0):
        """Block until ``ready()`` is truthy and return it."""
        deadline = time.monotonic() + timeout
        while not (value := ready()):
            if time.monotonic() > deadline:
                raise TimeoutError('the stand-in waited in vain')
            time.sleep(0.02)
        return value

    @property
    def connected(self) -> bool:
        return self._socket is not None

    # ── The user's side ──────────────────────────────────

    def deliver(
        self, sender, *, text='', group=None, file=None, voice=False
    ) -> None:
        if voice:
            self.send_user_audio(sender=sender, group=group)
            return
        if not file:
            self.say(text, sender=sender, group=group)
            return
        sent = self.send_user_file(*file, sender=sender, group=group)
        if group:
            # A file cannot carry an @, so a group member hands it to
            # the bot by replying to it with one.
            self.say('', sender=sender, group=group, parent_id=sent)

    def send_user_audio(
        self,
        *,
        sender: str = USER,
        group: str | None = None,
    ) -> str:
        """*sender* sends a voice message (audio: file_key + duration)."""
        key = f'audio_{next(self._ids)}'
        return self._user_message(
            'audio',
            {'file_key': key, 'duration': 2000},
            sender=sender,
            group=group,
            mentions=[],
        )

    def say(
        self,
        text: str,
        *,
        sender: str = USER,
        group: str | None = None,
        mention: bool = True,
        parent_id: str = '',
        parts: int = 1,
    ) -> str:
        """*sender* types *text*; returns the message id."""
        mentions = []
        if group and mention:
            text = f'@_user_1 {text}'
            mentions = [
                {
                    'key': '@_user_1',
                    'id': {'open_id': BOT_OPEN_ID},
                    'name': 'Seller Bot',
                }
            ]
        return self._user_message(
            'text',
            {'text': text},
            sender=sender,
            group=group,
            mentions=mentions,
            parent_id=parent_id,
            parts=parts,
        )

    def send_user_file(
        self,
        name: str,
        data: bytes,
        *,
        sender: str = USER,
        group: str | None = None,
    ) -> str:
        """*sender* attaches a file (which cannot carry an @)."""
        key = f'file_{next(self._ids)}'
        return self._user_message(
            'file',
            {'file_key': key, 'file_name': name},
            sender=sender,
            group=group,
            mentions=[],
            resource=(key, name, data),
        )

    def _user_message(
        self,
        msg_type: str,
        content: dict,
        *,
        sender: str,
        group: str | None,
        mentions: list,
        parent_id: str = '',
        resource: tuple[str, str, bytes] | None = None,
        parts: int = 1,
    ) -> str:
        # Unique across stand-ins, as Feishu's are: receivers drop repeats.
        message_id = f'om_{uuid.uuid4().hex}'
        chat_id = group or sender
        self._chats.add(chat_id)
        message = {
            'message_id': message_id,
            'chat_id': chat_id,
            'chat_type': 'group' if group else 'p2p',
            'message_type': msg_type,
            'content': json.dumps(content, ensure_ascii=False),
        }
        if mentions:
            message['mentions'] = mentions
        if parent_id:
            message['parent_id'] = parent_id
        self.messages[message_id] = {
            **message,
            'from': 'user',
            'sender': sender,
        }
        if resource:
            key, name, data = resource
            self.resources[message_id, key] = (name, data)
        # A group bot is only told of messages that @ it.
        if not group or mentions:
            self.push(self.event(message, sender), parts=parts)
        return message_id

    def click(self, sender, card_id, choice, *, group=None) -> None:
        """A ``card.action.trigger`` callback, field for field as in
        open.feishu.cn/document/feishu-cards/card-callback-communication
        (the link-preview fields aside)."""
        message_id, values = self._buttons[card_id]
        self.push(
            click_callback(sender, message_id, group or sender, values[choice])
        )

    def event(self, message: dict, sender: str) -> dict:
        return {
            'schema': '2.0',
            'header': {
                'event_id': f'ev_{message["message_id"]}',
                'event_type': 'im.message.receive_v1',
                'app_id': APP_ID,
            },
            'event': {
                'sender': {
                    'sender_id': {'open_id': sender},
                    'sender_type': 'user',
                },
                'message': message,
            },
        }

    def push(self, event: dict, *, parts: int = 1) -> None:
        """Deliver *event* over the long connection, maybe fragmented."""
        self.until(lambda: self._socket)
        payload = json.dumps(event, ensure_ascii=False).encode()
        size = len(payload) // parts + 1
        number = next(self._ids)
        for seq in range(parts):
            frame = feishu_frame.Frame(
                seq_id=number,
                log_id=number,
                service=SERVICE_ID,
                method=feishu_frame.DATA,
                headers={
                    'type': 'event',
                    'message_id': f'push_{number}',
                    'sum': str(parts),
                    'seq': str(seq),
                    'trace_id': f'trace_{number}',
                },
                payload=payload[seq * size : (seq + 1) * size],
            )
            asyncio.run_coroutine_threadsafe(
                self._socket.send_bytes(feishu_frame.encode(frame)),
                self._loop,
            ).result(timeout=10)

    def disconnect(self) -> None:
        """Drop the long connection from the platform's side."""
        asyncio.run_coroutine_threadsafe(
            self._socket.close(), self._loop
        ).result(timeout=10)

    def drop(self) -> None:
        """Close the current connection if there is one."""
        socket = self._socket
        if socket is not None:
            asyncio.run_coroutine_threadsafe(socket.close(), self._loop).result(
                timeout=10
            )

    def rotate_token(self) -> None:
        """Issue a new tenant token; the old one is refused from now on."""
        self.token = f't-{uuid.uuid4().hex[:12]}'

    # ── What the bot said ────────────────────────────────

    def shown(self, chat_id: str) -> list[str]:
        """The markdown each of the bot's cards shows now."""
        return [
            _markdown(m['content'])
            for m in list(self.messages.values())
            if m['from'] == 'bot'
            and m['chat_id'] == chat_id
            and m['message_type'] == 'interactive'
        ]

    def _said(self, chat_id: str, message_id: str, content: str) -> None:
        """Record what a card now says, unless it is the placeholder."""
        elements = json.loads(content)['body']['elements']
        buttons = [e for e in elements if e['tag'] == 'button']
        if buttons:
            self.card_bodies.append(elements[0]['content'])
            values = [b['behaviors'][0]['value'] for b in buttons]
            self._buttons[values[0]['card']] = (message_id, values)
            self.record_card(
                chat_id,
                values[0]['card'],
                [b['text']['content'] for b in buttons],
            )
        elif any(message_id == shown for shown, _ in self._buttons.values()):
            # A clicked card settling: its last line says what was picked.
            self.settled.append(elements[-1]['content'])
        elif (text := _markdown(content)) not in texts.WORKING:
            self.record_text(chat_id, text)

    # ── The platform's side ──────────────────────────────

    def _app(self) -> Starlette:
        api = '/open-apis'
        return Starlette(
            routes=[
                Route(
                    '/callback/ws/endpoint', self._endpoint, methods=['POST']
                ),
                WebSocketRoute('/ws', self._ws),
                Route(
                    f'{api}/auth/v3/tenant_access_token/internal',
                    self._tenant_token,
                    methods=['POST'],
                ),
                Route(f'{api}/bot/v3/info', self._bot_info),
                Route(f'{api}/im/v1/messages', self._create, methods=['POST']),
                Route(
                    f'{api}/im/v1/messages/{{message_id}}/reply',
                    self._reply,
                    methods=['POST'],
                ),
                Route(
                    f'{api}/im/v1/messages/{{message_id}}',
                    self._message,
                    methods=['GET', 'PATCH'],
                ),
                Route(
                    f'{api}/im/v1/messages/{{message_id}}/resources/{{key}}',
                    self._resource,
                ),
                Route(f'{api}/im/v1/files', self._upload, methods=['POST']),
            ]
        )

    async def _endpoint(self, request: Request) -> Response:
        body = await request.json()
        if (body.get('AppID'), body.get('AppSecret')) != (APP_ID, APP_SECRET):
            return _error(10003, 'invalid app', 200)
        url = (self.public_url or self.url).replace('http://', 'ws://')
        return _ok({
            'URL': f'{url}/ws?device_id=d1&service_id={SERVICE_ID}',
            'ClientConfig': {'PingInterval': 1},
        })

    async def _ws(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._loop = asyncio.get_running_loop()
        self._socket = websocket
        self.connections += 1
        try:
            while True:
                data = await websocket.receive_bytes()
                frame = feishu_frame.decode(data)
                if frame.method == feishu_frame.DATA:
                    self.acks.append(frame)
                    continue
                self.pings += 1
                pong = feishu_frame.Frame(
                    service=SERVICE_ID, headers={'type': 'pong'}
                )
                await websocket.send_bytes(feishu_frame.encode(pong))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if self._socket is websocket:
                self._socket = None

    async def _tenant_token(self, request: Request) -> Response:
        body = await request.json()
        if body != {'app_id': APP_ID, 'app_secret': APP_SECRET}:
            return _error(10014, 'app secret invalid', 200)
        return JSONResponse({
            'code': 0,
            'msg': 'ok',
            'tenant_access_token': self.token,
            'expire': 7200,
        })

    def _refused(self, request: Request) -> Response | None:
        if request.headers.get('authorization') != f'Bearer {self.token}':
            return _error(99991663, 'invalid access token', 401)
        return None

    async def _bot_info(self, request: Request) -> Response:
        return self._refused(request) or JSONResponse({
            'code': 0,
            'msg': 'ok',
            'bot': {'open_id': BOT_OPEN_ID},
        })

    def _post(self, chat_id: str, body: dict) -> Response:
        msg_type, content = body['msg_type'], json.loads(body['content'])
        if msg_type == 'interactive' and not content['config']['update_multi']:
            return _error(230099, 'card is not shared')
        if msg_type == 'file' and content['file_key'] not in self.uploads:
            return _error(230001, 'unknown file_key')
        message_id = f'om_{next(self._ids)}'
        self.messages[message_id] = {
            'from': 'bot',
            'message_id': message_id,
            'chat_id': chat_id,
            'message_type': msg_type,
            'content': body['content'],
        }
        if msg_type == 'interactive':
            self._said(chat_id, message_id, body['content'])
        elif msg_type == 'file':
            _, name, data = self.uploads[content['file_key']]
            self.record_file(chat_id, name, data)
        return _ok({'message_id': message_id})

    async def _create(self, request: Request) -> Response:
        body = await request.json()
        if (
            request.query_params.get('receive_id_type') != 'chat_id'
            or body['receive_id'] not in self._chats
        ):
            return _error(230001, 'unknown receive_id')
        return self._refused(request) or self._post(body['receive_id'], body)

    async def _reply(self, request: Request) -> Response:
        original = self.messages.get(request.path_params['message_id'])
        if original is None:
            return _error(230001, 'unknown message_id')
        return self._refused(request) or self._post(
            original['chat_id'], await request.json()
        )

    async def _message(self, request: Request) -> Response:
        if refused := self._refused(request):
            return refused
        message_id = request.path_params['message_id']
        message = self.messages.get(message_id)
        if message is None:
            return _error(230001, 'unknown message_id')
        if request.method == 'PATCH':
            if (
                message['from'] != 'bot'
                or message['message_type'] != 'interactive'
            ):
                return _error(230001, 'only its own cards can be updated')
            content = (await request.json())['content']
            message['content'] = content
            self.updates.append((message_id, content))
            self._said(message['chat_id'], message_id, content)
            return _ok()
        if 'chat_type' in message and message['chat_type'] == 'group':
            if not self.may_read_group:
                return _error(230027, 'lack of necessary permissions')
        return _ok({
            'items': [
                {
                    'message_id': message_id,
                    'msg_type': message['message_type'],
                    'body': {'content': message['content']},
                }
            ]
        })

    async def _resource(self, request: Request) -> Response:
        if refused := self._refused(request):
            return refused
        found = self.resources.get((
            request.path_params['message_id'],
            request.path_params['key'],
        ))
        if found is None or request.query_params.get('type') not in (
            'file',
            'image',
        ):
            return _error(234003, 'resource does not belong to the message')
        return Response(found[1], media_type='application/octet-stream')

    async def _upload(self, request: Request) -> Response:
        if refused := self._refused(request):
            return refused
        form = await request.form()
        data = await form['file'].read()
        if not data:
            return _error(234010, 'empty file')
        key = f'file_up_{next(self._ids)}'
        self.uploads[key] = (form['file_type'], form['file_name'], data)
        return _ok({'file_key': key})


def click_callback(
    sender: str, message_id: str, chat_id: str, value: dict
) -> dict:
    """The documented body of a button click; *value* is the button's own
    callback value, echoed."""
    return {
        'schema': '2.0',
        'header': {
            'event_id': uuid.uuid4().hex,
            'token': 'verification-token',
            'create_time': str(time.time_ns() // 1000),
            'event_type': 'card.action.trigger',
            'tenant_key': 'tenant-standin',
            'app_id': APP_ID,
        },
        'event': {
            # ``user_id`` needs a permission the app does not ask for.
            'operator': {
                'tenant_key': 'tenant-standin',
                'open_id': sender,
                'union_id': f'on_{sender}',
            },
            'token': f'c-{uuid.uuid4().hex}',
            'action': {
                'value': value,
                'tag': 'button',
                'timezone': 'Asia/Shanghai',
            },
            'host': 'im_message',
            'context': {
                'open_message_id': message_id,
                'open_chat_id': chat_id,
            },
        },
    }


def _markdown(content: str) -> str:
    return json.loads(content)['body']['elements'][0]['content']
