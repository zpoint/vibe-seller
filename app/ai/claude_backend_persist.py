"""Result persistence for AgentSession.

Mixed into AgentSession via multiple inheritance (sibling of
``_StreamMixin`` / ``_HookMixin`` / ...). Extracted from
``claude_backend_stream`` to keep that module under the per-file line
limit; methods here reference attributes initialised by
``AgentSession.__init__``.
"""

import asyncio
from datetime import UTC, datetime
import json
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.ai.question_policy import agent_wait_condition
from app.ai.unseen_images import NOTICE_ROLE, images_notice
from app.attachment_markdown import opening_attachments, with_attachments
from app.database import async_session
from app.models.task import Task
from app.task_outcome import apply_outcome, resolve_outcome

logger = logging.getLogger(__name__)


class _PersistMixin:
    """Opening-prompt, session-id and deliverable persistence."""

    #: The session already noted as carrying a picture.
    _image_session_id: str | None = None

    def _owns_run(self, task) -> bool:
        """Whether this session still owns *task*'s current run.

        The backend binds a ``persist_guard`` at launch; a direct
        session (unit tests) has none and owns its task. A superseded
        run — retried, or replaced by a newer session — must never
        write session_id / result over the fresh run's state.
        """
        guard = getattr(self, 'persist_guard', None)
        return guard is None or bool(guard(task))

    async def _persist_opening_prompt(self):
        """Save the opening prompt as the task's first user message.

        The transcript form carries the task's create-time attachments as
        ``![name](url)`` thumbnails (``app/attachment_markdown.py``) —
        the same encoding a chat message uses; the agent gets their paths
        in system_extra instead. Persisting the bare prompt left a pasted
        image out of the opening bubble entirely.

        Best-effort like ``_emit_message`` itself: a DB error looking the
        attachments up costs the thumbnails, never the launch.

        When the run's model cannot see the attached images, a ``notice``
        follows the message at once — before the model is called
        (``app/ai/unseen_images.py``).
        """
        try:
            files = await opening_attachments(self.task_id)
        except SQLAlchemyError:
            logger.warning(
                'Task %s: attachment lookup for the opening message failed',
                self.task_id[:8],
                exc_info=True,
            )
            files = []
        await self._emit_message('user', with_attachments(self.prompt, files))
        if files:
            model, _ = await asyncio.to_thread(self._model_capabilities)
            notice = images_notice(model, [name for name, _ in files])
            if notice:
                await self._emit_message(NOTICE_ROLE, notice)

    async def _persist_session_id(self, session_id: str):
        """Write task.session_id from the init event.

        Called only for fresh runs (no --resume): writes the brand-
        new id Claude Code just minted. The alternative is waiting
        for `_save_result` at end-of-stream, which doesn't run if
        Claude Code stalls after emitting its final result event.
        """
        try:
            async with async_session() as db:
                task = await db.get(Task, self.task_id)
                if task is None:
                    # The task was deleted as this agent started (the
                    # launcher's check and the spawn are not atomic). No
                    # row means nothing can report or stop it: stop now.
                    logger.warning(
                        'Task %s not found at agent start; stopping it',
                        self.task_id[:8],
                    )
                    asyncio.create_task(self.stop())
                elif not self._owns_run(task):
                    logger.info(
                        'Dropping stale session_id for task %s (run '
                        'superseded)',
                        self.task_id[:8],
                    )
                else:
                    task.session_id = session_id
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
                    logger.info(
                        'Persisted session_id=%s for task %s (early, on init)',
                        session_id,
                        self.task_id[:8],
                    )
        except Exception:
            logger.warning(
                'Failed to persist session_id early for %s',
                self.task_id[:8],
                exc_info=True,
            )

    async def _persist_image_session(self):
        """Note that this session's transcript carries a picture now."""
        session_id = self.resume_session_id or self.session_id
        if not session_id or session_id == self._image_session_id:
            return
        async with async_session() as db:
            task = await db.get(Task, self.task_id)
            if task is not None and self._owns_run(task):
                task.image_session_id = session_id
                await db.commit()
        self._image_session_id = session_id

    async def _settle_missing_plan(self):
        """Decide what a ``plan_then_execute`` run with no plan produced.

        ``_executing`` is the whole distinction, because two very
        different runs are otherwise identical at that point (both: no
        plan saved, rc 0, some prose):

        * ``_executing=True`` — the documented plan-skip. Never called
          ExitPlanMode but DID go on to do the work (some models just
          execute a simple task directly), so the prose is a genuine
          result. Nothing to do but note it.
        * ``_executing=False`` — neither planned nor executed. The run
          produced a plan DRAFT, not a deliverable: its prose narrates
          what it intended to do. Recorded as an error, below.

        This has to be recorded as an infra error rather than logged.
        The prose reaches ``transcript_tail``, and
        :func:`app.task_outcome.resolve_outcome` promotes prose to
        DELIVERED whenever no error exists — so a run that navigated
        nowhere and extracted nothing completed GREEN with its own
        planning narration as the result. Observed live: an agent wrote
        its plan to Claude Code's native ``~/.claude/plans/<slug>.md``
        and its turn ended one step before the ExitPlanMode call it had
        itself listed as the next step. The task reported success having
        done no work.

        Recording the error is enough to fix the verdict — the infra
        branch of ``resolve_outcome`` outranks prose, so the transcript
        is still kept and shown, it just stops counting as the answer.
        The category is deliberately NOT ``AGENT_REPORTED``: this is the
        platform detecting a broken run, not the agent describing one.
        """
        if self._executing:
            logger.warning(
                f'plan_then_execute skipped ExitPlanMode for task '
                f'{self.task_id} but executed — keeping its output'
            )
            return

        logger.error(
            f'plan_then_execute for task {self.task_id} neither planned '
            f'nor executed — failing it; its output is a plan draft'
        )
        try:
            async with async_session() as db:
                task = await db.get(Task, self.task_id)
                if not task or not self._owns_run(task):
                    return
                task.error = (
                    'Agent ended plan mode without delivering a plan: it '
                    'never submitted a plan through ExitPlanMode and never '
                    'entered execution, so nothing was carried out. Any '
                    'text it produced is a plan draft, not a result. '
                    'Retry the task.'
                )
                task.error_category = 'plan_not_delivered'
                apply_outcome(task, resolve_outcome(task))
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
        except Exception as e:
            logger.error(f'Failed to record plan_not_delivered: {e}')

    async def _save_result(self, result_text: str):
        """Save the streamed prose tail and parse wait-condition.

        This writes ``transcript_tail``, never ``task.result``. The
        prose is a *fallback* deliverable — legitimate when the chat
        output IS the answer (a lookup, an answered question), which is
        why it is kept at all rather than dropped. It must not be able
        to become the deliverable on its own: it used to share the
        ``result`` column, so a run whose real submissions were all
        refused ended up filing its own narration as the deliverable
        and shipping FAILED over a chat transcript.

        Which of prose / retained submission / accepted result actually
        becomes ``task.result`` is decided in one place at finalize —
        see :mod:`app.task_outcome`. Wait-condition parsing still runs
        here so end-of-stream ``wait-condition`` blocks aren't lost.
        """
        try:
            async with async_session() as db:
                task = await db.get(Task, self.task_id)
                if task and not self._owns_run(task):
                    logger.info(
                        'Dropping stale result for task %s (run superseded)',
                        self.task_id[:8],
                    )
                    return
                if task:
                    task.transcript_tail = result_text
                    # Re-resolve now that the prose has landed, so the
                    # result card appears as soon as the turn ends
                    # rather than at some later step. Same single rule the
                    # finalizer applies, and idempotent — prose only
                    # becomes the deliverable when nothing better
                    # exists, so an accepted result or a retained
                    # submission still outranks it.
                    apply_outcome(task, resolve_outcome(task))
                    wait_cond = agent_wait_condition(task, result_text)
                    if wait_cond:
                        task.wait_condition = json.dumps(wait_cond)
                    # Authoritative end-of-stream checkpoint. For
                    # --resume runs this is a no-op; for fresh runs
                    # it's a belt-and-suspenders write alongside
                    # `_persist_session_id` on init.
                    if self.session_id:
                        task.session_id = self.session_id
                    task.updated_at = datetime.now(UTC).isoformat()
                    await db.commit()
        except Exception as e:
            logger.error(
                'Failed to save result for task %s: %s',
                self.task_id,
                e,
            )
