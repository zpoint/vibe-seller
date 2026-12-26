"""What the user sees during a long task, on every platform.

The real adapter talks to the platform stand-in; the chat agent is
scripted and the test advances the task itself, so the timing and
interrupt logic is what is measured. Intervals are compressed: one
``STEP`` stands for the two minutes a user would wait. Where the cadence
itself is the subject the test holds the clock (:class:`Clock`), so how
busy the machine is cannot move an update.
"""

import asyncio
import json
import time

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import config
from app.chat_channels import (
    actions,
    conversation,
    ledger,
    manager as manager_module,
    progress,
    slots,
    texts,
    watch,
)
from app.chat_channels.bindings import bind
from app.chat_channels.manager import chat_manager
from app.chat_channels.registry import ADAPTERS
from app.database import get_db
from app.main import app
from app.models.base import Base
from app.models.chat_channel import ChatBinding
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.turn_files import FILES_ROLE
from tests.e2e.chat_standins import STAND_INS

pytestmark = pytest.mark.workflow

STEP = 0.6
#: The five minutes between later updates.
LATER = 1.5
#: How close to a due time the held clock is taken from either side.
TICK = STEP / 100
USER = 'acme-user'


class StagedAgent:
    """The chat agent: says what the task row says it is doing."""

    sessions: async_sessionmaker
    task_id: str
    #: The last prompt any instance was given.
    last: str = ''
    slow: float = 0

    def __init__(self, key, *, on_task, **_):
        self.key = key
        self.on_task = on_task
        self._task = None
        self.running = True

    def chat_conversation(self):
        key = self.key
        if key.endswith('notice'):
            key = key[: -len('notice')]
        here = next(
            (c for c in chat_manager._conversations.values() if c.key == key),
            None,
        )
        assert here is not None
        return here

    async def chat_tasks(self) -> str:
        """This chat's tasks, as a model gets them when it asks."""
        here = self.chat_conversation()
        async with self.sessions() as db:
            return await ledger.render(
                db, here.binding_id, here.chat_id, is_group=here.is_group
            )

    async def ask(self, prompt: str) -> str:
        if 'Read it with get_task' not in prompt:
            StagedAgent.last = prompt
        said = prompt.rsplit('\n\n', 1)[-1]
        if said.startswith('watch '):
            for task_id in said.split()[1:]:
                await self.on_task(task_id)
            return 'tasks created, waiting to run'
        if said == 'how are my tasks?':
            return 'you asked: ' + await self.chat_tasks()
        if said == 'start':
            await self.on_task(self.task_id)
            return 'task created, waiting to run'
        if said == 'slow question':
            await asyncio.sleep(self.slow)
            return 'slow answer'
        async with self.sessions() as db:
            task = await db.get(Task, self.task_id)
        if 'Progress check' in prompt:
            return f'now {task.todos}'
        if 'Read it with get_task' in prompt:
            await asyncio.sleep(self.slow)
            return f'finished: {task.status}'
        return f'you asked, now {task.todos}'

    async def stop(self):
        pass


class Run:
    """One linked chat with a task running."""

    def __init__(self, stand_in, sessions, task_id):
        self.stand_in = stand_in
        self.sessions = sessions
        self.task_id = task_id

    def say(self, text: str) -> None:
        self.stand_in.deliver(USER, text=text)

    def timeline(self) -> list[tuple[float, str]]:
        return self.stand_in.timeline(USER)

    async def until(self, predicate, timeout: float = 5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = predicate()
            if found:
                return found
            await asyncio.sleep(0.02)
        raise AssertionError(f'timed out; chat so far: {self.timeline()}')

    async def reply_to(self, text: str) -> tuple[float, float, str]:
        """(sent at, answered at, answer)."""
        seen, sent = len(self.timeline()), time.time()
        self.say(text)

        def answered():
            fresh = self.timeline()[seen:]
            return next(
                (x for x in fresh if x[1].startswith(('you', 'slow'))), None
            )

        at, answer = await self.until(answered)
        return sent, at, answer

    async def reply_to_watch(self, task_id: str) -> None:
        """Say to watch *task_id* and wait until the bot has answered."""
        seen = len(self.timeline())
        self.say(f'watch {task_id}')
        await self.until(
            lambda: any(
                text.startswith('tasks created')
                for _, text in self.timeline()[seen:]
            )
        )

    async def move(self, stage: str, status: str = 'running') -> None:
        async with self.sessions() as db:
            task = await db.get(Task, self.task_id)
            task.todos, task.status = stage, status
            db.add(
                TaskMessage(
                    task_id=task.id,
                    role='assistant',
                    content=stage,
                    seq=time.monotonic_ns() % 10**12,
                )
            )
            await db.commit()
        await manager_module.event_bus.emit(
            'task_update', {'task_id': self.task_id, 'status': status}
        )


@pytest_asyncio.fixture
async def sessions(tmp_path, monkeypatch):
    """A database file with a connection per session, as in production:
    the watcher, the turns and the routes use it at once."""
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path}/chat.db')
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def get_test_db():
        async with maker() as session:
            yield session

    monkeypatch.setattr(manager_module, 'async_session', maker)
    monkeypatch.setattr(actions, 'async_session', maker)
    yield maker, get_test_db
    await engine.dispose()


@pytest_asyncio.fixture(params=STAND_INS, ids=lambda s: s.platform)
async def run(
    request,
    monkeypatch,
    sessions,
    authenticated_client,
    test_user,
):
    monkeypatch.setattr(StagedAgent, 'slow', 0)
    stand_in = request.param()
    stand_in.start()
    monkeypatch.setattr(config, 'DEMO_MODE', True)
    for key, value in stand_in.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv('VIBE_CHAT_PROGRESS_S', str(STEP))
    monkeypatch.setenv('VIBE_CHAT_PROGRESS_LATER_S', str(LATER))
    sessions, get_test_db = sessions
    monkeypatch.setitem(app.dependency_overrides, get_db, get_test_db)
    monkeypatch.setattr(conversation, 'new_session', StagedAgent)
    task = Task(
        title='ad report',
        created_by=test_user.id,
        status='running',
        todos='opening the store',
    )
    async with sessions() as db:
        db.add(
            User(
                id=test_user.id,
                username=test_user.username,
                password_hash=test_user.password_hash,
                role='admin',
            )
        )
        db.add(task)
        await db.commit()
    StagedAgent.sessions, StagedAgent.task_id = sessions, task.id

    platform = stand_in.platform
    await chat_manager.start()
    saved = await authenticated_client.put(
        f'/api/chat-channels/{platform}',
        json={'credentials': stand_in.credentials},
    )
    assert saved.status_code == 200, saved.text
    scenario = Run(stand_in, sessions, task.id)
    await scenario.until(
        lambda: chat_manager.status(platform)[0] == 'connected'
    )
    code = await authenticated_client.post(
        f'/api/chat-channels/{platform}/bind-code'
    )
    scenario.say(code.json()['code'])
    linked = texts.BOUND.of(ADAPTERS[platform].default_language)
    await scenario.until(
        lambda: any(t == linked for _, t in scenario.timeline())
    )
    yield scenario
    await chat_manager.stop()
    stand_in.stop()


class Clock:
    """The monotonic clock of the chat modules, moved only by the test."""

    time = staticmethod(time.time)

    def __init__(self):
        self._now = time.monotonic()
        self._passes = 0
        self._done = 0
        self._looked = asyncio.Event()

    def monotonic(self) -> float:
        return self._now

    def install(self, monkeypatch) -> None:
        for module in (actions, conversation, manager_module, progress, slots):
            monkeypatch.setattr(module, 'time', self)
        # When the manager last looked, in an earlier test's time.
        monkeypatch.setattr(chat_manager, '_swept', 0.0)
        look = chat_manager.check_watches

        async def counted():
            self._passes += 1
            mine = self._passes
            await look()
            self._done = max(self._done, mine)
            self._looked.set()

        monkeypatch.setattr(chat_manager, 'check_watches', counted)

    async def look(self) -> None:
        """Until the watcher has looked at the present time."""
        wanted = self._passes + 1
        chat_manager._wake()
        async with asyncio.timeout(10):
            while self._done < wanted:
                self._looked.clear()
                await self._looked.wait()

    async def settle(self) -> None:
        """``look``, and everything it or a message started is done."""

        async def idle():
            while busy := [j for j in chat_manager._jobs if not j.done()]:
                await asyncio.wait(busy)

        async with asyncio.timeout(10):
            await idle()
            await self.look()
            await idle()

    async def update_after(self, run, wait: float) -> str:
        """The update that goes out exactly *wait* from now, not before."""
        seen = len(_updates(run))
        await self.settle()
        self._now += wait - TICK
        await self.settle()
        assert len(_updates(run)) == seen, f'early: {run.timeline()}'
        self._now += 2 * TICK
        await self.settle()
        assert len(_updates(run)) == seen + 1, f'not sent: {run.timeline()}'
        return _updates(run)[-1][1]

    def advance(self, seconds: float) -> None:
        self._now += seconds


@pytest.fixture
def clock(run, monkeypatch) -> Clock:
    held = Clock()
    held.install(monkeypatch)
    return held


def _updates(run, since: float = 0) -> list[tuple[float, str]]:
    """Progress updates pushed after *since*."""
    return [
        (at, text)
        for at, text in run.timeline()
        if at > since and text.startswith(('now ', 'Still running'))
    ]


async def _start(run) -> str:
    """Ask for the long task; the acknowledgement."""
    linked = len(run.timeline())
    run.say('start')
    await run.until(lambda: len(run.timeline()) > linked)
    return run.timeline()[linked][1]


async def _second_task(run) -> Task:
    async with run.sessions() as db:
        second = Task(
            title='second',
            created_by=(await db.get(Task, run.task_id)).created_by,
            status='running',
        )
        db.add(second)
        await db.commit()
    return second


async def test_a_long_task_reports_and_answers_without_blocking(run, clock):
    # Acknowledged while the task, which only this test can end, runs.
    assert await _start(run) == 'task created, waiting to run'
    async with run.sessions() as db:
        assert (await db.get(Task, run.task_id)).status == 'running'

    # The user just wrote: the first update waits for a quiet STEP, then
    # three come close together, each telling the current stage.
    for stage in ('downloading', 'parsing', 'writing'):
        await run.move(stage)
        assert await clock.update_after(run, STEP) == f'now {stage}'
    # Later ones are further apart; nothing moved, so a fixed line.
    line = await clock.update_after(run, LATER)
    assert line.startswith('Still running'), line

    # A new task brings the close updates back.
    second = await _second_task(run)
    await run.reply_to_watch(second.id)
    await clock.update_after(run, STEP)

    # The end is pushed at once, whatever the user just said (the clock
    # stands still: no timer can be what sends it), and ends the reports
    # once every task ended.
    await run.reply_to('how is it going?')
    seen = len(run.timeline())
    await run.move('done', status='completed')
    await run.until(lambda: len(run.timeline()) > seen)
    assert run.timeline()[seen][1] == '【ad report】\nfinished: completed'
    await _set(run, second.id, 'completed')
    await run.until(lambda: len(run.timeline()) > seen + 1)
    await clock.settle()
    clock.advance(10 * LATER)
    await clock.settle()
    assert len(run.timeline()) == seen + 2, run.timeline()[seen:]


async def test_updates_are_held_while_the_user_is_chatting(run, clock):
    await _start(run)
    await clock.update_after(run, STEP)

    # Chatting for longer than several intervals: nothing is pushed.
    pushed = len(_updates(run))
    for turn in range(6):
        _, _, answer = await run.reply_to(f'something else {turn}')
        assert answer.startswith('you asked')
        await clock.settle()
        clock.advance(0.6 * STEP)
        await clock.settle()
    assert len(_updates(run)) == pushed, run.timeline()

    # Then exactly one, a quiet STEP after the last message: no backlog,
    # and the cadence carries on as it was (two of three early updates
    # sent, so one more and then the later interval).
    await clock.update_after(run, 0.4 * STEP)
    await clock.update_after(run, STEP)
    await clock.update_after(run, LATER)


async def test_a_task_added_while_an_update_is_going_out_is_reported_early(
    run, clock, monkeypatch
):
    await _start(run)
    for _ in range(3):
        await clock.update_after(run, STEP)

    adapter = ADAPTERS[run.stand_in.platform]
    send, delivered = adapter.send, asyncio.Event()

    async def slow_to_return(self, *args):
        await send(self, *args)
        await delivered.wait()

    monkeypatch.setattr(adapter, 'send', slow_to_return)
    second = await _second_task(run)
    shown = len(_updates(run))
    clock.advance(LATER + TICK)
    chat_manager._wake()
    await run.until(lambda: len(_updates(run)) > shown)
    # The chat shows the update; the call that sent it has not returned.
    await run.reply_to_watch(second.id)
    delivered.set()
    await clock.update_after(run, STEP)


async def test_a_check_overlapping_a_report_does_not_report_twice(
    run, clock, monkeypatch
):
    await _start(run)
    await clock.settle()
    adapter = ADAPTERS[run.stand_in.platform]
    send, load = adapter.send, manager_module.load_tasks
    delivered, evaluate = asyncio.Event(), asyncio.Event()
    holding = asyncio.Event()

    async def slow_to_return(self, *args):
        await send(self, *args)
        await delivered.wait()

    async def held_after_reading(db, watches):
        result = await load(db, watches)
        if not evaluate.is_set():
            holding.set()
            await evaluate.wait()
        return result

    monkeypatch.setattr(adapter, 'send', slow_to_return)
    seen = len(run.timeline())
    await run.move('done', status='completed')
    await run.until(lambda: len(run.timeline()) > seen)
    # A second look reads the watch before the report is booked...
    monkeypatch.setattr(manager_module, 'load_tasks', held_after_reading)
    chat_manager._wake()
    await holding.wait()
    delivered.set()
    await run.until(lambda: not chat_manager._reporting)
    # ...and decides after it.
    evaluate.set()
    await clock.settle()
    assert len(run.timeline()) == seen + 1, run.timeline()[seen:]


async def test_reports_stop_when_the_task_needs_the_user(run):
    linked = len(run.timeline())
    run.say('start')
    await run.until(lambda: len(run.timeline()) > linked + 1)
    seen = len(run.timeline())
    await run.move('plan ready', status='planned')
    await run.until(lambda: len(run.timeline()) > seen)
    assert 'ad report' in run.timeline()[seen][1]
    assert 'The plan is ready' in run.timeline()[seen][1]
    await asyncio.sleep(3 * STEP)
    assert len(run.timeline()) == seen + 1, run.timeline()[seen:]


async def test_ticks_do_not_pile_up_behind_a_slow_turn(run, clock, monkeypatch):
    await _start(run)
    await clock.settle()
    asked, answer = asyncio.Event(), asyncio.Event()
    ask = StagedAgent.ask

    async def held(self, prompt: str) -> str:
        if prompt.endswith('slow question'):
            asked.set()
            await answer.wait()
            return 'slow answer'
        return await ask(self, prompt)

    monkeypatch.setattr(StagedAgent, 'ask', held)
    run.say('slow question')
    await asked.wait()
    # Four updates fall due while the answer is being worked on.
    for _ in range(4):
        clock.advance(STEP)
        await clock.look()
    assert not _updates(run), run.timeline()
    answer.set()
    await run.until(lambda: any(t == 'slow answer' for _, t in run.timeline()))
    await clock.update_after(run, STEP / 10)
    clock.advance(0.7 * STEP)
    await clock.settle()
    assert len(_updates(run)) == 1, 'held updates piled up'


async def test_files_travel_both_ways(run):
    """The platform's own download and upload protocols, byte for byte."""
    linked = len(run.timeline())
    run.say('start')
    await run.until(lambda: len(run.timeline()) > linked)

    seen = len(run.timeline())
    run.stand_in.deliver(USER, file=('units.csv', b'product,units\nx,4\n'))
    await run.until(
        lambda: any('units.csv' in t for _, t in run.timeline()[seen:])
    )

    # Bigger than one upload chunk.
    report = b'product,revenue\n' + b'widget-006,90\n' * 50_000
    folder = watch.VIBE_SELLER_DIR / 'tasks' / run.task_id
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread((folder / 'report.csv').write_bytes, report)
    async with run.sessions() as db:
        db.add(
            TaskMessage(
                task_id=run.task_id,
                role=FILES_ROLE,
                content=json.dumps([{'path': 'report.csv', 'snapshot': False}]),
                seq=1,
            )
        )
        await db.commit()
    await run.move('done', status='completed')
    files = await run.until(lambda: run.stand_in.files(USER), timeout=20)
    assert files == [('report.csv', report)]


async def test_a_failure_arrives_however_slow_the_agent_is(run):
    """No model turn stands between a failed task and the user, and a
    notice never waits behind a turn of theirs."""
    linked = len(run.timeline())
    run.say('start')
    await run.until(lambda: len(run.timeline()) > linked)
    StagedAgent.slow = 60
    run.say('slow question')
    await asyncio.sleep(0.2)
    seen = len(run.timeline())
    async with run.sessions() as db:
        task = await db.get(Task, run.task_id)
        task.error = 'skill link is broken'
        await db.commit()
    await run.move('', status='failed')
    await run.until(lambda: len(run.timeline()) > seen, timeout=2)
    line = run.timeline()[seen][1]
    assert 'failed' in line and 'skill link is broken' in line


async def _set(run, task_id: str, status: str, **fields) -> None:
    async with run.sessions() as db:
        task = await db.get(Task, task_id)
        task.status = status
        for name, value in fields.items():
            setattr(task, name, value)
        await db.commit()
    await manager_module.event_bus.emit(
        'task_update', {'task_id': task_id, 'status': status}
    )


def _pushes(run, title: str) -> list[str]:
    return [t for _, t in run.timeline() if t.startswith(f'【{title}】')]


async def test_the_dispatcher_loses_no_task(run, test_user):
    """Five tasks, a restart and a lost session, a flood of chatter: the
    chat still knows all five and hears of each end once."""
    titles = [f'job-{n}' for n in range(1, 6)]
    async with run.sessions() as db:
        tasks = [
            Task(title=t, created_by=test_user.id, status='running')
            for t in titles
        ]
        db.add_all(tasks)
        await db.commit()
        ids = [t.id for t in tasks]
    run.say('watch ' + ' '.join(ids))
    await run.until(lambda: len(run.timeline()) > 1)

    stamp = '2026-01-01T00:00:0{}+00:00'.format
    await _set(run, ids[0], 'completed', completed_at=stamp(1))
    await run.until(lambda: _pushes(run, 'job-1'))
    question = {
        'pending_question': {
            'request_id': 'q1',
            'questions': [{'question': 'which marketplace?'}],
        }
    }
    await _set(run, ids[2], 'waiting', wait_condition=json.dumps(question))
    await run.until(lambda: _pushes(run, 'job-3'))

    # The server restarts: every agent session and its context is gone.
    platform = run.stand_in.platform
    await chat_manager.stop()
    await _set(run, ids[1], 'failed', error='it broke', completed_at=stamp(2))
    await chat_manager.start()
    await run.until(lambda: chat_manager.status(platform)[0] == 'connected')
    await run.until(lambda: _pushes(run, 'job-2'))

    for n in range(8):
        await run.reply_to(f'unrelated chatter {n}')
    # Two end at the same moment.
    await _set(run, ids[3], 'completed', completed_at=stamp(3))
    await _set(run, ids[4], 'completed', completed_at=stamp(4))
    await run.until(lambda: _pushes(run, 'job-4') and _pushes(run, 'job-5'))

    _, _, answer = await run.reply_to('how are my tasks?')
    for title, state in zip(
        titles,
        ['completed', 'failed', "waiting for the user's answer"]
        + ['completed'] * 2,
        strict=True,
    ):
        line = next(x for x in answer.splitlines() if f'"{title}"' in x)
        assert state in line, line
    await asyncio.sleep(2 * STEP)
    assert {t: len(_pushes(run, t)) for t in titles} == dict.fromkeys(titles, 1)

    # Run again from elsewhere (not this chat): its new end is told too.
    await _set(run, ids[0], 'running', completed_at=None)
    await asyncio.sleep(STEP)
    await _set(run, ids[0], 'completed', completed_at=stamp(9))
    await run.until(lambda: len(_pushes(run, 'job-1')) == 2)
    await asyncio.sleep(2 * STEP)
    assert len(_pushes(run, 'job-1')) == 2


async def test_a_group_never_lists_private_tasks(run, test_user):
    async with run.sessions() as db:
        private = Task(
            title='private-job', created_by=test_user.id, status='running'
        )
        shared = Task(
            title='group-job', created_by=test_user.id, status='running'
        )
        db.add_all([private, shared])
        await db.commit()

    def said(chat: str) -> list[str]:
        return [t for _, t in run.stand_in.timeline(chat)]

    async def ask(text: str, chat: str, group: str | None) -> str:
        seen = len(said(chat))
        run.stand_in.deliver(USER, text=text, group=group)
        await run.until(
            lambda: any(
                t.startswith(('you', 'tasks')) for t in said(chat)[seen:]
            )
        )
        return next(
            t for t in said(chat)[seen:] if t.startswith(('you', 'tasks'))
        )

    await ask(f'watch {private.id}', USER, None)
    await ask(f'watch {shared.id}', 'acme-group', 'acme-group')
    in_group = await ask('how are my tasks?', 'acme-group', 'acme-group')
    assert 'group-job' in in_group and 'private-job' not in in_group
    in_private = await ask('how are my tasks?', USER, None)
    assert 'group-job' in in_private and 'private-job' in in_private


def _question(text: str, *labels: str, request: str = 'q1') -> str:
    return json.dumps({
        'pending_question': {
            'request_id': request,
            'questions': [
                {'question': text, 'options': [{'label': x} for x in labels]}
            ],
        }
    })


async def _ask_with_buttons(run, group: str | None = None) -> str:
    """Start the task from a chat, park it on a question; the card id."""
    if not run.stand_in.cards_supported:
        pytest.skip('no buttons on this platform')
    chat = group or USER
    run.stand_in.deliver(USER, text='start', group=group)
    await run.until(
        lambda: any('task created' in t for _, t in run.stand_in.timeline(chat))
    )
    await _set(
        run,
        run.task_id,
        'waiting',
        wait_condition=_question('Which marketplace?', 'SA', 'AE'),
    )
    await run.until(lambda: run.stand_in.cards(chat))
    [(card_id, labels)] = run.stand_in.cards(chat)
    assert labels == ['SA', 'AE']
    return card_id


def _said(run, chat: str = USER) -> list[str]:
    return [t for _, t in run.stand_in.timeline(chat)]


async def test_a_click_is_the_users_answer_once(run):
    card = await _ask_with_buttons(run)
    assert not any('Which marketplace?' in t for t in _said(run)), 'card only'
    seen = len(_said(run))
    run.stand_in.click(USER, card, 1)
    await run.until(lambda: len(_said(run)) > seen)
    assert _said(run)[seen].startswith('you asked')
    assert StagedAgent.last.rsplit('\n\n', 1)[-1] == 'AE'
    assert f'task_id {run.task_id}' in StagedAgent.last
    assert run.stand_in.settled == ['Selected: AE']

    seen = len(_said(run))
    run.stand_in.click(USER, card, 0)
    await run.until(lambda: len(_said(run)) > seen)
    assert _said(run)[seen] == texts.CARD_EXPIRED.en


async def test_a_question_on_a_card_is_recorded_as_the_card(run):
    """The note saying what reached the chat names the card, not the
    numbered option list that goes out only when no card can show it."""
    await _ask_with_buttons(run)
    await run.reply_to('ok')
    prompt = StagedAgent.last
    assert 'asked on a card with answer buttons: Which marketplace?' in prompt
    assert '1）SA' not in prompt and '2）AE' not in prompt


async def test_a_double_click_runs_one_turn(run):
    """Both clicks passed the check before either marked the card used."""
    card = await _ask_with_buttons(run)
    seen = len(_said(run))
    run.stand_in.click(USER, card, 1)
    run.stand_in.click(USER, card, 1)
    await run.until(lambda: len(_said(run)) > seen)
    await run.until(lambda: not chat_manager._jobs)
    assert len(_said(run)) == seen + 1
    assert run.stand_in.settled == ['Selected: AE']


async def test_a_repeated_click_on_the_taken_option_says_nothing(run):
    """The same click again after the first was handled (a platform
    retry, a slow second tap) is not answered: the card already shows
    the choice that was taken."""
    card = await _ask_with_buttons(run)
    seen = len(_said(run))
    run.stand_in.click(USER, card, 1)
    await run.until(lambda: len(_said(run)) > seen)
    await run.until(lambda: not chat_manager._jobs)
    seen = len(_said(run))
    run.stand_in.click(USER, card, 1)
    await asyncio.sleep(0.3)
    await run.until(lambda: not chat_manager._jobs)
    assert len(_said(run)) == seen, _said(run)[seen:]
    assert run.stand_in.settled == ['Selected: AE']


async def test_a_click_after_the_question_was_answered_is_refused(run):
    card = await _ask_with_buttons(run)
    await _set(run, run.task_id, 'running', wait_condition=None)
    seen = len(_said(run))
    run.stand_in.click(USER, card, 0)
    await run.until(lambda: texts.CARD_EXPIRED.en in _said(run)[seen:])
    assert StagedAgent.last.rsplit('\n\n', 1)[-1] == 'start'


async def test_in_a_group_only_the_owner_may_click(
    run, async_db_session, authenticated_client
):
    card = await _ask_with_buttons(run, group='acme-group')
    seen = len(_said(run, 'acme-group'))
    run.stand_in.click('someone-else', card, 0, group='acme-group')
    await run.until(lambda: len(_said(run, 'acme-group')) > seen)
    assert _said(run, 'acme-group')[seen] == texts.NOT_BOUND.en

    # Linked, but not the person whose task it is.
    async with run.sessions() as db:
        mine = await db.scalar(select(ChatBinding))
        await bind(db, run.stand_in.platform, 'colleague', mine.user_id)
    seen = len(_said(run, 'acme-group'))
    run.stand_in.click('colleague', card, 0, group='acme-group')
    await run.until(lambda: len(_said(run, 'acme-group')) > seen)
    assert _said(run, 'acme-group')[seen] == texts.CARD_NOT_YOURS.en
    assert StagedAgent.last.rsplit('\n\n', 1)[-1] == 'start'


async def _card_for_options(run, *labels: str) -> tuple[list, str]:
    """The buttons and body of the card for a question with *labels*."""
    if not run.stand_in.cards_supported:
        pytest.skip('no buttons on this platform')
    linked = len(_said(run))
    run.say('start')
    await run.until(lambda: len(_said(run)) > linked)
    await _set(
        run,
        run.task_id,
        'waiting',
        wait_condition=_question('Which marketplace?', *labels),
    )
    await run.until(lambda: run.stand_in.cards(USER))
    [(card_id, buttons)] = run.stand_in.cards(USER)
    return [card_id, buttons], run.stand_in.card_bodies[-1]


async def test_long_options_are_listed_and_the_buttons_numbered(run):
    options = ('AE (United Arab Emirates)', 'SA (Saudi Arabia)', 'both')
    (card, buttons), body = await _card_for_options(run, *options)
    assert buttons == ['1', '2', '3']
    for number, option in enumerate(options, 1):
        assert f'{number}）{option}' in body
    seen = len(_said(run))
    run.stand_in.click(USER, card, 1)
    await run.until(lambda: len(_said(run)) > seen)
    assert StagedAgent.last.rsplit('\n\n', 1)[-1] == options[1]
    assert options[1] in run.stand_in.settled[-1], 'shown in full'


async def test_options_too_long_for_the_card_go_in_a_message(run):
    # Past this platform's card body, whatever it is.
    long = ADAPTERS[run.stand_in.platform].card_text_chars
    options = ('x' * long, 'y' * long)
    (_, buttons), body = await _card_for_options(run, *options)
    assert buttons == ['1', '2'] and options[0] not in body
    assert any(f'1）{options[0]}\n2）{options[1]}' in t for t in _said(run))


async def test_short_options_stay_as_words(run):
    (_, buttons), body = await _card_for_options(run, 'SA', 'AE', '全部')
    assert buttons == ['SA', 'AE', '全部'] and body == 'Which marketplace?'


async def test_what_buttons_cannot_say_is_a_numbered_list(run):
    linked = len(_said(run))
    run.say('start')
    await run.until(lambda: len(_said(run)) > linked)
    two = json.loads(_question('Which marketplace?', 'SA', 'AE'))
    two['pending_question']['questions'] *= 2
    await _set(run, run.task_id, 'waiting', wait_condition=json.dumps(two))
    await run.until(lambda: any('1）SA\n2）AE' in t for t in _said(run)))
    assert run.stand_in.cards(USER) == []
