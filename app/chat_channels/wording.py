"""What the chat is told about its tasks, worded by an agent.

A progress update and a task report are each worded by a short read-only
agent turn. What that turn needs is put in front of it here; when it
fails, the chat still gets what the server knows by itself, never a
message calling something of the user's failed.
"""

import asyncio
import logging

from app.ai.profiles import DEFAULT_PROFILE_ID
from app.chat_channels import (
    errors,
    language,
    ledger,
    progress,
    resume,
    texts,
)
from app.chat_channels.conversation import Conversation, Turn
from app.chat_channels.watch import (
    Family,
    given_files,
    notice,
    plain_result,
    urgent_line,
)
from app.models.chat_channel import ChatWatch
from app.models.task import Task
from app.models.user import User

logger = logging.getLogger(__name__)

#: Notice turns run at once; more wait their turn.
MAX_WORDING = 2


class Wording:
    def __init__(self, sessions):
        self._sessions = sessions
        self._slots = asyncio.Semaphore(MAX_WORDING)

    async def _word(
        self, conversation: Conversation, prompt: str, reads: str
    ) -> Turn:
        async with self._sessions() as db:
            user = await db.get(User, conversation.user_id)
        profile_id = (user and user.default_profile_id) or DEFAULT_PROFILE_ID
        # What the chat was already sent since its last turn (a result, a
        # question): a notice only lists what still runs, so the wording
        # turn must know them to tell a delivered result from a missing one.
        history, sent = await resume.notice_context(
            self._sessions, conversation
        )
        async with self._slots:
            return await conversation.word_notice(
                language.worded_in(prompt, reads),
                profile_id=profile_id,
                history=history,
                sent=sent,
            )

    async def update(
        self,
        conversation: Conversation,
        tasks: list[Task],
        following: float,
        reads: str,
    ) -> tuple[str, str]:
        """(line, outcome) of one progress update on *tasks*."""
        async with self._sessions() as db:
            steps = [await ledger.latest_step(db, t, 200) for t in tasks]
        turn = await self._word(
            conversation, progress.notice(tasks, steps, following), reads
        )
        if turn.text:
            return turn.text, turn.outcome
        if turn.category:
            # The tasks run on: only the wording of the update failed.
            line = errors.account_problem(turn.category, reads)
            return line or texts.STILL_WORKING.of(reads), turn.outcome
        line = texts.NO_CHANGE.of(reads, every=progress.every(following, reads))
        return line, turn.outcome

    async def report(
        self,
        conversation: Conversation,
        watch: ChatWatch,
        found: Family,
        names: list[str],
        reads: str,
    ) -> tuple[str, str]:
        """(answer, outcome) of the report on *found*; *names* are the
        files already delivered for it."""
        answer = urgent_line(found, reads)
        if answer is not None:
            return answer, 'ok'
        async with self._sessions() as db:
            given = await given_files(db, found.subject.id)
            listing = await ledger.render(
                db,
                watch.binding_id,
                watch.chat_id,
                is_group=watch.is_group,
                head=ledger.FOR_A_REPORT,
                ids=False,
            )
        parts = [notice(found, names, given), listing]
        turn = await self._word(
            conversation, '\n\n'.join(filter(None, parts)), reads
        )
        if turn.text:
            return turn.text, turn.outcome
        # The result itself, delivered; plus what the user has to fix, if
        # that is why it arrives unworded.
        if turn.category:
            logger.warning('chat report wording failed (%s)', turn.category)
        parts = [
            plain_result(found.subject, reads),
            errors.account_problem(turn.category, reads),
        ]
        return '\n\n'.join(filter(None, parts)), turn.outcome
