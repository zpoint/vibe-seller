"""One process per turn, no more than ten turns, nothing left behind."""

import asyncio
import contextlib
import os
from pathlib import Path

import pytest

from app.ai.claude_backend_manager import agent_manager
from app.chat_channels import conversation, texts
from app.chat_channels.agent import new_session
from app.chat_channels.manager import chat_manager
from app.chat_channels.slots import MAX_CHATS
from tests.workflow import test_wf_chat_channels as base

pytestmark = pytest.mark.workflow

_message, _sweep, _task = base._message, base._sweep, base._task
_drain, chat, events = base._drain, base.chat, base.events

#: A CLI that answers, then ignores the end of its input.
_STAYS = """
import json, sys, time
sys.stdin.readline()
print(json.dumps({'type': 'result', 'result': 'done'}), flush=True)
time.sleep(600)
"""


class Waiting:
    """A chat agent whose turns end when the test says."""

    release: asyncio.Event
    asked: list[str]

    def __init__(self, key, **_):
        self._task = None
        self.running = True

    async def ask(self, prompt: str) -> str:
        self.asked.append(prompt.rsplit('\n\n', 1)[-1])
        await self.release.wait()
        return 'answered'

    async def stop(self):
        pass


async def _link(client, adapter, sender: str) -> None:
    code = (await client.post('/api/chat-channels/fake/bind-code')).json()
    await chat_manager.handle(adapter, _message(code['code'], sender=sender))


async def test_an_eleventh_chat_is_told_and_dropped(
    chat, monkeypatch, authenticated_client, async_db_session, test_user
):
    monkeypatch.setattr(conversation, 'new_session', Waiting)
    Waiting.release, Waiting.asked = asyncio.Event(), []
    # One person, many groups: a chat is what takes a slot.
    turns = [
        asyncio.create_task(
            chat_manager.handle(chat, _message(f'q{n}', group=f'g{n}'))
        )
        for n in range(MAX_CHATS)
    ]
    for _ in range(300):
        if len(Waiting.asked) == MAX_CHATS:
            break
        await asyncio.sleep(0.01)
    assert len(Waiting.asked) == MAX_CHATS == 10
    chat.sent.clear()

    await chat_manager.handle(chat, _message('eleventh', group='g10'))
    assert chat.sent == [('reply', 'g10', texts.CHAT_LIMIT.en, True)]

    # A push is not a turn: it still arrives.
    task = await _task(async_db_session, test_user.id)
    Waiting.release.set()
    await asyncio.gather(*turns)
    Waiting.release.clear()
    await asyncio.sleep(0.05)
    assert 'eleventh' not in Waiting.asked, 'never processed later'
    assert task

    # A free slot is used again.
    Waiting.release.set()
    await chat_manager.handle(chat, _message('after', group='g10'))
    assert Waiting.asked[-1] == 'after'


def _alive(pid: int) -> bool:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, 0)
        return True
    return False


async def test_a_notice_leaves_no_process_behind(
    monkeypatch, tmp_path, override_async_session
):
    """Real processes: a CLI that never exits by itself is killed. It was
    started outside its own process group, so the signals reached nobody."""
    cli = Path(tmp_path) / 'stays.py'
    cli.write_text(_STAYS, encoding='utf-8')
    monkeypatch.setenv('MOCK_CLI', str(cli))
    monkeypatch.setattr('app.chat_channels.agent.EXIT_SECONDS', 0.5)
    pids: list[int] = []

    def remember(*args, **kwargs):
        session = new_session(*args, **kwargs)
        stop = session.stop

        async def recorded():
            pids.append(session._proc.pid)
            await stop()

        session.stop = recorded
        return session

    monkeypatch.setattr(conversation, 'new_session', remember)
    chat_ = conversation.Conversation(
        binding_id='b',
        user_id='u',
        token='vst_test',
        platform='fake',
        chat_id='c',
        is_group=False,
    )
    turn = await chat_.word_notice('[notice]', profile_id='')
    assert turn.text == 'done'
    assert pids and not _alive(pids[0]), 'the process outlived the notice'


async def test_chats_and_tasks_do_not_share_slots(
    chat, monkeypatch, authenticated_client
):
    """With every task slot taken a chat still answers, and busy chats
    leave the task slots alone."""
    monkeypatch.setattr(conversation, 'new_session', Waiting)
    Waiting.release, Waiting.asked = asyncio.Event(), []
    slots = agent_manager._slots
    limit = agent_manager.MAX_CONCURRENT
    agent_manager.set_max_concurrent(1)
    await slots.acquire()
    try:
        turn = asyncio.create_task(
            chat_manager.handle(chat, _message('still there?'))
        )
        for _ in range(200):
            if Waiting.asked:
                break
            await asyncio.sleep(0.01)
        assert Waiting.asked == ['still there?']
        assert slots.in_flight == 1, 'the chat turn took a task slot'
    finally:
        slots.release()
        agent_manager.set_max_concurrent(limit)
    Waiting.release.set()
    await turn
