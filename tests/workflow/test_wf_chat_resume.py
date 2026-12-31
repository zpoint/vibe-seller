"""A chat's conversation outlives its agent process: the stored session is
resumed by that chat only, and compacted once when left alone."""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import re

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.profiles import ProfileManager
from app.chat_channels import (
    conversation,
    manager as manager_module,
    resume,
    watch,
)
from app.chat_channels.manager import chat_manager
from app.models.base import Base
from app.models.chat_channel import ChatBinding, ChatSession
from tests.workflow import test_wf_chat_channels as base

pytestmark = pytest.mark.workflow

_message, _drain = base._message, base._drain
chat, events = base.chat, base.events


class Resumable:
    """A chat agent with a session id, as the CLI gives one."""

    launches: list[tuple[str, str]]
    compacted: list[str]
    lost: set[str]
    prompts: list[str]
    histories: list[list[dict]]
    #: Profile and key each process was started with.
    models: list[tuple[str, str]]

    def __init__(
        self, key, *, resume: str = '', history=None, profile_id='', **_
    ):
        self.resume = resume
        env = ProfileManager.get_env_for_profile(profile_id)
        self.models.append((profile_id, env.get('ANTHROPIC_AUTH_TOKEN', '')))
        self.cli_session_id = ''
        self._task = None
        self.running = True
        self.launches.append((key, resume))
        self.histories.append(list(history or []))

    async def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.resume in self.lost:
            return ''  # "No conversation found": no session starts
        self.cli_session_id = self.resume or f's{len(self.launches)}'
        return 'ok'

    async def compact(self) -> bool:
        self.compacted.append(self.resume)
        return True

    async def stop(self):
        pass


@pytest.fixture
def agents(monkeypatch):
    Resumable.launches, Resumable.compacted, Resumable.lost = [], [], set()
    Resumable.prompts, Resumable.histories = [], []
    Resumable.models = []
    monkeypatch.setattr(conversation, 'new_session', Resumable)
    monkeypatch.setattr(resume, 'new_session', Resumable)
    return Resumable


async def _say(adapter, text, group=None):
    await chat_manager.handle(adapter, _message(text, group=group))


async def _restart(adapter):
    """The server goes and comes back: every process and its memory."""
    for conversation_ in list(chat_manager._conversations.values()):
        await conversation_.close()
    chat_manager._conversations.clear()


def _resumed(agents) -> list[str]:
    return [resume_id for _, resume_id in agents.launches]


async def test_each_chat_resumes_its_own_session_after_a_restart(chat, agents):
    await _say(chat, 'hello')
    await _say(chat, 'hello from the group', group='g1')
    await _restart(chat)
    await _say(chat, 'again')
    await _say(chat, 'again', group='g1')
    await _say(chat, 'first time here', group='g2')
    assert _resumed(agents) == ['', '', 's1', 's2', '']


async def test_a_session_that_cannot_be_resumed_starts_over(chat, agents):
    await _say(chat, 'hello')
    await _restart(chat)
    agents.lost = {'s1'}
    await _say(chat, 'still there?')
    assert _resumed(agents) == ['', 's1', '']
    assert chat.sent[-1][2] == 'ok'


async def test_a_running_chat_follows_the_default_model_and_its_key(
    chat, agents, async_db_session, test_user, monkeypatch
):
    """Within the 15 minutes its process stays up: the next message runs
    on what the settings say now, in the same CLI session."""
    keys = {'model-a': 'key-1', 'model-b': 'key-1'}
    monkeypatch.setattr(
        ProfileManager,
        'get_env_for_profile',
        staticmethod(lambda pid: {'ANTHROPIC_AUTH_TOKEN': keys.get(pid, '')}),
    )

    async def choose(profile_id: str) -> None:
        test_user.default_profile_id = profile_id
        await async_db_session.commit()

    await choose('model-a')
    await _say(chat, 'hello')
    await _say(chat, 'same model')
    assert agents.models == [('model-a', 'key-1')], 'one process for both'
    await choose('model-b')
    await _say(chat, 'other model')
    keys['model-b'] = 'key-2'
    await _say(chat, 'other key')
    assert agents.models[1:] == [('model-b', 'key-1'), ('model-b', 'key-2')]
    assert _resumed(agents) == ['', 's1', 's1']


async def test_new_credentials_and_unlinking_forget_the_sessions(
    chat, agents, authenticated_client, async_db_session
):
    async def stored() -> list[str]:
        rows = await async_db_session.scalars(select(ChatSession.session_id))
        return rows.all()

    await _say(chat, 'hello')
    assert await stored() == ['s1']
    saved = await authenticated_client.put(
        '/api/chat-channels/fake', json={'credentials': {'secret': 's3cret'}}
    )
    assert saved.status_code == 200
    assert await stored() == []


async def test_a_notice_turn_knows_what_the_server_already_sent(
    chat, agents, async_db_session, test_user
):
    """A progress update right after a result went out must know it went
    out: the notice lists only what still runs, while the server's own
    lines sit in the stored row until the next user turn."""
    finished = await base._task(async_db_session, test_user.id)
    finished.title = 'sales'
    running = await base._task(async_db_session, test_user.id)
    running.title = 'report'
    await async_db_session.commit()
    await _say(chat, 'hello')
    binding = await async_db_session.scalar(select(ChatBinding))
    async with manager_module.async_session() as db:
        await watch.watch_task(db, binding.id, 'u1', False, finished.id)
        await watch.watch_task(db, binding.id, 'u1', False, running.id)

    finished.status, finished.result = 'completed', 'ACME total 1234'
    finished.completed_at = datetime.now(UTC).isoformat()
    await async_db_session.commit()
    chat.sent.clear()
    await base._sweep()
    assert chat.texts()[-1].startswith('【sales】')
    # A restart drops the in-memory history and notes too.
    await _restart(chat)
    agents.prompts.clear()
    base._due()
    await base._sweep()
    prompt = agents.prompts[-1]
    assert 'Progress check' in prompt
    shown = [entry['content'] for entry in agents.histories[-1]]
    assert any('hello' in text for text in shown), 'stored history not shown'
    assert re.match(
        r'\[Vibe Seller\] Current date and time: '
        r'\d{4}-\d{2}-\d{2} \d{2}:\d{2} \([A-Za-z]+',
        prompt,
    ), prompt[:100]
    assert 'Already sent to this chat' in prompt
    assert '【sales】' in prompt
    assert 'Do not repeat what the notice above says was already sent' in prompt

    # The stored lines were only read, not consumed: the next user turn
    # is still told them, once.
    agents.prompts.clear()
    await _say(chat, 'what happened?')
    assert 'Already sent to this chat' in agents.prompts[-1]
    assert '【sales】' in agents.prompts[-1]
    await _say(chat, 'and now?')
    assert 'Already sent to this chat' not in agents.prompts[-1]


async def test_a_notice_turn_carries_the_date_line_with_its_weekday(
    chat, agents, async_db_session, test_user, monkeypatch
):
    """The report wording turn is told the current date and weekday too,
    like a user turn: a reply about "last Friday" has to count from it."""
    line = (
        '[Vibe Seller] Current date and time: 2026-12-25 09:00 '
        '(Friday, UTC+08:00).'
    )
    monkeypatch.setattr(conversation, 'clock_line', lambda now=None: line)
    task = await base._task(async_db_session, test_user.id)
    task.title = 'sales'
    await async_db_session.commit()
    binding = await async_db_session.scalar(select(ChatBinding))
    async with manager_module.async_session() as db:
        await watch.watch_task(db, binding.id, 'u1', False, task.id)
    task.status, task.result = 'completed', 'ACME total 1234'
    task.completed_at = datetime.now(UTC).isoformat()
    await async_db_session.commit()
    await base._sweep()
    prompt = agents.prompts[-1]
    assert prompt.startswith(line), prompt[:120]


async def test_a_quiet_large_chat_is_compacted_once(
    chat, agents, async_db_session
):
    """Idle for an hour AND over 400K of context: compacted once."""
    for n in range(3):
        await _say(chat, f'question {n}')
    await chat_manager._compactor.run(chat_manager._conversation)
    assert agents.compacted == [], 'not quiet for long enough yet'

    [row] = (await async_db_session.scalars(select(ChatSession))).all()
    await async_db_session.refresh(row)
    row.used_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    await async_db_session.commit()
    await chat_manager._compactor.run(chat_manager._conversation)
    assert agents.compacted == [], 'a small context is left to the CLI'

    row.context_tokens = resume.COMPACT_MIN_CONTEXT + 1
    await async_db_session.commit()
    await chat_manager._compactor.run(chat_manager._conversation)
    await chat_manager._compactor.run(chat_manager._conversation)
    assert agents.compacted == ['s1']


async def test_a_large_but_active_chat_is_not_compacted(
    chat, agents, async_db_session
):
    for n in range(3):
        await _say(chat, f'question {n}')
    [row] = (await async_db_session.scalars(select(ChatSession))).all()
    await async_db_session.refresh(row)
    row.context_tokens = resume.COMPACT_MIN_CONTEXT + 1
    await async_db_session.commit()
    await chat_manager._compactor.run(chat_manager._conversation)
    assert agents.compacted == [], 'the user wrote just now'


async def test_a_short_chat_is_left_alone(chat, agents, async_db_session):
    await _say(chat, 'hello')
    [row] = (await async_db_session.scalars(select(ChatSession))).all()
    await async_db_session.refresh(row)
    row.used_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    row.context_tokens = resume.COMPACT_MIN_CONTEXT
    await async_db_session.commit()
    await chat_manager._compactor.run(chat_manager._conversation)
    assert agents.compacted == []
    await _drain()


async def test_the_turn_stores_its_context_size(
    chat, agents, async_db_session, monkeypatch
):
    """The row carries the latest main-agent context size, from the
    same UsageMeter value a task's context_tokens is."""

    async def ask(self, prompt: str) -> str:
        self.cli_session_id = 's1'
        self.context_tokens = 512_000
        return 'ok'

    monkeypatch.setattr(agents, 'ask', ask)
    await _say(chat, 'hello')
    [row] = (await async_db_session.scalars(select(ChatSession))).all()
    await async_db_session.refresh(row)
    assert row.context_tokens == 512_000


async def test_history_survives_a_restart_and_a_lost_transcript(
    chat, agents, async_db_session
):
    """After a restart the in-memory history is gone; the database copy
    reaches the fresh session when the transcript cannot be resumed."""
    await _say(chat, 'remember the word kestrel')
    await _restart(chat)
    agents.lost = {'s1'}
    await _say(chat, 'what was the word?')
    assert _resumed(agents) == ['', 's1', '']
    fresh = agents.histories[-1]
    assert any('kestrel' in entry['content'] for entry in fresh)
    # A later restart still has the whole exchange, not only the first.
    await _restart(chat)
    await _say(chat, 'and now?')
    assert any(
        'what was the word?' in e['content'] for e in agents.histories[-1]
    )


async def test_a_chat_resumed_days_later_is_told_the_new_date(
    chat, agents, monkeypatch
):
    dates = iter(['2026-12-25 09:00', '2027-01-05 08:00'])
    monkeypatch.setattr(
        conversation,
        'clock_line',
        lambda now=None: (
            f'[Vibe Seller] Current date and time: {next(dates)} '
            '(Friday, UTC+08:00).'
        ),
    )
    await _say(chat, 'what sold yesterday?')
    assert '2026-12-25 09:00' in agents.prompts[-1]
    await _restart(chat)
    await _say(chat, 'and yesterday now?')
    assert _resumed(agents)[-1] == 's1'
    assert '2027-01-05 08:00' in agents.prompts[-1]
    assert '2026-12-25' not in agents.prompts[-1]


@pytest.mark.parametrize('resumed', [True, False], ids=['resumed', 'fresh'])
async def test_the_next_turn_knows_what_the_server_sent(
    chat, agents, async_db_session, test_user, resumed
):
    """A failure is pushed with no model turn, then the server restarts:
    the agent is still told, once."""
    task = await base._task(async_db_session, test_user.id)
    if resumed:
        await _say(chat, 'hello')
    else:
        await chat_manager.handle(chat, _message('files', files=()))
        await async_db_session.execute(delete(ChatSession))
        await async_db_session.commit()
    binding = await async_db_session.scalar(select(ChatBinding))
    async with manager_module.async_session() as db:
        await watch.watch_task(db, binding.id, 'u1', False, task.id)
    task.status, task.error = 'failed', 'the login expired'
    await async_db_session.commit()
    await base._sweep()
    assert 'the login expired' in chat.texts()[-1]
    await _restart(chat)

    await _say(chat, 'what happened?')
    assert 'Already sent to this chat' in agents.prompts[-1]
    assert 'the login expired' in agents.prompts[-1]
    await _say(chat, 'ok')
    assert 'Already sent' not in agents.prompts[-1], 'told once'


async def test_two_reports_at_once_both_record_their_line(tmp_path):
    """Two tasks of one chat end together, before the chat has a row."""
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path}/chat.db')
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    chat_ = conversation.Conversation(
        binding_id='b',
        user_id='u',
        token='t',
        platform='fake',
        chat_id='c',
        is_group=False,
    )
    await asyncio.gather(
        resume.note(sessions, chat_, 'first'),
        resume.note(sessions, chat_, 'second'),
    )
    async with sessions() as db:
        row = await db.get(ChatSession, ('b', 'c'))
    await engine.dispose()
    assert sorted(json.loads(row.unsent)) == ['first', 'second']


async def test_a_report_that_went_out_is_booked_before_anything_else(
    chat, agents, monkeypatch, async_db_session, test_user
):
    """Whatever fails after the send, the chat is not told again."""
    task = await base._task(async_db_session, test_user.id)
    await _say(chat, 'hello')
    binding = await async_db_session.scalar(select(ChatBinding))
    async with manager_module.async_session() as db:
        await watch.watch_task(db, binding.id, 'u1', False, task.id)

    async def broken(*_args):
        raise RuntimeError('database is locked')

    monkeypatch.setattr(resume, 'note', broken)
    task.status, task.error = 'failed', 'x'
    await async_db_session.commit()
    chat.sent.clear()
    for _ in range(2):
        await chat_manager.check_watches()
        await asyncio.gather(*chat_manager._jobs, return_exceptions=True)
    assert len(chat.texts()) == 1
