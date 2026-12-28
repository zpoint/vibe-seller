"""A refused outgoing message (missing send permission) is shown on the
channel's settings row and cleared once a later send succeeds."""

import asyncio
from types import SimpleNamespace

import pytest

from app.chat_channels import delivery, manager as manager_module
from app.chat_channels.base import (
    SEND_PERMISSION_DENIED,
    Attachment,
    Card,
    ChatAdapter,
    Inbound,
    SendRefused,
)
from app.chat_channels.dingtalk import DingTalkAdapter, DingTalkError
from app.chat_channels.feishu import FeishuAdapter, FeishuError
from app.chat_channels.manager import ChatManager
from app.chat_channels.slack import SlackAdapter, SlackError
from app.chat_channels.wecom import WeComAdapter

pytestmark = pytest.mark.unit

INBOUND = Inbound(
    message_id='m1',
    sender_id='u1',
    chat_id='c1',
    is_group=False,
    text='hello',
    reply_to='r1',
)


async def _feishu_send(*args, **kwargs):
    raise FeishuError(
        99991672,
        'Access denied. One of the following '
        'scopes is required: [im:message:send_as_bot]',
        400,
    )


async def _slack_send(*args, **kwargs):
    raise SlackError('chat.postMessage', 'missing_scope')


async def _dingtalk_send(*args, **kwargs):
    raise DingTalkError(
        '/v1.0/robot/oToMessages/batchSend: HTTP 403 '
        'Forbidden.AccessDenied.AccessTokenPermissionDenied'
    )


@pytest.mark.asyncio
async def test_feishu_send_permission_error_is_refused():
    adapter = FeishuAdapter({'app_id': 'a', 'app_secret': 'b'})
    adapter._call = _feishu_send
    with pytest.raises(SendRefused) as refused:
        await adapter.send('c1', False, 'hello')
    assert refused.value.code == SEND_PERMISSION_DENIED


@pytest.mark.asyncio
async def test_slack_missing_scope_is_refused():
    adapter = SlackAdapter({'bot_token': 'b', 'app_token': 'a'})
    adapter._api = _slack_send
    with pytest.raises(SendRefused) as refused:
        await adapter.send('c1', False, 'hello')
    assert refused.value.code == SEND_PERMISSION_DENIED


@pytest.mark.asyncio
async def test_dingtalk_access_denied_is_refused():
    adapter = DingTalkAdapter({'client_id': 'i', 'client_secret': 's'})
    adapter._api = _dingtalk_send
    with pytest.raises(SendRefused) as refused:
        await adapter.send('u1', False, 'hello')
    assert refused.value.code == SEND_PERMISSION_DENIED


@pytest.mark.asyncio
async def test_wecom_forbidden_errcode_is_refused():
    adapter = WeComAdapter({'bot_id': 'b', 'secret': 's'})

    async def fake_frame(cmd, body=None, req_id=None):
        adapter._acks[req_id].set_result({
            'errcode': 48002,
            'errmsg': 'api forbidden',
        })

    adapter._frame = fake_frame
    with pytest.raises(SendRefused) as refused:
        await adapter.send('c1', False, 'hello')
    assert refused.value.code == SEND_PERMISSION_DENIED


class _FakeAdapter(ChatAdapter):
    platform = 'fake'
    fields = ()
    reply_window = 60

    def __init__(self, credentials):
        super().__init__(credentials)
        self.send_error: Exception | None = None

    async def run(self, on_ready, on_message):
        on_ready()
        await asyncio.Event().wait()

    async def reply(self, message, text, *, final):
        await self.send(message.chat_id, message.is_group, text)

    async def send(self, chat_id, is_group, text):
        if self.send_error:
            raise self.send_error

    async def download(self, attachment: Attachment) -> bytes:
        return b''

    async def send_file(self, chat_id, is_group, name, data):
        await self.send(chat_id, is_group, name)

    async def send_question(self, chat_id, is_group, card: Card) -> bool:
        return False


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, model, key):
        return SimpleNamespace(credentials_enc='encrypted')


@pytest.mark.asyncio
async def test_manager_shows_and_clears_a_refused_send(monkeypatch):
    monkeypatch.setattr(manager_module, 'async_session', lambda: _Session())
    monkeypatch.setattr(
        manager_module, 'decrypt_password', lambda value: '{"ok": "1"}'
    )
    monkeypatch.setattr(manager_module, 'ADAPTERS', {'fake': _FakeAdapter})
    manager = ChatManager()
    await manager.restart('fake')
    try:
        for _ in range(50):
            if manager.status('fake')[0] == 'connected':
                break
            await asyncio.sleep(0.01)
        assert manager.status('fake') == ('connected', None)
        channel = manager._channels['fake']
        adapter = channel.adapter
        adapter.send_error = SendRefused(
            SEND_PERMISSION_DENIED, 'missing scope'
        )
        with pytest.raises(SendRefused):
            await delivery.post(adapter, 'c1', False, 'hello')
        assert manager.status('fake') == ('connected', SEND_PERMISSION_DENIED)
        adapter.send_error = None
        await delivery.post(adapter, 'c1', False, 'hello again')
        assert manager.status('fake') == ('connected', None)
    finally:
        await manager.disconnect('fake')


@pytest.mark.asyncio
async def test_other_send_errors_do_not_mark_the_row():
    manager = ChatManager()
    channel = manager_module._Channel(_FakeAdapter({}))
    channel.state = 'connected'
    manager._channels['fake'] = channel
    channel.adapter.send_error = RuntimeError('network down')
    with pytest.raises(RuntimeError):
        await delivery.post(channel.adapter, 'c1', False, 'hello')
    assert manager.status('fake') == ('connected', None)
