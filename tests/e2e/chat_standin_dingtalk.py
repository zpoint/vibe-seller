"""A local DingTalk: the Stream wire protocol and the robot HTTP API.

It enforces the platform's documented limits, so a test cannot pass by
doing what DingTalk refuses: no file from a group member to the bot, a
``sampleFile`` only in the listed types, a ticket good for one
connection.
"""

import asyncio
from email.parser import BytesParser
from email.policy import default as mime_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit
import uuid
import zipfile

import websockets

from app.chat_channels import texts
from tests.e2e.chat_standin import ChatStandIn

CLIENT_ID = 'ding-acme-test'
CLIENT_SECRET = 'acme-test-secret'
UPLOAD_TYPES = (
    'doc',
    'docx',
    'xls',
    'xlsx',
    'ppt',
    'pptx',
    'zip',
    'pdf',
    'rar',
)
SEND_TYPES = ('xlsx', 'pdf', 'zip', 'rar', 'doc', 'docx')
ROBOT_TOPIC = '/v1.0/im/bot/messages/get'
CARD_TOPIC = '/v1.0/card/instances/callback'
CARD_TEMPLATE = '382e4302-551d-4880-bf29-a30acfab2e71.schema'


def _opened(name: str, data: bytes) -> tuple[str, bytes]:
    """The file as the user sees it: a csv can only travel zipped."""
    if not name.endswith('.csv.zip'):
        return name, data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        inner = archive.namelist()[0]
        return inner, archive.read(inner)


class DingTalkStandIn(ChatStandIn):
    """``sender`` is the staff id, ``group`` the conversation id."""

    platform = 'dingtalk'
    credentials = {'client_id': CLIENT_ID, 'client_secret': CLIENT_SECRET}
    group_files = False
    cards_supported = True

    def __init__(self):
        super().__init__()
        #: Every message the bot posted: (chat id, msgKey, content).
        self.posts: list[tuple[str, str, str]] = []
        #: The bot's answers to pushed frames.
        self.acks: list[dict] = []
        self._loop = asyncio.new_event_loop()
        self._socket = None
        self._server = None
        self._ws_port = 0
        #: False: the app was not granted the card permission.
        self.card_permission = True
        self._tickets: set[str] = set()
        self._tokens: set[str] = set()
        self._media: dict[str, bytes] = {}
        self._downloads: dict[str, bytes] = {}
        #: Where clients reach the socket (a proxy), '' = the real one.
        self.public_ws_url = ''
        #: Connections accepted on the stream, in total.
        self.connections = 0
        self._http = ThreadingHTTPServer(('127.0.0.1', 0), self._handler())

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self._http.server_port}'

    def start(self) -> None:
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

        async def serve():
            return await websockets.serve(self._connection, '127.0.0.1', 0)

        self._server = self._run(serve())
        self._ws_port = self._server.sockets[0].getsockname()[1]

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

    # ── Inbound ──────────────────────────────────────────

    def deliver(
        self, sender, *, text='', group=None, file=None, voice=None
    ) -> None:
        chat = group or f'cidPrivate-{sender}'
        data = {
            'msgId': f'msg{uuid.uuid4().hex}',
            'conversationType': '2' if group else '1',
            'conversationId': chat,
            'senderStaffId': sender,
            'senderId': f'$:LWCP_v1:${sender}',
            'senderNick': 'Alex',
            'robotCode': CLIENT_ID,
            'sessionWebhook': (
                f'{self.url}/robot/sendBySession?session={group or sender}'
            ),
            'sessionWebhookExpiredTime': int((time.time() + 5400) * 1000),
        }
        if voice is not None:
            if group:
                raise ValueError('DingTalk groups do not deliver voice')
            data['msgtype'] = 'audio'
            data['content'] = {
                'recognition': voice,
                'downloadCode': uuid.uuid4().hex,
                'duration': 4000,
            }
        elif file:
            if group:
                raise ValueError('DingTalk group members cannot send files')
            name, content = file
            code = uuid.uuid4().hex
            self._downloads[code] = content
            data['msgtype'] = 'file'
            data['content'] = {'downloadCode': code, 'fileName': name}
        else:
            data['msgtype'] = 'text'
            # The mention of the bot is already removed, its space is not.
            data['text'] = {'content': f' {text}' if group else text}
        self.push('CALLBACK', ROBOT_TOPIC, data)

    def click(self, sender, card_id, choice, *, group=None) -> None:
        # The template names its button component in actionIds; the
        # button's own id comes back in params.
        content = {
            'cardPrivateData': {
                'actionIds': ['single_button_node_example'],
                'params': {'id': str(choice)},
            }
        }
        self.push(
            'CALLBACK',
            CARD_TOPIC,
            {
                'type': 'actionCallback',
                'outTrackId': card_id,
                'userId': sender,
                'userIdType': 1,
                'content': json.dumps(content),
            },
        )

    def _card(self, method: str, body: dict) -> tuple[int, dict]:
        if not self.card_permission:
            return 403, {'code': 'Forbidden.AccessDenied'}
        values = body['cardData']['cardParamMap']
        if any(len(v.encode()) > 1024 for v in values.values()):
            return 400, {'code': 'param.cardData.tooLong'}
        if method == 'PUT':
            shown = values['staticMsgContent'].replace('  \n', '\n')
            self.settled.append(shown.split('\n\n')[-1])
            return 200, {'success': True}
        prefix, _, space = body['openSpaceId'].partition('//')
        kind, _, chat_id = space.partition('.')
        model = {
            'IM_GROUP': 'imGroupOpenDeliverModel',
            'IM_ROBOT': 'imRobotOpenDeliverModel',
        }.get(kind)
        if (
            prefix != 'dtv1.card'
            or model not in body
            or body['cardTemplateId'] != CARD_TEMPLATE
            or body['callbackType'] != 'STREAM'
        ):
            return 400, {'code': 'param.error'}
        buttons = json.loads(values['sys_full_json_obj'])['msgButtons']
        assert all(b['request'] for b in buttons), buttons
        self.card_bodies.append(
            values['staticMsgContent'].replace('  \n', '\n')
        )
        self.record_card(
            chat_id, body['outTrackId'], [b['text'] for b in buttons]
        )
        return 200, {
            'success': True,
            'result': {'deliverResults': [{'success': True}]},
        }

    def push(self, kind: str, topic: str, data: dict) -> None:
        frame = {
            'specVersion': '1.0',
            'type': kind,
            'headers': {
                'topic': topic,
                'messageId': uuid.uuid4().hex,
                'contentType': 'application/json',
            },
            'data': json.dumps(data, ensure_ascii=False),
        }
        # A client can see its connection open before this server's own
        # handler has stored the socket: wait for it rather than push
        # into None.
        deadline = time.monotonic() + 5
        with self._lock:
            while self._socket is None:
                left = deadline - time.monotonic()
                assert left > 0, 'DingTalk stream is not connected'
                self._lock.wait(left)
            socket = self._socket
        self._run(socket.send(json.dumps(frame, ensure_ascii=False)))

    def drop(self) -> None:
        """Close the current stream connection if there is one."""
        with self._lock:
            socket = self._socket
        if socket is not None:
            self._run(socket.close())

    def expire_tokens(self) -> None:
        """Refuse every access token issued so far."""
        self._tokens.clear()

    async def _connection(self, socket):
        ticket = parse_qs(urlsplit(socket.request.path).query).get('ticket')
        if not ticket or ticket[0] not in self._tickets:
            await socket.close(1008)
            return
        self._tickets.discard(ticket[0])
        with self._lock:
            self._socket = socket
            self.connections += 1
            self._lock.notify_all()
        async for raw in socket:
            with self._lock:
                self.acks.append(json.loads(raw))
                self._lock.notify_all()

    # ── The bot's calls ──────────────────────────────────

    def _post(self, chat_id: str, kind: str, content: str) -> None:
        with self._lock:
            self.posts.append((chat_id, kind, content))
        # A message cannot be edited, so progress arrives as one too.
        if content.replace('  \n', '\n') not in texts.WORKING:
            self.record_text(chat_id, content.replace('  \n', '\n'))

    def _send(self, chat_id: str, body: dict) -> tuple[int, dict]:
        if body['robotCode'] != CLIENT_ID:
            return 400, {'code': 'resource.not.found'}
        if len(body['msgParam'].encode()) > 15000:
            return 400, {'code': 'invalidParameter.msgParam.tooLong'}
        param = json.loads(body['msgParam'])
        if body['msgKey'] == 'sampleMarkdown':
            self._post(chat_id, body['msgKey'], param['text'])
        elif body['msgKey'] == 'sampleFile':
            data = self._media.get(param['mediaId'])
            if data is None or param['fileType'] not in SEND_TYPES:
                return 400, {'code': 'invalidParameter.msg.unsupport'}
            self.posts.append((chat_id, body['msgKey'], param['fileName']))
            self.record_file(chat_id, *_opened(param['fileName'], data))
        else:
            return 400, {'code': 'invalidParameter.msgKey.invalid'}
        return 200, {'processQueryKey': uuid.uuid4().hex}

    def _answer(self, method, path, query, headers, raw) -> tuple[int, dict]:
        if path == '/media/upload':
            return self._upload(query, headers, raw)
        body = json.loads(raw)
        if path == '/robot/sendBySession':
            kind = body['msgtype']
            self._post(query['session'][0], kind, body[kind]['text'])
            return 200, {'errcode': 0, 'errmsg': 'ok'}
        if path == '/v1.0/gateway/connections/open':
            given = body.get('clientId'), body.get('clientSecret')
            if given != (CLIENT_ID, CLIENT_SECRET):
                return 401, {'code': 'authFailed', 'message': 'refused'}
            topics = [
                {'type': 'CALLBACK', 'topic': topic}
                for topic in (ROBOT_TOPIC, CARD_TOPIC)
            ]
            if body['subscriptions'] != topics:
                return 400, {'code': 'invalidParameter'}
            ticket = str(uuid.uuid4())
            self._tickets.add(ticket)
            base = self.public_ws_url or f'ws://127.0.0.1:{self._ws_port}'
            return 200, {
                'endpoint': f'{base}/connect',
                'ticket': ticket,
            }
        if path == '/v1.0/oauth2/accessToken':
            given = body.get('appKey'), body.get('appSecret')
            if given != (CLIENT_ID, CLIENT_SECRET):
                return 400, {'code': 'invalidClientIdOrSecret'}
            token = uuid.uuid4().hex
            self._tokens.add(token)
            return 200, {'accessToken': token, 'expireIn': 7200}
        if headers.get('x-acs-dingtalk-access-token') not in self._tokens:
            return 400, {'code': 'InvalidAuthentication'}
        if path in (
            '/v1.0/card/instances',
            '/v1.0/card/instances/createAndDeliver',
        ):
            return self._card(method, body)
        if path == '/v1.0/robot/groupMessages/send':
            return self._send(body['openConversationId'], body)
        if path == '/v1.0/robot/oToMessages/batchSend':
            return self._send(body['userIds'][0], body)
        if path == '/v1.0/robot/messageFiles/download':
            code = body['downloadCode']
            if body['robotCode'] != CLIENT_ID or code not in self._downloads:
                return 400, {'code': 'invalidParameter.downloadCode'}
            return 200, {'downloadUrl': f'{self.url}/files/{code}'}
        return 404, {'code': 'NotFound'}

    def _upload(self, query, headers, raw) -> tuple[int, dict]:
        if query.get('access_token', [''])[0] not in self._tokens:
            return 200, {'errcode': 40014, 'errmsg': 'invalid token'}
        form = BytesParser(policy=mime_policy).parsebytes(
            f'Content-Type: {headers["Content-Type"]}\r\n\r\n'.encode() + raw
        )
        parts = {
            part.get_param('name', header='content-disposition'): part
            for part in form.iter_parts()
        }
        media = parts['media']
        kind = media.get_filename().rsplit('.', 1)[-1].lower()
        is_file = parts['type'].get_payload(decode=True) == b'file'
        if not is_file or kind not in UPLOAD_TYPES:
            return 200, {'errcode': 40004, 'errmsg': 'bad media type'}
        media_id = f'@media{uuid.uuid4().hex}'
        self._media[media_id] = media.get_payload(decode=True)
        return 200, {'errcode': 0, 'errmsg': 'ok', 'media_id': media_id}

    def _handler(self):
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, status, data):
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                code = self.path.removeprefix('/files/')
                found = stand_in._downloads.get(code)
                self._reply(200 if found is not None else 404, found or b'')

            def do_PUT(self):
                self.do_POST()

            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                url = urlsplit(self.path)
                status, body = stand_in._answer(
                    self.command,
                    url.path,
                    parse_qs(url.query),
                    self.headers,
                    raw,
                )
                self._reply(status, json.dumps(body).encode())

            def log_message(self, *args):
                pass

        return Handler
