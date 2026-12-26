"""One chat with one bound user: its agent session and its files."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import logging
import mimetypes
import time

from app import attachment_uploads
from app.chat_channels import texts, words
from app.chat_channels.agent import ChatAgentSession, new_session
from app.chat_channels.jobs import Jobs
from app.chat_channels.language import writes_in
from app.uploads import ATTACHMENT_MAX_UPLOAD_BYTES
from app.utils.moment import moment

logger = logging.getLogger(__name__)

#: Longest one agent turn may take before the session is dropped.
TURN_SECONDS = 900
#: The same for a turn wording a server notice.
NOTICE_SECONDS = 60
#: Messages carried into a new session after eviction.
HISTORY_LIMIT = 40
#: Files a chat can have waiting to be used.
PENDING_FILES = 10


@dataclass
class PendingFile:
    """A file from the chat that no task has taken yet."""

    name: str
    data: bytes
    upload_id: str = ''
    #: No turn of the agent has been told of it yet.
    new: bool = True


def _is_number(cell: str) -> bool:
    try:
        float(cell.replace(',', ''))
    except ValueError:
        return False
    return True


def file_facts(name: str, data: bytes) -> str:
    """What the server knows about an uploaded file, for its notice line.

    The chat cannot open an uploaded file: its size and, for text, the
    first line (a header row's column names) say what was sent.
    """
    facts = f'{len(data)} bytes'
    first = data.split(b'\n', 1)[0].strip()
    try:
        line = first.decode('utf-8')
    except UnicodeDecodeError:
        return facts
    if not line or len(line) > 200 or not line.isprintable():
        return facts
    delim = '\t' if name.lower().endswith(('.tsv', '.tab')) else ','
    cells = [c.strip().strip('"') for c in line.split(delim)]
    header = (
        delim in line
        and 2 <= len(cells) <= 40
        and all(0 < len(c) <= 60 for c in cells)
        and not any(_is_number(c) for c in cells)
    )
    if header:
        return f'{facts}; columns: {", ".join(cells)}'
    return f'{facts}; first line: {line[:80]}'


def upload_line(name: str, upload_id: str, data: bytes, new: bool) -> str:
    """One line of the "Files the user sent in this chat" notice."""
    facts = file_facts(name, data)
    if new:
        return (
            f'- {name}: {upload_id} (new: the user uploaded it since your '
            'last reply, it is the latest file they sent, and they had '
            f'asked nothing about it before this message; {facts})'
        )
    return f'- {name}: {upload_id} ({facts})'


class _Gone:
    """A turn that closed its session: nothing to conclude from it."""

    cli_session_id = 'unknown'


@dataclass(frozen=True)
class Turn:
    """What one agent turn produced."""

    #: '' when the agent gave no reply.
    text: str
    #: ok | error | timeout
    outcome: str
    #: The classified AI failure (``app.chat_channels.errors``) when the
    #: turn failed for one; the manager words it server-side.
    category: str | None = None
    #: The provider's raw message for that failure, if any (never sent
    #: as-is: only a sanitized short detail for an unknown error).
    detail: str = ''


class FileTooLarge(Exception):
    """A chat file over the size a task can take."""


def clock_line(now: datetime | None = None) -> str:
    """The server's current date and time, for every turn.

    The CLI writes "Today's date is ..." into a session's first user
    message only: a chat resumed days later would otherwise still read
    the old date (and a live session never updates it).
    """
    return f'[Vibe Seller] Current date and time: {moment(now)}.'


def sent_notice(lines: list[str]) -> str:
    """The block telling a turn what the server already sent this chat.

    Both the next user turn and a notice wording turn are given it: a
    notice only lists what still runs, so without this it would report
    a delivered result as not delivered yet.
    """
    told = '\n'.join(f'- {line}' for line in lines)
    return f'[Vibe Seller notice] Already sent to this chat:\n{told}'


def _failure(session) -> tuple[str | None, str]:
    """(category, provider detail) of the turn that just ran."""
    category = getattr(session, 'error_category', None)
    if not category:
        return None, ''
    detail = (
        getattr(session, '_last_result_event', '')
        or getattr(session, '_result_text', '')
        or ''
    )
    return category, str(detail)


@dataclass
class Conversation:
    """State that outlives the agent session (which idles out)."""

    binding_id: str
    user_id: str
    token: str
    platform: str
    chat_id: str
    is_group: bool
    #: The bound person's id on the platform.
    sender_id: str = ''
    #: Unlinked or shutting down: no new agent, no answer.
    closed: bool = False
    #: Turns run one at a time, in arrival order.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: The chat's stored row has one writer at a time: two reports ending
    #: together would otherwise both create it.
    row_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    session: ChatAgentSession | None = None
    #: Task id -> the state the agent's session knows it in
    #: (``ledger.render``).
    told: dict[str, str] = field(default_factory=dict)
    #: The session's scheduled jobs; while any, its process is kept.
    jobs: Jobs = field(default_factory=Jobs)
    #: Sends what a scheduled turn says into the chat.
    on_wake: Callable[[str], Awaitable[None]] | None = None
    #: Called with a task a scheduled turn started or steered.
    on_own_task: Callable[[str], Awaitable[None]] | None = None
    #: Tells the chat of a scheduled turn that failed.
    on_wake_failed: Callable[[str, str], Awaitable[None]] | None = None
    #: Tells the chat its jobs are gone: (jobs, the reason's ``texts.Line``).
    on_jobs_dropped: Callable[..., Awaitable[None]] | None = None
    #: The ``resume.launch_key`` the live session was started under.
    launch: str = ''
    history: list[dict] = field(default_factory=list)
    #: Main-agent context size of the last turn's latest call (tokens).
    last_context_tokens: int | None = None
    files: list[PendingFile] = field(default_factory=list)
    last_used: float = field(default_factory=time.monotonic)
    #: Lines the server sent since the agent's last turn.
    notes: list[str] = field(default_factory=list)
    #: Waiting files that could not be staged, not yet told to the user.
    unstaged: list[str] = field(default_factory=list)
    #: Notice sessions share their launch files, so they take turns.
    _notice_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def key(self) -> str:
        digest = hashlib.sha256(self.chat_id.encode()).hexdigest()[:12]
        return f'__chat_{self.binding_id}_{digest}__'

    def add_file(self, name: str, data: bytes) -> list[str]:
        """Keep a file for the next task; the names of older ones that no
        longer fit."""
        if len(data) > ATTACHMENT_MAX_UPLOAD_BYTES:
            raise FileTooLarge(name)
        files = [*self.files, PendingFile(name, data)]
        self.files = files[-PENDING_FILES:]
        return [f.name for f in files[:-PENDING_FILES]]

    async def close(self) -> None:
        session, self.session = self.session, None
        if session:
            await session.stop()

    async def drop_jobs(self, reason) -> None:
        """The session that held the jobs will not be resumed: end them,
        and tell the chat."""
        jobs = dict(self.jobs)
        if not jobs:
            return
        self.jobs.clear()
        self.jobs.told.clear()
        if self.jobs.save:
            await self.jobs.save()
        if self.on_jobs_dropped:
            await self.on_jobs_dropped(jobs, reason)

    async def ask(
        self,
        text: str,
        *,
        profile_id: str,
        on_task,
        tasks: str = '',
        resume: str = '',
        language: str = '',
    ) -> Turn:
        """Run one turn. Hold ``lock``."""
        self.last_used = time.monotonic()
        note = await self._offer_files()
        notes = self._take_notes()
        parts = [
            *filter(None, [tasks, *notes, note]),
            clock_line(),
            writes_in(language) if language else '',
            text,
        ]
        prompt = '\n\n'.join(filter(None, parts))
        if self.session and self.session._task and not self.session.running:
            await self.close()
        fresh = self.session is None
        answer, outcome, category, detail = await self._run(
            prompt, text, profile_id, on_task, resume
        )
        if fresh and resume and not (self.session or _Gone).cli_session_id:
            # The stored session cannot be resumed (its transcript is
            # gone): start over, with the recent messages inline.
            logger.warning('chat session %s not resumed', self.key)
            await self.close()
            await self.drop_jobs(texts.JOBS_LOST)
            answer, outcome, category, detail = await self._run(
                prompt, text, profile_id, on_task, ''
            )
            self.told.clear()  # it never saw the earlier lists
        if outcome != 'ok':
            self.told.clear()  # nor, perhaps, this one
        self.last_used = time.monotonic()
        self.history = [
            *self.history,
            # Without the task list: it is rendered fresh each turn. The
            # files the user sent stay with the message, so a later
            # notice turn reading "that file" sees which one the user
            # sent.
            {
                'role': 'user',
                'content': '\n\n'.join([*notes, *filter(None, [note]), text]),
            },
            {'role': 'assistant', 'content': answer},
        ][-HISTORY_LIMIT:]
        if outcome == 'ok' and not answer:
            outcome = 'error'
        return Turn(answer, outcome, category, detail)

    async def _run(
        self, prompt: str, said: str, profile_id: str, on_task, resume: str
    ) -> tuple[str, str, str | None, str]:
        """(answer, outcome, error category, detail) of one turn in the
        live or a new session."""
        if self.closed:
            return '', 'closed', None, ''
        if self.session is None:
            self.session = new_session(
                self.key,
                token=self.token,
                profile_id=profile_id,
                history=list(self.history),
                on_task=on_task,
                is_group=self.is_group,
                resume=resume,
                jobs=self.jobs,
                on_wake=self.on_wake,
                on_own_task=self.on_own_task,
                on_wake_failed=self.on_wake_failed,
            )
            # A new session reports its own size; an older turn's is moot.
            self.last_context_tokens = None
        answer, outcome, category, detail = '', 'ok', None, ''
        words.remember(self.key, said)
        session = self.session
        try:
            async with asyncio.timeout(TURN_SECONDS):
                answer = await session.ask(prompt)
            category, detail = _failure(session)
        except TimeoutError:
            outcome = 'timeout'
            await self.close()
        except Exception:
            logger.exception('chat turn failed (%s)', self.platform)
            outcome = 'error'
            await self.close()
        finally:
            words.forget(self.key)
        context = getattr(session, 'context_tokens', None)
        if context is not None:
            self.last_context_tokens = context
        return answer, outcome, category, detail

    def _take_notes(self) -> list[str]:
        """What the chat was told meanwhile, for the agent to know."""
        notes, self.notes = self.notes, []
        return [sent_notice(notes)] if notes else []

    async def word_notice(
        self,
        notice: str,
        *,
        profile_id: str,
        history: list[dict] | None = None,
        sent: list[str] | tuple[str, ...] = (),
    ) -> Turn:
        """Have an agent word a server notice.

        Its own short-lived session, able only to read tasks, with a time
        cap: it never takes ``lock``, so it never delays the user.

        *history* is the recent exchanges (default: the in-memory
        history); *sent* the lines the server already put into this chat
        that no agent turn was told yet (``resume.notice_context``). It
        is only read here: the next user turn is still told them.
        """

        async def nothing(_task_id: str) -> None:
            pass

        recent = (self.history if history is None else history)[-6:]
        session = new_session(
            f'{self.key}notice',
            token=self.token,
            profile_id=profile_id,
            history=list(recent),
            on_task=nothing,
            is_group=self.is_group,
            read_only=True,
        )
        answer, outcome, category, detail = '', 'ok', None, ''
        already = sent_notice(list(sent)) if sent else ''
        prompt = '\n\n'.join(filter(None, [clock_line(), already, notice]))
        async with self._notice_lock:
            try:
                async with asyncio.timeout(NOTICE_SECONDS):
                    answer = await session.ask(prompt)
                category, detail = _failure(session)
            except TimeoutError:
                outcome = 'timeout'
            except Exception:
                logger.exception('chat notice failed (%s)', self.platform)
                outcome = 'error'
            finally:
                await session.stop()
        if outcome == 'ok' and not answer:
            outcome = 'error'
        return Turn(answer, outcome, category, detail)

    async def _offer_files(self) -> str:
        """Stage waiting files for ``attachment_uploads`` and say so.

        A file stays offered until a task takes it; an id that expired
        first is staged again.
        """
        keep, lines = [], []
        for pending in self.files:
            record = (
                await attachment_uploads.load_record(pending.upload_id)
                if pending.upload_id
                else None
            )
            if record and record.get('status') == 'consumed':
                continue
            if not record or record.get('expires_at', 0) < time.time() + 60:
                try:
                    pending.upload_id = await self._stage(pending)
                except attachment_uploads.UploadError as error:
                    logger.warning('chat file not staged: %s', error)
                    self.unstaged.append(pending.name)
                    continue
            keep.append(pending)
            # What a turn cannot see for itself: without it, "that
            # file" read as one delivered earlier.
            lines.append(
                upload_line(
                    pending.name, pending.upload_id, pending.data, pending.new
                )
            )
            pending.new = False
        self.files = keep
        if not lines:
            return ''
        return (
            '[Vibe Seller notice] Files the user sent in this chat. To '
            'work on one, pass its id in attachment_uploads of '
            'create_task or send_message:\n' + '\n'.join(lines)
        )

    async def _stage(self, pending: PendingFile) -> str:
        mime = mimetypes.guess_type(pending.name)[0]
        minted = await asyncio.to_thread(
            attachment_uploads.create_upload,
            self.user_id,
            pending.name,
            mime or 'application/octet-stream',
            len(pending.data),
            '',
        )

        async def chunks():
            yield pending.data

        await attachment_uploads.stage_stream(minted['upload_id'], chunks())
        return minted['upload_id']
