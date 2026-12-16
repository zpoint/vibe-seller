"""ClaudeCodeBackend — AgentSession orchestrator / singleton."""

import asyncio
import contextlib
from datetime import UTC, datetime
import json
import logging
import shutil
import time

from app import ads_routing, task_owners
from app.ai.base import AIAgentBackend
from app.ai.claude_backend import AgentSession
from app.ai.claude_backend_utils import get_next_seq
from app.ai.concurrency import ResizableLimiter
from app.ai.plan_park import wait_out_plan_park
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.ai.stop_gates import ad_scope, recorded_skills
from app.ai.unseen_images import NOTICE_ROLE
from app.database import async_session
from app.env_options import Options
from app.events.bus import event_bus
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.workspace import proc_guard
from app.workspace.manager import workspace_manager

logger = logging.getLogger(__name__)


class _LaunchAborted(Exception):
    """A stop() won the race against a launch parked pre-spawn."""


async def _bump_updated_at(task_id: str) -> None:
    """Refresh the task's staleness clock (the reaper's signal)."""
    try:
        async with async_session() as db:
            task = await db.get(Task, task_id)
            if task is not None:
                task.updated_at = datetime.now(UTC).isoformat()
                await db.commit()
    except Exception:
        logger.debug('Failed to bump updated_at for %s', task_id, exc_info=True)


async def _post_task_notice(task_id: str, kind: str) -> None:
    """Persist + broadcast a launch-phase notice (role ``notice``).

    Same carrier and shape as the backend-authored transcript notices
    (``app.ai.unseen_images`` — JSON ``{kind}`` content the frontend
    localizes via ``NoticeBanner``), posted from the LAUNCH: the waits
    it explains happen before any session exists. Also bumps
    ``updated_at`` so the stall reaper's clock stays honest while the
    launch parks.
    """
    notice = json.dumps({'kind': kind})
    try:
        async with async_session() as db:
            seq = await get_next_seq(db, task_id)
            db.add(
                TaskMessage(
                    task_id=task_id,
                    role=NOTICE_ROLE,
                    content=notice,
                    seq=seq,
                )
            )
            task = await db.get(Task, task_id)
            if task is not None:
                task.updated_at = datetime.now(UTC).isoformat()
            await db.commit()
        await event_bus.emit(
            'task_message',
            {
                'task_id': task_id,
                'role': NOTICE_ROLE,
                'content': notice,
            },
        )
    except Exception:
        logger.warning(
            'Failed to post launch notice for %s', task_id, exc_info=True
        )


class ClaudeCodeBackend(AIAgentBackend):
    """AI agent backend that wraps the Claude Code CLI."""

    MAX_CONCURRENT = Options.MAX_AGENT_CONCURRENCY.get_int()

    def __init__(self):
        self._sessions: dict[str, AgentSession] = {}
        # The one agent-slot limiter for the process. Resized in place
        # (``set_max_concurrent``), never replaced: a replacement would
        # strand every run already waiting on the old object.
        self._slots = ResizableLimiter(self.MAX_CONCURRENT)
        # Launches past the semaphore that have not spawned yet, and the
        # ones a stop asked to drop (``run`` checks before spawning).
        self._launching: set[str] = set()
        self._cancelled: set[str] = set()
        # Per-task stop signal for a launch parked in a pre-spawn wait
        # (dependency-install join, shared-venv build). stop() sets it
        # so the parked run() unwinds NOW — releasing its agent slot —
        # instead of whenever the wait returns (observed: never, on a
        # machine whose package index hangs; each stopped attempt
        # leaked one of the two default slots until a restart).
        self._launch_aborts: dict[str, asyncio.Event] = {}
        # One launch per task at a time (a stopped launch still unwinding
        # crashed the next message's launch in the same workspace).
        self._launch_locks: dict[str, asyncio.Lock] = {}
        # The run's post-spawn bookkeeping (slot release, the final
        # session_id persist) as a task per task, so a caller replacing
        # the run's on-disk state can wait for it: a persist landing
        # after the replacement undoes its cleanup (observed: a retry
        # cleared session_id, the dying run's persist re-wrote it).
        self._settling: dict[str, asyncio.Task] = {}

    @property
    def _in_flight(self) -> int:
        """Agents holding a slot — read from the limiter, never kept
        as a second counter."""
        return self._slots.in_flight

    def set_max_concurrent(self, n: int) -> None:
        """Update the concurrency limit at runtime.

        Resizes the one limiter in place. Raising the limit admits
        runs already queued for a slot; lowering it stops nothing that
        runs and admits no new run until in-flight drops below it.
        """
        old = self.MAX_CONCURRENT
        n = max(1, n)
        self.MAX_CONCURRENT = n
        waiting = self._slots.waiting
        self._slots.resize(n)
        logger.info(
            'Agent concurrency changed: %d -> %d '
            '(in-flight=%d, admitted from queue=%d, still queued=%d)',
            old,
            n,
            self._slots.in_flight,
            waiting - self._slots.waiting,
            self._slots.waiting,
        )

    async def run(self, task_id: str, *args, **kwargs) -> bool:
        """``_launch``, one at a time per task (until spawned or given up).

        A stop marker older than this launch can only refer to a run
        that is over (the per-task lock serialises launches): the
        previous launch's post-spawn check may have passed before the
        stop landed, leaving the marker behind, and an immediate retry
        would then be aborted — and its freshly prepared workspace
        rmtree'd — for a stop aimed at a dead run (observed:
        stop_retry e2e, 49662451268 attempt 2)."""
        self._cancelled.discard(task_id)
        lock = self._launch_locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            return await self._launch(task_id, *args, **kwargs)

    async def _launch(
        self,
        task_id: str,
        prompt: str,
        system_extra: str = '',
        mode: str = 'execute',
        profile_id: str = DEFAULT_PROFILE_ID,
        message_history: list[dict] | None = None,
        no_store: bool = False,
        resume: bool = False,
        auto_approve_plan: bool = False,
        store_slug: str | None = None,
        on_start=None,
        persist_prompt: bool = True,
    ) -> bool:
        # A session stopping to park its plan: resume after it exits.
        await wait_out_plan_park(self._sessions.get(task_id))
        if task_id in self._sessions and self._sessions[task_id].running:
            return False
        # The launch is abortable from the SLOT WAIT on: a stop that
        # arrives while this run is queued for an agent slot must
        # unwind it (observed live: stopped slot-waiting tasks stayed
        # PENDING and sprang to life minutes later when a slot freed —
        # a stopped task coming back is worse than the leak). The
        # acquire is abandoned without a release (none was taken).
        self._launching.add(task_id)
        abort = asyncio.Event()
        self._launch_aborts[task_id] = abort
        try:
            # A run waiting for a slot holds its task: the orphan
            # reconciler must not launch it a second time.
            with task_owners.holding(task_id):
                try:
                    await self._await_abortable(self._slots.acquire(), abort)
                except _LaunchAborted:
                    logger.info(
                        'Task %s was stopped while waiting for an agent slot',
                        task_id[:8],
                    )
                    self._launching.discard(task_id)
                    self._cancelled.discard(task_id)
                    return False
            # Notify caller that semaphore was acquired (e.g. to
            # transition task status).  Return False to abort.
            if on_start is not None:
                if not await on_start():
                    self._launching.discard(task_id)
                    self._cancelled.discard(task_id)
                    self._slots.release()
                    return False

            # Pre-spawn waits are ABORTABLE by a stop: the launch's
            # one environment wait (the shared venv DIRECTORY — B';
            # the pip/uv bootstrap and skill deps are EnvPrepare's
            # background work and are deliberately NOT waited for
            # here) races stop()'s abort event, so a parked launch
            # unwinds and releases its slot instead of leaking it.
            # Everything else between here and the spawn stays a
            # plain await — see _await_abortable for why the spawn
            # itself must never be inside an abortable step.
            env_wait = not workspace_manager.venv_dir.exists()
            if env_wait:
                # Cold install: uv venv may need to fetch a Python.
                # Tell the user WHY nothing seems to happen — a
                # "running" task with zero output for minutes is what
                # made users press Stop on perfectly healthy installs.
                await _post_task_notice(task_id, 'env_downloading')
            aborted = False

            # Which ads skill this task gets is decided from the store's
            # binding, not left to the agent: a store bound to an ads
            # service works over an API and an unbound one drives the
            # console in a browser, and the two need different
            # instructions. See app/ads_routing.py.
            ads_exclusions = await ads_routing.task_exclusions(
                task_id, no_store
            )
            ads_routing.remember(
                task_id, ads_exclusions, has_store=not no_store
            )

            # Prepare isolated per-task workspace. All other skills
            # (including browser-use) are copied regardless of store —
            # no-store tasks now have the store-less web browser.
            # A follow-up's workspace holds the earlier turns' files; only
            # a workspace this launch created is removed if it is stopped.
            created = not (workspace_manager.root / 'tasks' / task_id).exists()
            task_dir = await workspace_manager.prepare_task_workspace(
                task_id,
                exclude_skills=ads_exclusions,
            )

            # Declare the store's marketplaces into the workspace before
            # the agent starts, so an audit's combo obligation is the
            # server's fact rather than the agent's choice (see
            # ``ad_scope.write_declared_targets``).
            if not no_store:
                async with async_session() as db:
                    task = await db.get(Task, task_id)
                    store = (
                        await db.get(Store, task.store_id)
                        if task and task.store_id
                        else None
                    )
                if store is not None and store.platform_countries:
                    try:
                        ad_scope.write_declared_targets(
                            task_dir,
                            json.loads(store.platform_countries),
                            slug=store_slug,
                        )
                    except (ValueError, TypeError):
                        logger.warning(
                            'Store %s has unparseable platform_countries; '
                            'task %s gets no declared audit targets',
                            store.id,
                            task_id,
                        )

            # The venv DIRECTORY (local, fast; guarded + typed when
            # uv must download a managed Python). Wait for it HERE,
            # where a stop can abort the wait; progress made by the
            # download bumps the task's liveness (the reaper's launch
            # backstop then fires only on true no-progress), and
            # ``AgentSession.start()`` calls ``ensure_init()`` again —
            # idempotent — so ``retry_without_resume`` and every other
            # ``start()`` caller keep today's path.
            if not aborted and env_wait:
                try:
                    await self._await_abortable(
                        self._ensure_venv_with_liveness(task_id), abort
                    )
                except _LaunchAborted:
                    aborted = True

            # A stop that arrived while this launch was still preparing
            # (skill deps, workspace copy, venv) found no session to
            # stop, so it left this note (and set the abort event);
            # honour it instead of spawning (observed: a task stopped
            # and deleted mid-launch got an agent that ran on for
            # minutes with no row, which nothing could stop).
            if aborted or task_id in self._cancelled:
                self._cancelled.discard(task_id)
                self._launching.discard(task_id)
                logger.info(
                    'Task %s was stopped before its agent started',
                    task_id[:8],
                )
                if task_dir is not None and created:
                    await asyncio.to_thread(
                        shutil.rmtree, task_dir, ignore_errors=True
                    )
                self._slots.release()
                return False

            session = AgentSession(
                task_id,
                prompt,
                store_slug=store_slug,
                system_prompt_extra=system_extra,
                mode=mode,
                profile_id=profile_id,
                message_history=message_history or [],
                no_store=no_store,
                auto_approve_plan=auto_approve_plan,
                task_dir=task_dir,
                persist_prompt=persist_prompt,
            )
            # Carry per-TASK hook state from the previous turn. A
            # follow-up comes through HERE, not through
            # ``retry_without_resume`` — patching only that path left the
            # common case broken. Observed live: a two-turn ad task read
            # its store catalog in turn 1 and was denied three times in
            # turn 2 for searching `stores/`, told to read the catalog it
            # had already read.
            prior_session = self._sessions.get(task_id)
            if prior_session is not None:
                session._catalog_read = prior_session._catalog_read
                session._loaded_skills = set(prior_session._loaded_skills)
            if resume:
                async with async_session() as db:
                    task = await db.get(Task, task_id)
                    if task and task.session_id:
                        session.resume_session_id = task.session_id
            self._sessions[task_id] = session
            await session.start()
            self._launching.discard(task_id)
            if task_id in self._cancelled:
                # Stopped between the check above and the spawn.
                self._cancelled.discard(task_id)
                await session.stop()
        except Exception:
            self._launching.discard(task_id)
            self._cancelled.discard(task_id)
            self._slots.release()
            raise
        finally:
            # The abort event's job ends with the try: past this point
            # either the session exists (stop() takes the session path)
            # or run() has returned.
            self._launch_aborts.pop(task_id, None)

        async def _release_on_done():
            """Wait for the session to finish, persist session_id,
            release the semaphore. Lifecycle decisions (finalize,
            retry-without-resume) are owned by the orchestrator
            (``task_runner_auto.auto_run_task`` /
            ``finalize_followup_session``) — this coroutine is
            session-bookkeeping only.
            """
            cur_session = session
            if cur_session._task:
                try:
                    await cur_session._task
                except (asyncio.CancelledError, Exception):
                    pass

            # Persist session_id. For --resume runs this is a no-op
            # (Claude Code keeps session_id = resume_session_id,
            # which is already the DB value); for fresh runs it's
            # the final checkpoint alongside the init-event early-
            # persist.
            if cur_session.session_id:
                try:
                    async with async_session() as db:
                        task = await db.get(Task, task_id)
                        if task:
                            task.session_id = cur_session.session_id
                            await db.commit()
                except Exception:
                    logger.debug(
                        'Failed to persist session_id for %s',
                        task_id,
                        exc_info=True,
                    )
            self._slots.release()

        self._settling[task_id] = asyncio.create_task(_release_on_done())
        return True

    async def _ensure_venv_with_liveness(self, task_id: str):
        """``ensure_init()`` with the launch's liveness tied to the
        environment download's progress: while the venv build moves
        (proc_guard's progress timestamp advances), the task's
        ``updated_at`` is bumped — so a slow-but-working download is
        never reaped, and the 20-min launch backstop fires only on a
        true no-progress wedge."""

        async def _watch():
            seen = proc_guard.last_progress_at
            while True:
                await asyncio.sleep(30)
                if proc_guard.last_progress_at != seen:
                    seen = proc_guard.last_progress_at
                    await _bump_updated_at(task_id)

        watcher = asyncio.create_task(_watch())
        try:
            await workspace_manager.ensure_init()
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher

    async def _await_abortable(self, step, abort: asyncio.Event):
        """Await a pre-spawn launch step; raise ``_LaunchAborted`` if
        stop() wins the race.

        Only WAITS belong here — a dependency-install join, the venv
        lock — never the CLI spawn itself. Cancelling the step is safe
        for exactly that reason: the boot-time install runs under
        ``asyncio.shield`` (a cancelled join leaves it running for the
        next task), and a cancelled venv wait just stops waiting (the
        lock releases; any ``uv venv`` child it was watching is left
        to finish or be bounded by the launch-phase hang guard). The
        subprocess spawn MUST NOT be abortable: on Windows the CLI
        child is born ``CREATE_SUSPENDED`` and only resumes after job
        assignment — a cancellation landing between spawn and
        assignment would freeze-orphan the child.
        """
        work = asyncio.ensure_future(step)
        stopper = asyncio.ensure_future(abort.wait())
        try:
            done, _pending = await asyncio.wait(
                {work, stopper}, return_when=asyncio.FIRST_COMPLETED
            )
            if work in done:
                return work.result()
            work.cancel()
            try:
                await work
            except (asyncio.CancelledError, Exception):
                pass
            raise _LaunchAborted()
        finally:
            if not stopper.done():
                stopper.cancel()
                try:
                    await stopper
                except asyncio.CancelledError:
                    pass

    async def retry_without_resume(self, task_id: str) -> bool:
        """Restart a just-finished session fresh, with no
        ``--resume``. Inherits all session args (prompt,
        system_prompt_extra, mode, profile_id, message_history,
        store_slug, etc.) from the prior session so the orchestrator
        doesn't have to re-thread them through.

        Called by ``task_runner_auto`` after detecting a
        resume-failure pattern (rc != 0, no result text, was a
        ``--resume`` attempt). The orchestrator owns the lifecycle:
        it clears stale ``task.result`` / ``task.error`` /
        ``task.session_id`` BEFORE calling this so the next
        finalizer sees only this attempt's outcome.

        Returns True if a fresh session was started successfully,
        False if there's nothing to retry (no prior session) or
        startup failed.
        """
        prior = self._sessions.get(task_id)
        if prior is None:
            return False

        await self._slots.acquire()
        try:
            new_session = AgentSession(
                task_id,
                prior.prompt,
                store_slug=prior.store_slug,
                system_prompt_extra=prior.system_prompt_extra,
                mode=prior.mode,
                profile_id=prior.profile_id,
                message_history=list(prior.message_history or []),
                no_store=prior.no_store,
                auto_approve_plan=prior.auto_approve_plan,
                task_dir=prior.task_dir,
                # The first attempt already persisted the prompt (or
                # the router did, for follow-ups) — a retry must never
                # write the same user message a second time.
                persist_prompt=False,
            )
            # Per-TASK hook state must survive the session boundary.
            # Both of these describe a fact about the TASK — "the agent
            # has seen the store manifest", "amazon-shared is loaded" —
            # not about a process. Rebuilding the session on a follow-up
            # or a hold redrive re-armed them, and the agent had no way
            # to know what turn 1 had already established: it read the
            # catalog and loaded its skills exactly as instructed, then
            # found them unset again mid-task.
            #
            # Observed live: an agent re-deriving what it had already
            # established in turn 1 — re-reading the ad-change TSVs it
            # needed for a cooldown gate, plus re-loading a skill it had
            # loaded earlier in the same task.
            new_session._catalog_read = prior._catalog_read
            new_session._loaded_skills = set(prior._loaded_skills)
            self._sessions[task_id] = new_session
            try:
                await new_session.start()
            except Exception:
                logger.exception(
                    'Failed to start retry session for %s',
                    task_id,
                )
                self._slots.release()
                return False
        except Exception:
            self._slots.release()
            raise

        async def _release_retry_on_done():
            cur = new_session
            if cur._task:
                try:
                    await cur._task
                except (asyncio.CancelledError, Exception):
                    pass
            if cur.session_id:
                try:
                    async with async_session() as db:
                        task_obj = await db.get(Task, task_id)
                        if task_obj:
                            task_obj.session_id = cur.session_id
                            await db.commit()
                except Exception:
                    logger.debug(
                        'Failed to persist retry session_id for %s',
                        task_id,
                        exc_info=True,
                    )
            self._slots.release()

        asyncio.create_task(_release_retry_on_done())
        return True

    def get_session(self, task_id: str) -> AgentSession | None:
        """Return the active session for a task, if any."""
        return self._sessions.get(task_id)

    def get_pending_questions(self, task_id: str) -> dict | None:
        """The question this task's session waits on, if any.

        Live in the hook, or timed out and still being parked — that
        one is still answerable (the answer waits for the park, then
        resumes the task), and the stall reaper must not reap the few
        seconds the agent takes to stop.
        """
        session = self._sessions.get(task_id)
        if not session:
            return None
        # Return the first (and typically only) pending question
        for data in session._pending_questions.values():
            return data
        park = getattr(session, '_question_park', None)
        if park is not None and not park.settled.is_set():
            return {'request_id': park.request_id, 'questions': park.questions}
        return None

    async def interrupt_pending_question(self, task_id: str) -> str | None:
        """Interrupt a pending AskUserQuestion when the user sends a chat
        follow-up instead of answering the card. Unblocks the parked hook
        with a note (NOT the user's message, and NOT recorded as the
        answers) so the tool returns and the agent then reads the user's
        message — delivered separately as its own turn. Emits
        ``task_question_interrupted`` so the UI retires the card as "you
        replied instead", not "answered". Returns the request_id or None.

        This mirrors the image confirm-gate interrupt: a gate that is
        merely waiting on the user must yield to a follow-up, never
        swallow it as a formal answer."""
        pending = self.get_pending_questions(task_id)
        if not pending:
            return None
        request_id = pending.get('request_id')
        note = (
            '[用户没有直接回答上面的问题，而是发送了一条新消息。请阅读用户接下来'
            '的消息并据此继续，不要把这段当作对上面问题的正式回答。]'
        )
        await self.submit_answer(task_id, request_id, {'_free_text': note})
        await event_bus.emit(
            'task_question_interrupted',
            {'task_id': task_id, 'request_id': request_id},
        )
        return request_id

    async def stop(self, task_id: str) -> bool:
        session = self._sessions.get(task_id)
        if not session or not session.running:
            if task_id in self._launching:
                self._cancelled.add(task_id)
                # Wake a launch parked in a pre-spawn wait (deps
                # install / venv build) so it unwinds and releases its
                # agent slot NOW. Without this the parked run() only
                # noticed the cancellation after the wait returned —
                # observed never, on a machine whose package index
                # hangs — and every stopped attempt leaked one of the
                # two default slots until a server restart.
                abort = self._launch_aborts.get(task_id)
                if abort is not None:
                    abort.set()
                return True
            return False
        await session.stop()
        return True

    def _live_sessions(self) -> list:
        """``(task_id, session)`` for every agent a shutdown would kill.

        Includes sessions whose turn terminator already fired but whose
        PROCESS is still alive (the post-close grace window, or a
        provider stalling between result and exit) — ``running`` means
        "input-capable", not "process alive", and skipping those would
        orphan a live claude subtree across a restart.
        """
        return [
            (tid, s)
            for tid, s in list(self._sessions.items())
            if s
            and (
                s.running
                or (s._proc is not None and s._proc.returncode is None)
            )
        ]

    def live_task_ids(self) -> list[str]:
        return [tid for tid, _s in self._live_sessions()]

    def live_agent_count(self) -> int:
        """How many agents a restart right now would kill.

        The same set ``stop_all`` stops, so "is it safe to restart?" and
        "what does a restart kill?" can never disagree.
        """
        return len(self._live_sessions())

    async def wait_until_gone(
        self, task_id: str, timeout_s: float = 15.0
    ) -> bool:
        """Wait until the previous run is fully over — no launch in
        progress, the process dead AND its bookkeeping (slot release,
        the final session_id persist) finished — the precondition for
        replacing a task's on-disk state.

        A stop marks the task failed the moment it is POSTed, but the
        agent dies asynchronously and its release task persists the
        session_id after that. A retry that wipes or clears in between
        deletes the files the dying CLI is still reading (observed as
        an instant ``Settings file not found`` death) or has its
        cleanup undone by the straggler persist (a cleared session_id
        re-written). Callers that replace a run's state (the retry
        route) await this first; it returns False on timeout (the
        caller proceeds on the old best-effort footing rather than
        refusing a retry of a wedged process).
        """
        deadline = time.monotonic() + timeout_s
        while True:
            settling = self._settling.get(task_id)
            if (
                task_id not in self._launching
                and task_id not in self.live_task_ids()
                and (settling is None or settling.done())
            ):
                if settling is not None and settling.done():
                    del self._settling[task_id]
                return True
            if time.monotonic() >= deadline:
                logger.warning(
                    'Task %s still has a live/launching/settling agent'
                    ' after %.0fs — proceeding',
                    task_id[:8],
                    timeout_s,
                )
                return False
            await asyncio.sleep(0.05)

    async def stop_all(self) -> int:
        """Stop every running task agent (used on server shutdown).

        Admission closes first: a slot these stops free must not start a
        queued run mid-shutdown (it stays queued for boot recovery).
        Each session's ``stop()`` killpg's the whole subtree (MCP server,
        skill_cli.daemon, browser-use), so no agent is orphaned across a
        restart to thrash the shared Ziniao client. A failure on one
        session never blocks the others or shutdown.
        """
        self._slots.close()
        running = self._live_sessions()
        if not running:
            return 0
        logger.info(
            'Stopping %d running task agent(s) on shutdown', len(running)
        )
        results = await asyncio.gather(
            *(s.stop() for _tid, s in running),
            return_exceptions=True,
        )
        for (tid, _s), res in zip(running, results, strict=True):
            if isinstance(res, Exception):
                logger.warning('stop_all: session %s stop failed: %s', tid, res)
        return len(running)

    async def submit_answer(
        self, task_id: str, request_id: str, answers: dict
    ) -> bool:
        session = self._sessions.get(task_id)
        if not session or not session.running:
            return False
        return await session.submit_answer(request_id, answers)

    async def wait_question_park_settled(
        self, task_id: str, request_id: str, timeout_s: float = 60
    ) -> bool:
        """Wait until a timed-out question's park is written.

        An answer that arrives after the wait gave up but before the
        orchestrator committed WAITING waits here, then takes the
        ordinary parked-answer path. False = nothing to wait for (no
        such park) or the bound passed.
        """
        session = self._sessions.get(task_id)
        park = getattr(session, '_question_park', None) if session else None
        if park is None or park.request_id != request_id:
            return False
        try:
            await asyncio.wait_for(park.settled.wait(), timeout_s)
        except TimeoutError:
            return False
        return True

    async def send_message(self, task_id: str, message: str) -> bool:
        """True only when the message reached the live session's stdin.

        The router falls back to a fresh ``--resume`` spawn on False —
        a follow-up racing the turn terminator must be re-routed, not
        silently dropped into a dying pipe.
        """
        session = self._sessions.get(task_id)
        if not session or not session.running:
            return False
        return await session.send_user_message(message)

    async def approve_plan(self, task_id: str) -> bool:
        """Approve the pending plan in a running session.

        False for a session parking its plan (it is stopping): the
        caller starts a new session once it has ended.
        """
        session = self._sessions.get(task_id)
        if not session or not session.running or session._plan_park:
            return False
        await session.approve_plan()
        return True

    async def reject_plan(self, task_id: str, feedback: str = '') -> bool:
        """Reject the pending plan in a running session."""
        session = self._sessions.get(task_id)
        if not session or not session.running or session._plan_park:
            return False
        await session.reject_plan(feedback)
        return True

    def loaded_skills_and_workspace(self, task_id: str):
        """Return (loaded_skills, task_dir) for a task.

        Used by ``set_task_result`` to resolve skill-declared exit
        gates. Skills are the union of the live session's loads and
        the task's durable bindings (``stop_gates.recorded_skills``):
        a retry-resume session that edits the report without
        re-loading the skill still faces the gates the original
        session bound, across server restarts.
        """
        durable = recorded_skills(task_id)
        session = self.get_session(task_id)
        if session is None:
            return durable, None
        return (
            durable | frozenset(getattr(session, '_loaded_skills', ()) or ()),
            getattr(session, 'task_dir', None),
        )

    def is_running(self, task_id: str) -> bool:
        session = self._sessions.get(task_id)
        return session.running if session else False

    def is_launching(self, task_id: str) -> bool:
        """True between ``run()`` accepting the task and its process spawn.

        That window includes the agent-slot wait and the skills
        dependency wait, which can take minutes on a first boot — a
        planner in it is alive even though no process exists yet.
        """
        return task_id in self._launching

    def is_process_alive(self, task_id: str) -> bool:
        """True while the task's agent subprocess has not exited.

        The stall reaper's authority question — "can anything still
        progress?" — is answered by the process table, not by a DB
        timestamp: a live process may legitimately be silent for
        minutes while a slow model composes (see
        ``app/scheduler/stall_reaper.py``).
        """
        session = self._sessions.get(task_id)
        proc = getattr(session, '_proc', None) if session else None
        return proc is not None and proc.returncode is None


# Singleton
agent_backend = ClaudeCodeBackend()

# Backward-compatible alias
agent_manager = agent_backend
