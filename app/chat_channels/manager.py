"""Runs the connected bots: connections, messages, task reports."""

import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
import json
import logging
import re
import time

from sqlalchemy import select

from app import telemetry_chat
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.chat_channels import (
    actions,
    confirm,
    context as chat_context,
    delivery,
    errors,
    inflight,
    language,
    ledger,
    progress,
    resume,
    texts,
)
from app.chat_channels.base import ChatAdapter, Inbound
from app.chat_channels.bindings import (
    BindCodes,
    binding_token,
    find_binding,
    is_deactivated,
    remove_binding,
)
from app.chat_channels.cards import (
    CardBook,
    send_report,
)
from app.chat_channels.connection import Channel as _Channel, hold
from app.chat_channels.conversation import Conversation, Turn
from app.chat_channels.inflight import Messages
from app.chat_channels.registry import ADAPTERS
from app.chat_channels.slots import ChatSlots, evict_idle, make_room
from app.chat_channels.stopping import stopping
from app.chat_channels.watch import (
    delivered_line,
    family,
    is_end,
    load_tasks,
    result_files,
    titled,
    watch_task,
)
from app.chat_channels.wording import Wording
from app.database import async_session
from app.events.bus import event_bus
from app.models.chat_channel import ChatBinding, ChatChannel, ChatWatch
from app.models.task import Task
from app.models.user import User
from app.utils.crypto import decrypt_password

logger = logging.getLogger(__name__)

#: How long a shutdown waits for deliveries in flight.
STOP_GRACE = 3
#: Sweeps of the watched tasks are at least this far apart.
SWEEP_GAP = 0.05
#: Task events drive reports; this re-read only covers a missed one.
POLL_SECONDS = 30
#: Events after which a watched task may have something to say.
_TASK_EVENTS = frozenset({
    'agent_done',
    'task_failed',
    'task_question_parked',
    'task_questions',
    'task_update',
})
#: Finish a progress reply this long before the platform closes it.
WINDOW_MARGIN = 30
#: Tries at one task report, and the wait before the second (doubling).
REPORT_ATTEMPTS = 6
REPORT_RETRY_SECONDS = 30
_CODE_SHAPE = re.compile(r'^\s*VS-[A-Z0-9]{8}\s*$', re.IGNORECASE)


class ChatManager:
    def __init__(self):
        self.codes = BindCodes()
        self._channels: dict[str, _Channel] = {}
        self._cards = CardBook()
        self._slots = ChatSlots()
        self._conversations: dict[tuple[str, str], Conversation] = {}
        #: Redeliveries, and what a restart would cut off.
        self.messages = Messages(lambda: async_session())
        self._jobs: set[asyncio.Task] = set()
        #: Message turns running or waiting for their chat's turn.
        self._turns: set[asyncio.Task] = set()
        #: Jobs inside a send-and-record section (``delivering``): stop()
        #: never cancels one of them.
        self._delivering: set[asyncio.Task] = set()
        #: (card id, sender) of clicks being handled.
        self._clicking: set[tuple[str, str]] = set()
        #: Watch ids being reported right now.
        self._reporting: set[str] = set()
        #: (watch id, its created_at, key) -> a report still to get through.
        self._drafts: dict[tuple[str, str, str], delivery.Undelivered] = {}
        #: (platform, chat id) -> when a linked user last wrote there.
        self._heard: dict[tuple[str, str], float] = {}
        #: (platform, chat id) -> its progress timer.
        self._timers: dict[tuple[str, str], progress.ProgressTimer] = {}
        #: Chats with a progress update being made right now.
        self._updating: set[tuple[str, str]] = set()
        self._compactor = resume.Compactor(lambda: async_session())
        self._watcher: asyncio.Task | None = None
        self._wording = Wording(lambda: async_session())
        #: The watcher's event queue while it runs.
        self._events: asyncio.Queue | None = None
        self._swept = 0.0

    # ── Lifecycle ────────────────────────────────────────

    @contextmanager
    def delivering(self):
        """Hold off shutdown's cancel while a sent message is recorded.

        Every path that puts a message into a chat and then records that
        it went out (a task report and its files, a message's or a
        click's answer, a cut-off notice) runs both halves inside this.
        A job in here is never cancelled by ``stop()``: cutting between
        the send and its record makes the next boot send it again. The
        mark is set before the caller's first await, so ``stop()`` sees
        it in time; a send that will not finish is still cancelled after
        the second wait, and logged.
        """
        task = asyncio.current_task()
        if task is not None:
            self._delivering.add(task)
        try:
            yield
        finally:
            if task is not None:
                self._delivering.discard(task)

    async def start(self) -> None:
        async with async_session() as db:
            platforms = (await db.scalars(select(ChatChannel.platform))).all()
        for platform in platforms:
            await self.restart(platform)
        self._watcher = asyncio.create_task(self._watch_loop())

    async def stop(self) -> None:
        if self._watcher:
            self._watcher.cancel()
        if self._jobs:
            # Let what is being delivered finish: cut off between the
            # send and its record, it would be sent again next boot.
            await asyncio.wait(self._jobs, timeout=STOP_GRACE)
        for conversation in self._conversations.values():
            conversation.closed = True
        tasks = [self._watcher, *self._jobs, *self._turns]
        for platform in list(self._channels):
            await self.disconnect(platform)
        for task in tasks:
            if task and task not in self._delivering:
                task.cancel()
        # Sending and recording is never cut in half: the ones already
        # in it get a second wait of their own. One still not done after
        # that (a send retrying for minutes) is cancelled and logged.
        live = [task for task in tasks if task and task in self._delivering]
        if live:
            _, stuck = await asyncio.wait(live, timeout=STOP_GRACE)
            for task in stuck:
                logger.warning(
                    'chat delivery still running at shutdown: cancelled'
                )
                task.cancel()
        await asyncio.gather(*filter(None, tasks), return_exceptions=True)
        for conversation in list(self._conversations.values()):
            await conversation.close()
        self._watcher = None
        self._conversations.clear()
        chat_context.forget_all()
        self._timers.clear()
        self._heard.clear()
        self._slots.clear()
        self._cards.clear()
        self._drafts.clear()
        confirm.clear()
        # What was not answered is for the next run to speak of.
        self.messages = Messages(lambda: async_session())

    async def restart(self, platform: str) -> None:
        """(Re)connect *platform* with the stored credentials."""
        await self.disconnect(platform, reason='restarted')
        adapter_cls = ADAPTERS.get(platform)
        async with async_session() as db:
            row = await db.get(ChatChannel, platform)
        if adapter_cls is None or row is None:
            return
        try:
            credentials = json.loads(decrypt_password(row.credentials_enc))
        except Exception:
            logger.error('%s bot credentials cannot be read', platform)
            return
        channel = _Channel(adapter_cls(credentials))
        channel.task = asyncio.create_task(self._hold(channel))
        self._channels[platform] = channel

    async def disconnect(self, platform: str, reason: str = '') -> None:
        channel = self._channels.pop(platform, None)
        if channel and reason and channel.state == 'connected':
            telemetry_chat.channel_disconnected(platform, reason)
        if channel and channel.task:
            channel.task.cancel()
            await asyncio.gather(channel.task, return_exceptions=True)

    def status(self, platform: str) -> tuple[str, str | None]:
        channel = self._channels.get(platform)
        if channel is None:
            return 'stopped', None
        return channel.state, channel.error

    async def forget(self, binding_id: str) -> None:
        """Drop an unbound user's agent sessions."""
        for key in [k for k in self._conversations if k[0] == binding_id]:
            conversation = self._conversations.pop(key)
            chat_context.untrack(conversation)
            conversation.closed = True
            await conversation.close()

    async def _hold(self, channel: _Channel) -> None:
        await hold(self, channel)

    def busy(self) -> int:
        """Messages being answered and reports being delivered."""
        return len(self._jobs | self._turns)

    def _spawn(self, coroutine) -> None:
        job = asyncio.create_task(coroutine)
        self._jobs.add(job)
        job.add_done_callback(self._done)

    def _done(self, job: asyncio.Task) -> None:
        self._jobs.discard(job)
        if not job.cancelled() and job.exception():
            logger.error('chat job failed', exc_info=job.exception())

    # ── Messages ─────────────────────────────────────────

    async def handle(self, adapter: ChatAdapter, message: Inbound) -> None:
        """One inbound message, from whoever sent it."""
        platform = adapter.platform
        if self.messages.duplicate(platform, message.message_id):
            return
        codes = self.codes.found_in(message.text)
        async with async_session() as db:
            silenced = await is_deactivated(db, platform, message.sender_id)
        if silenced:
            for code in codes:
                self.codes.take(platform, code)
            return
        if message.picked:
            await actions.clicked(self, adapter, message)
            return
        # A message with a code in it is about linking, never the agent's.
        if codes or _CODE_SHAPE.match(message.text):
            reads = language.read(message.text, adapter.default_language)
            answer = await self.codes.redeem(
                async_session, message, platform, codes, reads
            )
            if answer:
                await delivery.tracked(
                    adapter, adapter.reply(message, answer, final=True)
                )
            return
        async with async_session() as db:
            binding = await find_binding(db, platform, message.sender_id)
        if binding is None:
            reads = language.read(message.text, adapter.default_language)
            await delivery.tracked(
                adapter,
                adapter.reply(message, texts.NOT_BOUND.of(reads), final=True),
            )
            return
        conversation = self._conversation(
            binding, message.chat_id, message.is_group
        )
        self._heard[(platform, message.chat_id)] = time.monotonic()
        reads = await language.heard(async_session, adapter, message)
        unread_voice = message.voice and (
            not message.text or message.voice_unread
        )
        if unread_voice and not message.text:
            # Audio with no transcript from the platform: say so, never
            # leave the message silently unanswered.
            telemetry_chat.message_received(
                platform,
                is_group=message.is_group,
                has_file=False,
                user_id=conversation.user_id,
            )
            await self._answer(
                adapter,
                message,
                texts.VOICE_NOT_READ.of(reads),
                in_reply=True,
            )
            return
        if await actions.typed(
            self, adapter, conversation, message.text, reads
        ):
            return
        telemetry_chat.message_received(
            platform,
            is_group=message.is_group,
            has_file=bool(message.files),
            user_id=conversation.user_id,
        )
        # Only a message the agent answers takes a slot.
        counted = bool(message.text)
        if counted and not self._slots.enter(conversation.key):
            await delivery.try_reply(
                adapter, message, texts.CHAT_LIMIT.of(reads), final=True
            )
            return
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = started + adapter.reply_window - WINDOW_MARGIN
        await self.messages.began(conversation, message.message_id)
        if message.text:
            await delivery.try_reply(
                adapter, message, texts.WORKING.of(reads), final=False
            )
        turn = asyncio.create_task(
            self._finished(self._turn(adapter, conversation, message, reads))
        )
        self._turns.add(turn)
        turn.add_done_callback(self._turns.discard)
        if counted:
            turn.add_done_callback(
                lambda _: self._slots.leave(conversation.key)
            )
        done, _ = await asyncio.wait(
            {turn}, timeout=max(deadline - loop.time(), 0)
        )
        if not done:
            await delivery.try_reply(
                adapter, message, texts.STILL_WORKING.of(reads), final=True
            )
        answer = await turn
        if conversation.closed:
            return
        text = answer.text or errors.turn_failure(
            answer.category, reads, answer.detail
        )
        if unread_voice:
            # A caption next to unread audio: answer the caption, and
            # say the voice itself was not read.
            text = f'{texts.VOICE_NOT_READ.of(reads)}\n{text}'
        with self.delivering():
            if await self._answer(adapter, message, text, in_reply=bool(done)):
                await self.messages.answered(conversation, message.message_id)
        await actions.offer(self, adapter, conversation)
        telemetry_chat.reply_sent(
            platform,
            is_group=message.is_group,
            outcome=answer.outcome,
            seconds=loop.time() - started,
            sent_file=False,
        )

    async def _finished(self, turn) -> Turn:
        """The turn's answer; one that says so when it broke."""
        try:
            return await turn
        except Exception:
            logger.exception('chat message failed')
            return Turn('', 'error')

    async def _answer(
        self,
        adapter: ChatAdapter,
        message: Inbound,
        text: str,
        *,
        in_reply: bool,
    ) -> bool:
        """Get a turn's answer to the chat: as the reply while that is
        open, else as a message, again until the bot is back."""
        platform = adapter.platform
        async with async_session() as db:
            if await is_deactivated(db, platform, message.sender_id):
                return True  # nobody to tell
        if in_reply and await delivery.try_reply(
            adapter, message, text, final=True
        ):
            return True

        def current() -> ChatAdapter:
            channel = self._channels.get(platform)
            return channel.adapter if channel else adapter

        return await delivery.send_until_sent(current, message, text)

    def _conversation(
        self, binding: ChatBinding, chat_id: str, is_group: bool
    ) -> Conversation:
        key = (binding.id, chat_id)
        if key not in self._conversations:
            conversation = Conversation(
                binding_id=binding.id,
                user_id=binding.user_id,
                token=binding_token(binding),
                platform=binding.platform,
                sender_id=binding.external_id,
                chat_id=chat_id,
                is_group=is_group,
            )
            self._conversations[key] = conversation
            chat_context.track(conversation)
        return self._conversations[key]

    async def _turn(
        self,
        adapter: ChatAdapter,
        conversation: Conversation,
        message: Inbound,
        reads: str,
    ) -> Turn:
        """The answer to one message: its files, then the agent."""
        async with conversation.lock:
            if conversation.closed:
                return Turn('', 'closed')
            names, problems = await delivery.take_files(
                adapter, conversation, message.files, reads
            )
            if not message.text:
                if names:
                    problems.append(
                        texts.FILE_RECEIVED.of(reads, names=', '.join(names))
                    )
                    # The next turn must know this came last: its "that
                    # file" is the upload, not an earlier delivery.
                outcome = 'ok' if names else 'error'
                return Turn('\n'.join(problems), outcome)
            turn = await self._ask(conversation, message.text, reads)
            answer = turn.text or errors.turn_failure(
                turn.category, reads, turn.detail
            )
            text = '\n'.join([*problems, answer])
            return Turn(text, turn.outcome, turn.category, turn.detail)

    async def _ask(
        self, conversation: Conversation, text: str, reads: str
    ) -> Turn:
        await make_room(self._conversations.values(), conversation)
        async with async_session() as db:
            user = await db.get(User, conversation.user_id)

        async def on_task(task_id: str) -> None:
            async with async_session() as db:
                started = await watch_task(
                    db,
                    conversation.binding_id,
                    conversation.chat_id,
                    conversation.is_group,
                    task_id,
                )
            # The session's own doing: it knows this task is at work.
            conversation.told[task_id] = 'running'
            chat = (conversation.platform, conversation.chat_id)
            if started and (timer := self._timers.get(chat)):
                timer.restart()
            # A new watch needs its timer now, not at the next event.
            self._wake()

        profile_id = (user and user.default_profile_id) or DEFAULT_PROFILE_ID
        turn = await resume.ask(
            async_session,
            conversation,
            text,
            profile_id=profile_id,
            on_task=on_task,
            task_list=ledger.for_turn(async_session, conversation),
            language=reads,
        )
        lost, conversation.unstaged = conversation.unstaged, []
        if not lost:
            return turn
        lines = [texts.FILE_FAILED.of(reads, name=name) for name in lost]
        lines.append(
            turn.text or errors.turn_failure(turn.category, reads, turn.detail)
        )
        return Turn('\n'.join(lines), turn.outcome, turn.category, turn.detail)

    # ── Task reports ─────────────────────────────────────

    async def _watch_loop(self) -> None:
        events = self._events = event_bus.subscribe()
        try:
            while not stopping():
                await self._next_wake(events)
                try:
                    await evict_idle(self._conversations.values())
                    await self.check_watches()
                    if self._compactor.due_now():
                        self._spawn(self._compactor.run(self._conversation))
                except Exception:
                    logger.exception('chat task reports failed')
        finally:
            event_bus.unsubscribe(events)

    def _wake(self) -> None:
        """Have the watcher look now."""
        if self._events:
            self._events.put_nowait('{"type": "task_update"}')

    async def _next_wake(self, events: asyncio.Queue) -> None:
        """Return on a task event, a due timer or the backstop poll."""
        now = time.monotonic()
        due = [t.due - now for t in self._timers.values()]
        try:
            async with asyncio.timeout(max(min([POLL_SECONDS, *due]), 0.05)):
                while json.loads(await events.get())['type'] not in (
                    _TASK_EVENTS
                ):
                    pass
        except TimeoutError:
            pass
        # A burst of events (many tasks moving) is one look, not many.
        await asyncio.sleep(max(self._swept + SWEEP_GAP - now, 0))
        while not events.empty():
            events.get_nowait()
        self._swept = time.monotonic()

    async def check_watches(self) -> None:
        """Report what is new; time progress for what still runs."""
        running: dict[tuple[str, str], dict[str, ChatWatch]] = {}
        async with async_session() as db:
            await ledger.prune(db)
            watches = (await db.scalars(select(ChatWatch))).all()
            tasks, children = await load_tasks(db, watches)
            bindings = {b.id: b for b in await db.scalars(select(ChatBinding))}
            for watch in watches:
                task = tasks.get(watch.task_id)
                if task is None:
                    await db.delete(watch)
                    continue
                found = await family(db, task, children.get(task.id, []))
                binding = bindings.get(watch.binding_id)
                if binding:
                    user = await db.get(User, binding.user_id)
                    if user and not user.is_active:
                        continue
                if found.active and binding:
                    chat = (binding.platform, watch.chat_id)
                    running.setdefault(chat, {})[watch.task_id] = watch
                if watch.id in self._reporting:
                    continue
                if not found.key:
                    watch.last_status = ''
                elif found.key != watch.last_status:
                    draft = self._drafts.get((
                        watch.id,
                        watch.created_at,
                        found.key,
                    ))
                    if draft and draft.not_before > time.monotonic():
                        continue
                    self._reporting.add(watch.id)
                    self._spawn(self._report(watch.id))
            await db.commit()
        for chat in set(self._timers) - set(running):
            del self._timers[chat]
        for chat, watched in running.items():
            timer = self._timers.setdefault(
                chat, progress.ProgressTimer.start()
            )
            self._tick(chat, list(watched.values()), timer)

    def _tick(
        self,
        chat: tuple[str, str],
        watches: list[ChatWatch],
        timer: progress.ProgressTimer,
    ) -> None:
        """Make the update that is due, unless the user is talking."""
        now = time.monotonic()
        if timer.due > now or chat in self._updating:
            return
        if self._talking(chat):
            # Held, not skipped: one update once the chat is quiet.
            timer.due = max(
                self._quiet_from(chat), now + progress.first_interval() / 10
            )
            return
        timer.due = now + timer.interval(timer.sent + 1)
        self._updating.add(chat)
        self._spawn(self._report_progress(chat, watches, timer))

    def _quiet_from(self, chat: tuple[str, str]) -> float:
        """When the chat will have been quiet long enough."""
        heard = self._heard.get(chat)
        return 0 if heard is None else heard + progress.first_interval()

    def _talking(self, chat: tuple[str, str]) -> bool:
        """A user wrote a moment ago, or is waiting for an answer."""
        return time.monotonic() < self._quiet_from(chat) or any(
            c.lock.locked()
            for c in self._conversations.values()
            if (c.platform, c.chat_id) == chat
        )

    async def _report_progress(
        self,
        chat: tuple[str, str],
        watches: list[ChatWatch],
        timer: progress.ProgressTimer,
    ) -> None:
        try:
            await self._update(chat, watches, timer)
        finally:
            self._updating.discard(chat)

    async def _update(
        self,
        chat: tuple[str, str],
        watches: list[ChatWatch],
        timer: progress.ProgressTimer,
    ) -> None:
        async with async_session() as db:
            binding = await db.get(ChatBinding, watches[0].binding_id)
            if binding:
                binding = await find_binding(
                    db, binding.platform, binding.external_id
                )
        channel = binding and self._channels.get(binding.platform)
        if not channel or channel.state != 'connected':
            return
        tasks, seen = await progress.running(async_session, watches)
        if not tasks:
            return
        chat_id, is_group = chat[1], watches[0].is_group
        started, outcome = time.monotonic(), 'ok'
        following = timer.interval(timer.sent + 1)
        reads = await language.of(
            async_session, channel.adapter, chat_id, binding.external_id
        )
        line = texts.NO_CHANGE.of(reads, every=progress.every(following, reads))
        if seen != timer.seen:
            line, outcome = await self._wording.update(
                self._conversation(binding, chat_id, is_group),
                tasks,
                following,
                reads,
            )
            # The turn took a while: nothing to add if it all ended.
            if not (await progress.running(async_session, watches))[0]:
                return
        if self._talking(chat):
            # They wrote while it was being worded: hold it.
            timer.due = self._quiet_from(chat)
            return
        # The timer is settled before the send: a task added while the
        # message is going out restarts it, and that must stand.
        timer.seen = seen
        timer.sent += 1
        timer.due = started + following
        await delivery.post(channel.adapter, chat_id, is_group, line)
        telemetry_chat.reply_sent(
            binding.platform,
            is_group=is_group,
            outcome=outcome,
            seconds=time.monotonic() - started,
            sent_file=False,
        )

    async def _report(self, watch_id: str) -> None:
        try:
            await self._report_once(watch_id)
        finally:
            self._reporting.discard(watch_id)

    async def _report_once(self, watch_id: str) -> None:
        async with async_session() as db:
            watch = await db.get(ChatWatch, watch_id)
            if watch is None:
                return
            task = await db.get(Task, watch.task_id)
            binding = await db.get(ChatBinding, watch.binding_id)
            if binding:
                binding = await find_binding(
                    db, binding.platform, binding.external_id
                )
        if task is None or binding is None:
            return
        channel = self._channels.get(binding.platform)
        if channel is None or channel.state != 'connected':
            return  # keep the watch; report once the bot is back
        adapter = channel.adapter
        async with async_session() as db:
            found = await family(db, task)
        key, created = found.key, watch.created_at
        since = max(created, watch.reported_at or '')
        # A check that began before the last report ended still sees the
        # watch unreported; the row just read is what counts.
        if not key or key == watch.last_status:
            return
        started = time.monotonic()
        conversation = self._conversation(
            binding, watch.chat_id, watch.is_group
        )
        reads = await language.of(
            async_session, adapter, watch.chat_id, binding.external_id
        )
        entry = (watch_id, created, key)
        draft = self._drafts.setdefault(entry, inflight.draft_of(watch, key))
        sent = False
        try:
            # Files first: the wording turn is told what really arrived,
            # so it never has to assume.
            if is_end(key):
                async with async_session() as db:
                    files = await result_files(db, watch.task_id, since)
                with self.delivering():
                    await delivery.send_results(
                        adapter,
                        watch,
                        files,
                        draft,
                        reads,
                        partial(
                            inflight.note_files,
                            async_session,
                            watch_id,
                            created,
                            key,
                            draft,
                        ),
                    )
            if draft.answer is None:
                answer, draft.outcome = await self._wording.report(
                    conversation, watch, found, draft.names, reads
                )
                draft.answer = titled(found.subject, answer)
            with self.delivering():
                sent_line = await send_report(
                    self._cards, adapter, watch, found, draft.answer, reads
                )
                sent = True
                await self._book_report(
                    entry,
                    watch_id,
                    created,
                    key,
                    conversation,
                    draft,
                    sent_line,
                )
        except Exception as error:
            if sent:
                raise
            draft.attempts += 1
            if draft.attempts < REPORT_ATTEMPTS:
                wait = REPORT_RETRY_SECONDS * 2 ** (draft.attempts - 1)
                draft.not_before = time.monotonic() + wait
                logger.warning(
                    '%s report not sent: %s', adapter.platform, error
                )
                return
            logger.error('%s report given up: %s', adapter.platform, error)
            await self._book_report(
                entry, watch_id, created, key, conversation, draft, None
            )
        telemetry_chat.reply_sent(
            binding.platform,
            is_group=watch.is_group,
            outcome=draft.outcome,
            seconds=time.monotonic() - started,
            sent_file=bool(draft.names),
        )

    async def _book_report(
        self,
        entry: tuple[str, str, str],
        watch_id: str,
        created: str,
        key: str,
        conversation: Conversation,
        draft: delivery.Undelivered,
        sent_line: str | None,
    ) -> None:
        """Record what the report did: the watch's last status and when
        it was told (so a restart does not tell it again), and the
        "already sent" lines the next agent turn is shown. *sent_line*
        is None when no message went out."""
        del self._drafts[entry]
        async with async_session() as db:
            row = await db.get(ChatWatch, watch_id)
            # Subscribed again while we reported: leave it for the next.
            if row and row.created_at == created:
                row.last_status = key
                if is_end(key):
                    row.reported_at = datetime.now(UTC).isoformat()
                await db.commit()
        # Booked first: what goes out is never sent again because
        # noting it for the agent failed.
        if sent_line is not None:
            await resume.note(
                async_session, conversation, resume.at_now(sent_line)
            )
            if is_end(key):
                await resume.note(
                    async_session, conversation, delivered_line(draft.names)
                )

    async def unbind(self, binding_id: str) -> None:
        async with async_session() as db:
            binding = await db.get(ChatBinding, binding_id)
            if binding:
                await remove_binding(db, binding)
        await self.forget(binding_id)


chat_manager = ChatManager()
chat_context.use_sessions(lambda: async_session())
