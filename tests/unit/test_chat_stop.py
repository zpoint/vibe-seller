"""A stop request ends a chat-channel loop even when the call it lands in
turns it into an ordinary error."""

import asyncio

import pytest

from app.chat_channels import delivery, manager as manager_module, resume
from app.chat_channels.base import Inbound
from app.chat_channels.deliveries import Deliveries
from app.chat_channels.manager import ChatManager

pytestmark = pytest.mark.unit


async def _cancelled_inside_a_library_call() -> None:
    """The cancel arrives in the call and comes out as the call's error."""
    asyncio.current_task().cancel()
    try:
        await asyncio.sleep(0)
    except asyncio.CancelledError:
        raise ConnectionError('no active connection') from None


class WentRound(BaseException):
    """The loop made another call. Not an ``Exception``: the loops under
    test catch those."""


async def _finish(coroutine) -> None:
    """Run it as its own task: it must end, by itself or cancelled."""
    [result] = await asyncio.gather(
        asyncio.create_task(coroutine), return_exceptions=True
    )
    assert not isinstance(result, WentRound), 'the stop was swallowed'


class _Once:
    """Ends the loop with ``WentRound`` on a second call."""

    def __init__(self, then):
        self.calls = 0
        self.then = then

    async def __call__(self, *_args, **_kwargs):
        self.calls += 1
        if self.calls > 1:
            raise WentRound
        if self.then:
            await self.then()


async def test_the_watcher_stops(monkeypatch):
    manager = ChatManager()
    monkeypatch.setattr(manager, '_next_wake', _Once(None))
    monkeypatch.setattr(manager, '_compactor', resume.Compactor(None))
    monkeypatch.setattr(manager._compactor, 'due_now', lambda: False)
    monkeypatch.setattr(
        manager, 'check_watches', _cancelled_inside_a_library_call
    )
    await _finish(manager._watch_loop())
    assert manager._next_wake.calls == 1


async def test_a_connection_is_not_reopened():
    manager = ChatManager()
    run = _Once(_cancelled_inside_a_library_call)

    class Adapter:
        platform = 'fake'

    Adapter.run = run
    await _finish(manager._hold(manager_module._Channel(Adapter())))
    assert run.calls == 1


async def test_an_undelivered_answer_is_not_retried(monkeypatch):
    monkeypatch.setattr(delivery, 'SEND_RETRY_SECONDS', (0, 0))
    send = _Once(_cancelled_inside_a_library_call)

    class Adapter:
        platform = 'fake'

    Adapter.send = send
    message = Inbound('m', 'u', 'c', False, 'hi', 'r')
    await _finish(delivery.send_until_sent(Adapter, message, 'answer'))
    assert send.calls == 1


async def test_the_compactor_leaves_the_rest(monkeypatch):
    async def two_due(_db):
        return [(1, 1), (2, 2)]

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

    async def swallow(*_args):
        compacted.append(_args[0])
        try:
            await _cancelled_inside_a_library_call()
        except ConnectionError:
            pass  # as ``compact`` logs and moves on

    compacted: list = []
    monkeypatch.setattr(resume, 'due', two_due)
    compactor = resume.Compactor(Db)
    monkeypatch.setattr(compactor, '_one', swallow)
    await _finish(compactor.run(None))
    assert compacted == [1]


async def test_nested_delivery_sections_stay_held_until_the_outermost_ends():
    deliveries = Deliveries()
    task = asyncio.current_task()
    with deliveries.section():
        assert deliveries.holding(task)
        with deliveries.section():
            assert deliveries.holding(task)
        assert deliveries.holding(task)
    assert not deliveries.holding(task)
