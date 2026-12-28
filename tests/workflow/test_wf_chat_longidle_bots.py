"""The whole chat manager on each real adapter against its stand-in:
a message and a task report after the connection dropped and came back,
and a bot stopped for good shown in the settings API."""

import asyncio
from datetime import UTC, datetime, timedelta
import time

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import config
from app.chat_channels import (
    actions,
    conversation,
    manager as manager_module,
    watch,
)
from app.chat_channels.manager import chat_manager
from app.models.chat_channel import ChatBinding, ChatWatch
from tests.e2e import (
    chat_standin_dingtalk as ding_si,
    chat_standin_feishu as fei_si,
    chat_standin_slack as sla_si,
    chat_standin_wecom as we_si,
)
from tests.workflow import test_wf_chat_channels as base

pytestmark = pytest.mark.workflow

USER = 'acme-user'
WAIT_S = 15.0


class BotCase:
    """One platform's stand-in with the few differences tests need."""

    name: str
    secret_field: str

    def __init__(self, monkeypatch):
        monkeypatch.setattr(config, 'DEMO_MODE', True)
        self.monkeypatch = monkeypatch
        self.server = self._make()
        self.server.start()
        self.route()
        self._after = 0

    def _make(self):
        raise NotImplementedError

    def route(self):
        raise NotImplementedError

    def say(self, text):
        raise NotImplementedError

    @property
    def chat(self) -> str:
        raise NotImplementedError

    def texts(self) -> list[str]:
        raise NotImplementedError

    def drop(self):
        self.server.drop()

    @property
    def connections(self) -> int:
        raise NotImplementedError

    def credentials(self) -> dict[str, str]:
        return dict(self.server.credentials)

    def wrong_credentials(self) -> dict[str, str]:
        values = self.credentials()
        values[self.secret_field] = 'wrong-secret'
        return values

    def fresh_texts(self, after: int) -> list[str]:
        return self.texts()[after:]

    def stop(self):
        self.server.stop()


class WeComCase(BotCase):
    name = 'wecom'
    secret_field = 'secret'

    def _make(self):
        return we_si.WeComStandIn()

    def route(self):
        self.monkeypatch.setenv('VIBE_WECOM_API_URL', self.server.url)

    def say(self, text):
        self.server.deliver(USER, text=text)

    @property
    def chat(self):
        return USER

    def texts(self):
        return self.server.texts(USER)

    @property
    def connections(self):
        return self.server.subscriptions


class SlackCase(BotCase):
    name = 'slack'
    secret_field = 'app_token'

    def _make(self):
        return sla_si.SlackStandIn()

    def route(self):
        self.monkeypatch.setenv('VIBE_SLACK_API_URL', self.server.url)

    def say(self, text):
        self.server.deliver(USER, text=text)

    @property
    def chat(self):
        return f'{sla_si.DM_PREFIX}{USER}'

    def texts(self):
        return self.server.texts(USER)

    @property
    def connections(self):
        return self.server.connections


class FeishuCase(BotCase):
    name = 'feishu'
    secret_field = 'app_secret'

    def _make(self):
        return fei_si.FeishuStandIn()

    def route(self):
        self.monkeypatch.setenv('VIBE_FEISHU_API_URL', self.server.url)

    def say(self, text):
        self.server.say(text)

    @property
    def chat(self):
        return fei_si.USER

    def texts(self):
        return self.server.shown(self.chat)

    @property
    def connections(self):
        return self.server.connections


class DingTalkCase(BotCase):
    name = 'dingtalk'
    secret_field = 'client_secret'

    def _make(self):
        return ding_si.DingTalkStandIn()

    def route(self):
        self.monkeypatch.setenv('VIBE_DINGTALK_API_URL', self.server.url)

    def say(self, text):
        self.server.deliver(USER, text=text)

    @property
    def chat(self):
        return USER

    def texts(self):
        return self.server.texts(self.chat)

    @property
    def connections(self):
        return self.server.connections


CASES = [WeComCase, FeishuCase, DingTalkCase, SlackCase]


async def _until(predicate, timeout: float = WAIT_S):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if asyncio.iscoroutine(value):
            value = await value
        if value:
            return value
        assert time.monotonic() < deadline, 'condition not reached'
        await asyncio.sleep(0.05)


@pytest.fixture(params=CASES, ids=lambda c: c.name)
async def case(
    request,
    monkeypatch,
    async_engine,
    async_db_session,
    authenticated_client,
    test_user,
):
    item = request.param(monkeypatch)
    test_user.role = 'admin'
    await async_db_session.commit()
    maker = async_sessionmaker(async_engine, expire_on_commit=False)
    monkeypatch.setattr(manager_module, 'async_session', maker)
    monkeypatch.setattr(actions, 'async_session', maker)
    monkeypatch.setattr(conversation, 'new_session', base.ScriptedSession)
    base.ScriptedSession.prompts = []
    saved = await authenticated_client.put(
        f'/api/chat-channels/{item.name}',
        json={'credentials': item.credentials()},
    )
    assert saved.status_code == 200, saved.text
    await _until(lambda: chat_manager.status(item.name)[0] == 'connected')
    yield item, authenticated_client, maker, test_user
    await base._drain()
    await chat_manager.stop()
    item.stop()


async def test_a_message_and_a_task_report_arrive_after_a_drop(case):
    item, client, maker, test_user = case
    code = (
        await client.post(f'/api/chat-channels/{item.name}/bind-code')
    ).json()['code']
    item.say(code)
    async with maker() as db:
        await _until(
            lambda: db.scalar(
                select(ChatBinding).where(ChatBinding.platform == item.name)
            ),
            timeout=WAIT_S,
        )
    # A normal message is answered.
    item._after = len(item.texts())
    item.say('hello')
    await _until(
        lambda: any('agent reply' in t for t in item.fresh_texts(item._after))
    )

    # A watched task ends hours after the chat last spoke, while the
    # connection has dropped.
    async with maker() as db:
        task = await base._task(db, test_user.id)
        binding = await db.scalar(
            select(ChatBinding).where(ChatBinding.platform == item.name)
        )
        await watch.watch_task(db, binding.id, item.chat, False, task.id)
        row = await db.scalar(
            select(ChatWatch).where(ChatWatch.task_id == task.id)
        )
        row.created_at = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
        task.status = 'completed'
        task.result = 'ACME total 999'
        task.completed_at = datetime.now(UTC).isoformat()
        await db.commit()
        task_id = task.id
    before = item.connections
    item._after = len(item.texts())
    item.drop()
    await _until(lambda: item.connections > before)
    await _until(lambda: chat_manager.status(item.name)[0] == 'connected')

    # The report goes out once the bot is back (the watch loop is not
    # running in this test, so sweep as it does).
    await _until(lambda: _reported(item, task_id, maker))

    # And the next message is answered as usual.
    item._after = len(item.texts())
    item.say('after the drop')
    await _until(
        lambda: any('agent reply' in t for t in item.fresh_texts(item._after))
    )


async def _reported(item: BotCase, task_id: str, maker) -> bool:
    await chat_manager.check_watches()
    await base._drain()
    async with maker() as db:
        row = await db.scalar(
            select(ChatWatch).where(ChatWatch.task_id == task_id)
        )
    return bool(row and row.reported_at)


async def test_a_bot_stopped_for_good_is_shown_as_stopped_with_its_reason(case):
    item, client, maker, test_user = case
    if item.name == 'wecom':
        # Before replacing credentials: the platform evicting the bot is
        # the stop-for-good state of the long connection.
        await _until(lambda: item.server.subscriptions >= 1)
        item.server.evict()
        await _until(
            lambda: chat_manager.status(item.name) == ('stopped', 'replaced')
        )
    saved = await client.put(
        f'/api/chat-channels/{item.name}',
        json={'credentials': item.wrong_credentials()},
    )
    assert saved.status_code == 200, saved.text
    await _until(
        lambda: chat_manager.status(item.name) == ('stopped', 'bad_credentials')
    )
    listed = await client.get('/api/chat-channels')
    entry = next(c for c in listed.json() if c['platform'] == item.name)
    assert (entry['state'], entry['error']) == ('stopped', 'bad_credentials')
