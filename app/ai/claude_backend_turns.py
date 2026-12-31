"""Turn lifecycle for AgentSession — the quiescence watchdog.

Mixed into AgentSession via multiple inheritance (sibling of
``_HookMixin`` / ``_StreamMixin`` / ``_SubagentMixin``).

The model (vibe-kanban style): **a turn is one CLI process, and the
turn ends when the process exits** — the CLI is the only component
that knows when its subagents and its task-notification loop are
finished. Empirically (spike vs claude 2.1.215, stream-json in/out,
stdin held open) the CLI never exits on its own while stdin is open:
after the final result it simply waits for the next user message. So
an explicit stdin close is ALWAYS the turn terminator; the design
question is only *when*. Closing at the first result event (the old
design) killed the approval channel under still-running async
subagents and amputated the notification loop. This module closes
stdin only when the turn is provably quiescent:

- an accepted result exists for the current turn (the review/exec
  gates have passed), AND
- no tracked async work (subagents OR background shell commands) is
  pending — the hold waits for this and nothing else — AND
- no stream/stdin activity for the linger window (tiered: longer when
  async subagents were launched this process — late notifications and
  NESTED subagent spawns are invisible to tracking and need the
  grace), AND
- never while an AskUserQuestion is pending (that wait has its own
  bound, ``VIBE_QUESTION_ANSWER_TIMEOUT_S``)
  or a plan approval is parked (planning phase).

Backstops, both strictly safer than the old design:

- HARD idle: no stream event at all for ``VIBE_TURN_HARD_IDLE_S`` →
  close regardless of hold/async state (true silence that long means
  the work is dead, not slow — a live subagent streams events through
  the parent).
- Post-close kill escalation: some providers (GLM-4.7, documented in
  ``_persist_session_id``) stall between their final result and
  process exit even after stdin closes. The old design left that
  wedge unbounded (the readline heartbeat keeps ``Task.updated_at``
  fresh, defeating the stall reaper, and ``_wait_for_session_end``
  has no time backstop). Now: once stdin is closed, if the process is
  still alive after a grace period, ``_force_kill()`` escalates and
  the heartbeat stops.

All windows come from env options (``VIBE_TURN_LINGER_S`` /
``VIBE_TURN_LINGER_QUIET_S`` / ``VIBE_TURN_HARD_IDLE_S``); ``0``
means "close at the result event" (exact legacy behavior) and is the
rollout default until the flip PR.
"""

import asyncio
import json
import logging
import time

from app.ai.background_wait import heartbeat_ms
from app.ai.claude_backend_turn_hold import _TurnHoldMixin, open_work_banner
from app.ai.model_switch import event_text, first_request_failed
from app.env_options import Options
from app.errors import is_credential_error_result
from app.telemetry_tasks import accumulate_run_usage
from app.turn_files import FILES_ROLE

logger = logging.getLogger(__name__)

# The injected continue-prompt for a turn whose model response stopped
# with no stop reason, no text and no action (moved here with
# ``_handle_result_event``).
EMPTY_TURN_CONTINUE = (
    'Your last response ended before you answered or acted — the model '
    "stream stopped early. Continue with the user's last request."
)

# The note a turn the loop breaker ended gets when its background
# work finished before the turn closed: nothing is left to wake it.
LOOP_PARK_WORK_DONE = (
    'The system ended your last turn because it kept repeating the same '
    'check. Your background work has finished since — continue the task.'
)

# The one nudge a planning turn gets when it ends without a plan; a
# second such turn fails the run as a plan draft (_settle_missing_plan).
PLAN_NUDGE = (
    'Your turn ended without submitting a plan, so nothing can be '
    'reviewed or carried out. Submit your plan now by calling '
    'ExitPlanMode with the full plan.'
)

# After a linger/hard close, how long the process may take to exit
# before the signal escalation fires (seconds). Two heartbeat ticks.
_POST_CLOSE_KILL_GRACE_S = 120.0


def _parked_work_max_s() -> float:
    """Ceiling on one parked-wait episode (seconds; 0 = no ceiling)."""
    return Options.PARKED_WORK_MAX_S.get_float()


class _TurnLifecycleMixin(_TurnHoldMixin):
    """Quiescence watchdog: when to end the CLI process."""

    def _init_turn_state(self):
        """Per-session turn-lifecycle state.

        ``_turn_result_seen`` — an accepted execute-phase result exists
        for the CURRENT turn; reset by every user-message injection
        (follow-up or hold redrive) so each injected turn earns its own
        result. ``_last_result_is_error`` — the LAST accepted result's
        is_error (assigned, never sticky; folded into
        ``_is_error_result`` at process exit so a recovered turn ends
        COMPLETED while forced errors — circuit breaker, rc!=0 — stay
        FAILED). ``_had_async_spawns`` — an async subagent launch ack
        was seen this process (selects the linger tier).
        ``_last_activity_at`` — monotonic time of the last stream event
        or stdin write. ``_stdin_closed_at`` — when the watchdog closed
        stdin (arms the post-close kill escalation).
        ``_plan_nudged`` — the planning phase already got its one nudge
        to submit a plan (:meth:`_nudge_for_plan`).
        """
        self._init_turn_hold_state()
        self._turn_result_seen: bool = False
        self._recorded_result: str | None = None
        self._recorded_files: list[dict] = []
        self._last_result_is_error: bool = False
        self._escalation_reaped: bool = False
        self._had_async_spawns: bool = False
        self._last_activity_at: float = time.monotonic()
        self._stdin_closed_at: float | None = None
        self._plan_nudged: bool = False
        # Parked-wait episode (see _maybe_close_idle_turn / §1.5): the
        # turn's accepted result is held because tracked background work
        # is still pending. ``_parked_since`` is set ONCE per episode and
        # is NOT refreshed by heartbeats — it is the clock the parked
        # bound measures. ``_parked_result`` keeps the last held result
        # so the turn can settle with it when the work is released.
        self._parked_with_open_work: bool = False
        self._parked_since: float | None = None
        self._parked_heartbeats: int = 0
        self._parked_result: dict | None = None
        # When tracked work drained to empty during the park, so a
        # settling window can give a notification-driven continuation
        # turn time to land before the held result is promoted.
        self._work_released_at: float | None = None

    async def _nudge_for_plan(self, is_error: bool) -> bool:
        """Ask once for the plan a planning turn ended without.

        A plan-mode turn that ends with no ExitPlanMode call has produced
        a plan draft, not a plan, and the run is failed for it
        (``_settle_missing_plan``). Like every check, it is refused once
        naming what is unmet: the first time, the agent is told in the
        same session to submit its plan. A second turn without one closes
        as before. An error result is not a missing plan and is never
        nudged. True = the nudge was delivered (the session continues).
        """
        if self._plan_nudged or is_error:
            return False
        self._plan_nudged = True
        delivered = await self.send_user_message(PLAN_NUDGE)
        if delivered:
            logger.warning(
                'Planning turn for %s ended without ExitPlanMode — '
                'nudged once to submit its plan',
                self.task_id[:8],
            )
        return delivered

    def note_recorded_result(
        self, text: str, files: list[dict] | None = None
    ) -> None:
        """The deliverable ``set_task_result`` accepted this turn.

        The turn's ``result`` message carries it instead of the CLI's
        result text, which only repeats the agent's closing words: a
        report recorded from a file (or written in an earlier text
        block) otherwise survived only in ``task.result``, and the next
        turn's result overwrote it there.

        *files* are the turn's attached deliverables (already copied,
        ``app/turn_files.py``); they follow the result as one ``files``
        row. The last accepted call of a turn wins, as for the text.
        """
        self._recorded_result = text
        self._recorded_files = list(files or [])

    def _turn_linger_seconds(self) -> float:
        """The soft-linger window for this process's current state."""
        if self._had_async_spawns:
            return Options.TURN_LINGER_S.get_float()
        return Options.TURN_LINGER_QUIET_S.get_float()

    def _turn_close_blocked(self) -> str | None:
        """Reason the soft close must NOT happen yet; None = closable.

        Ordered cheapest-first. The hold mirrors the result
        branch exactly — same exhaustion predicate
        (``_hold_exhausted``), and the same standing-down once
        that branch has failed open — so "accepted result" and
        "closable" can never disagree about hold state. They did once,
        and the disagreement cost ten minutes per run.
        """
        if self._pending_questions:
            return 'ask_user_question_pending'
        if self.mode == 'plan_then_execute' and not self._executing:
            return 'planning_phase'
        if not self._turn_result_seen:
            return 'no_accepted_result'
        # The hold has already given up and shipped the banner. What is
        # checked below is exactly what fail-open stopped waiting for —
        # the async subagents — so continuing to block on them keeps a
        # finished, banner-marked deliverable non-terminal until the
        # 600s hard-idle backstop. That gap is what killed a run
        # holding a valid result (see the fail-open branch in
        # claude_backend_stream).
        if self._hold_failed_open:
            return None
        if self._async_agents:
            return 'async_work_running'  # subagents and/or bg shells
        return None

    def _clear_parked_work(self):
        """End the parked-wait episode (work released or result settled)."""
        self._parked_with_open_work = False
        self._parked_since = None
        self._parked_heartbeats = 0
        self._parked_result = None
        self._work_released_at = None

    async def _accept_execute_result(
        self,
        text: str,
        is_error: bool,
        subtype: str | None,
        *,
        parked: dict | None = None,
    ) -> None:
        """Accept an execute-phase result: the turn boundary + card.

        Shared by a live result event and the parked turn's held result
        (``parked``) when its tracked work is released — one acceptance
        path, so the held result settles the task exactly as a normal
        accepted result would (COMPLETED, never FAILED, on success).
        """
        if subtype == 'success' and not is_error:
            self._agent_success = True
        self._last_result_event = text
        self._last_result_is_error = bool(is_error)
        if text:
            self._result_text = text
        self._turn_result_seen = True
        recorded = self._recorded_result
        files = self._recorded_files
        if parked is not None:
            if not recorded:
                recorded = parked.get('recorded')
            if not files:
                files = parked.get('files') or []
        card = recorded or text
        if self._unfinished_note:
            card = open_work_banner(self._unfinished_note) + (card or '')
        self._recorded_result = None
        self._recorded_files = []
        if not (is_error and is_credential_error_result(text)):
            await self._emit_message('result', card)
            if files:
                await self._emit_message(
                    FILES_ROLE, json.dumps(files, ensure_ascii=False)
                )
        self._clear_parked_work()

    async def _promote_parked_result(self, reason: str) -> None:
        """Settle a parked turn with the result it held, as a success."""
        parked = self._parked_result
        if parked is None or self._turn_result_seen:
            self._clear_parked_work()
            return
        logger.warning(
            'Parked work for %s released (%s) — settling the held result',
            self.task_id[:8],
            reason,
        )
        await self._accept_execute_result(
            parked.get('text', ''),
            bool(parked.get('is_error')),
            parked.get('subtype'),
            parked=parked,
        )

    async def _maintain_parked_turn(self, now: float) -> None:
        """Verify liveness and bound a parked-wait episode.

        Runs on every watchdog tick while parked. The heartbeat refresh
        never moves the clock: ``_parked_since`` is set once when the
        result is held. Each tick asks the CLI's own records whether the
        tracked work is still alive (live-task snapshot); when nothing is
        left, a quiet settling window lets a notification-driven
        continuation turn land, then the held result settles the turn.
        Past ``PARKED_WORK_MAX_S`` whatever still cannot be verified is
        released so the park can never stay alive indefinitely.
        """
        released_bound = False
        if self._async_agents:
            inactive = self._release_inactive_async()
            if inactive:
                logger.warning(
                    'Parked %s: releasing background work the CLI no '
                    'longer lists: %s',
                    self.task_id[:8],
                    ', '.join(inactive),
                )
                await self._emit_message(
                    'agent_event',
                    json.dumps({
                        'event': 'open_work_released',
                        'reason': 'not_running',
                        'ids': inactive,
                    }),
                )
        if self._async_agents and self._parked_since is not None:
            max_s = _parked_work_max_s()
            if max_s > 0 and now - self._parked_since >= max_s:
                ids = await self._release_at_park_bound()
                released_bound = True
                logger.warning(
                    'Parked %s: background work still tracked after %.0fs '
                    '— releasing %d task(s): %s',
                    self.task_id[:8],
                    now - self._parked_since,
                    len(ids),
                    ', '.join(ids),
                )
                await self._emit_message(
                    'agent_event',
                    json.dumps({
                        'event': 'open_work_released',
                        'reason': 'park_bound',
                        'ids': ids,
                    }),
                )
        if not self._async_agents:
            if released_bound:
                await self._promote_parked_result('park_bound')
                if self._unfinished_note:
                    # Closing is what stops the work; don't linger while
                    # it goes on waking turns.
                    await self._close_stdin('park_bound')
                return
            settle = max(0.0, heartbeat_ms() / 1000)
            if self._work_released_at is None:
                self._work_released_at = now
            if now - self._work_released_at >= settle:
                await self._promote_parked_result('work_released')

    async def _send_parked_heartbeat(self) -> None:
        """One system heartbeat to a session parked on open work.

        Principle-level, no tool names, no counts — the agent decides
        what "check briefly" means for the work it knows it launched.
        Marked as a system note (the same stdin channel every harness
        message uses) so it never reads as the user typing.

        It names the work it is about and states that no completion
        notice for it has arrived: both are facts this session tracks
        (``_async_agents`` keeps an entry exactly until its completion
        record), and a wake that only says "your work" leaves the
        model to guess which of its watchers woke it. Guessing, an
        agent has read a heartbeat as its job's completion notice,
        found the job's output half-written, declared the job dead and
        relaunched it beside the still-running original.
        """
        self._parked_heartbeats += 1
        logger.info(
            'Parked heartbeat for %s (%d background task(s) pending)',
            self.task_id[:8],
            len(self._async_agents),
        )
        await self._emit_message(
            'agent_event',
            json.dumps({'event': 'parked_heartbeat'}),
        )
        running = ', '.join(v or k for k, v in self._async_agents.items())
        await self.send_user_message(
            f'Your background work is still running ({running}); no '
            'completion notice for it has arrived yet. Check on it '
            'briefly and keep waiting, or step in if it is not moving.'
        )
        # The write itself is stream activity: the timer resets even
        # if the agent's reply takes a moment to start. The park clock
        # (_parked_since) is NOT touched — heartbeats must not extend
        # the bound on how long the session may stay parked.
        self._last_activity_at = time.monotonic()

    async def _maybe_close_idle_turn(self):
        """Watchdog tick — called from the stream readline-timeout branch.

        Evaluates, in order: post-close kill escalation, parked-work
        maintenance, hard idle, soft linger. Quiet no-op while the
        stream is active (the caller only reaches here when readline
        timed out, i.e. the stream has been silent for at least one
        heartbeat interval).
        """
        now = time.monotonic()
        # 1. Post-close escalation: stdin closed but the CLI won't die
        #    (the GLM stall-after-result wedge). Bounded here because
        #    nothing else bounds it — the heartbeat keeps the stall
        #    reaper away and the session waiter has no timeout.
        if self._stdin_closed_at is not None:
            if now - self._stdin_closed_at > _POST_CLOSE_KILL_GRACE_S:
                logger.warning(
                    'Process for %s still alive %.0fs after stdin close '
                    '— escalating signals',
                    self.task_id[:8],
                    now - self._stdin_closed_at,
                )
                self._escalation_reaped = True
                await self._force_kill()
            return
        idle = now - self._last_activity_at
        # 1.4 Parked-work liveness + bound: verify tracked work from the
        #     CLI's own records, release what ended, and settle the held
        #     result once nothing is left. The bound (_parked_since) is
        #     independent of the heartbeat's activity reset.
        if (
            self._parked_with_open_work
            and not self._pending_questions
            and not self._stdin_closed_at
        ):
            await self._maintain_parked_turn(now)
            idle = time.monotonic() - self._last_activity_at
        # 1.5 Parked-work heartbeat: while the session is parked with
        #     tracked background work pending, silence can otherwise
        #     last the work's whole run (a background shell job is
        #     silent; so is a parked CLI), and neither the user nor
        #     the harness can reach the agent. The park owner (this
        #     watchdog) wakes it about every heartbeat with a short
        #     system note — this is what proves liveness and keeps a
        #     user message pick-up to seconds. Any other wake
        #     (completion notice, user message) refreshes
        #     ``_last_activity_at`` and resets the timer; the
        #     heartbeat stops when the work is done.
        if (
            self._parked_with_open_work
            and self._async_agents
            and not self._pending_questions
            and idle >= heartbeat_ms() / 1000
            and not self._stdin_closed_at
        ):
            await self._send_parked_heartbeat()
            return
        # 2. Hard idle: total stream silence overrides the
        #    no-accepted-result hold (this long with nothing at all
        #    means nothing is coming). Pending AskUserQuestion still
        #    blocks — that idle is legitimate. Tracked background
        #    work does NOT: a background shell job is silent for its
        #    whole run (a live subagent streams events through the
        #    parent; a Bash task does not), so closing here would
        #    finalize the task around a live job — the parked session
        #    stays parked, bounded by the work's own timeout, which
        #    stops it and notifies. Detached work the CLI cannot see
        #    is not tracked; for that the agent's own watcher is the
        #    wake, and silence past this bound ends the turn as
        #    before.
        hard = Options.TURN_HARD_IDLE_S.get_float()
        if (
            hard > 0
            and idle >= hard
            and not self._pending_questions
            and not self._async_agents
            and not (self.mode == 'plan_then_execute' and not self._executing)
        ):
            await self._close_stdin(f'hard_idle_{int(idle)}s')
            return
        # 3. Soft linger: the turn is done and the process has been
        #    quiet for the tier window — end it.
        linger = self._turn_linger_seconds()
        if linger <= 0:
            return  # legacy mode closes inline at the result event
        if idle < linger:
            return
        blocked = self._turn_close_blocked()
        if blocked:
            logger.debug(
                'Linger close for %s blocked: %s', self.task_id[:8], blocked
            )
            return
        await self._close_stdin(f'quiescent_{int(idle)}s')

    async def _wait_process_exit_after_close(self) -> int:
        """Wait for the process to exit — BOUNDED by the same contract
        the watchdog enforces: stdin closed + grace elapsed + still
        alive = force kill.

        The watchdog's post-close escalation only runs while the stream
        loop is still ticking. Once stdout hits EOF the loop is gone, so
        an unbounded ``_proc.wait()`` there was the one place the
        contract was not enforced: a CLI that stalls after its final
        result (the documented GLM wedge) held the task RUNNING with no
        rc, no terminal status, forever (CI: 030d928e sat in silence
        6.5 min until the step was killed, while the identical
        2c6ff324 — whose CLI exited — completed in 8s). The fix is the
        design, not a bigger timeout: the SAME grace the watchdog uses,
        then the SAME escalation.
        """
        proc = self._proc
        if proc is None:
            return -1
        try:
            return await asyncio.wait_for(
                proc.wait(), timeout=_POST_CLOSE_KILL_GRACE_S
            )
        except TimeoutError:
            logger.warning(
                'Process for %s still alive %.0fs after stdin close '
                '— escalating signals',
                self.task_id[:8],
                _POST_CLOSE_KILL_GRACE_S,
            )
            self._escalation_reaped = True
            await self._force_kill()
            return await proc.wait()

    def _reap_counts_as_error(self, return_code: int) -> bool:
        """Did this exit earn the task an error?

        The result branch's invariant — "the LAST accepted result's
        error state is the turn's" — extends to the process: a signal
        WE sent to reap a CLI that stalled after a clean final result
        and our own stdin close is lifecycle cleanup, not a task error
        (Brief #15b: 030d928e delivered its result and must end
        COMPLETED, not FAILED with rc=-9). A reap that found NO
        accepted result — or an error as the last one — still fails the
        task, and so does any non-zero rc the process produced on its
        own.
        """
        if return_code == 0:
            return False
        return not (
            self._escalation_reaped
            and self._turn_result_seen
            and not self._last_result_is_error
        )

    async def _apply_exit_code(self, return_code: int) -> None:
        """Fold the process's exit into the turn's error state.

        ONE rule for every exit path — the task stream loop and the
        workspace assistant's loop both call this, so a reap can never
        be an error in one and cleanup in the other.
        """
        if return_code == 0:
            return
        if getattr(self, 'switch_failed', False):
            return  # noted at the result event; the turn runs again
        if getattr(self, '_question_park', None) is not None:
            # Stopped on purpose: the question went unanswered and the
            # task parks in WAITING (app.question_park) — not an error.
            await self._emit_message(
                'system',
                'Agent paused — waiting for the answer to its question',
            )
            return
        if getattr(self, '_plan_park', False):
            # Stopped on purpose: the plan waits PLANNED for review.
            await self._emit_message(
                'system', 'Agent paused — the plan waits for your review'
            )
            return
        if self._reap_counts_as_error(return_code):
            self._is_error_result = True
            await self._emit_message(
                'system',
                f'Agent exited with code {return_code}',
            )
        else:
            await self._emit_message(
                'system',
                f'Agent process reaped (rc={return_code}) after its '
                'final result — post-close cleanup, not a task error',
            )

    async def _close_stdin(self, reason: str, emit: bool = True):
        """Close the CLI's stdin — the turn terminator. Idempotent.

        Emits a ``turn_idle_close`` agent_event so transcripts show WHY
        a turn ended (post-mortems on early/late closes need this).
        ``emit=False`` for the legacy inline close (linger=0 at the
        result event) — that path predates the event and stays silent
        so rollout stage 1 is byte-identical in message streams.
        """
        if self._input_closed:
            return
        if self._proc and self._proc.stdin:
            try:
                self._proc.stdin.close()
            except Exception:
                pass
        self._input_closed = True
        if self._stdin_closed_at is None:
            self._stdin_closed_at = time.monotonic()
        if emit:
            await self._emit_message(
                'agent_event',
                json.dumps({'event': 'turn_idle_close', 'reason': reason}),
            )

    async def _handle_result_event(self, event: dict) -> None:
        """The ``result`` event: turn boundary, deliverable, close.

        Extracted from ``_StreamMixin._handle_event`` (the stream
        module hit its size limit). Owns everything a result event
        decides: usage accumulation, the open-work hold, the turn
        boundary (``result`` card vs planning-phase message), the
        deliverable capture, and the turn-termination close.
        """
        await accumulate_run_usage(self.task_id, event)
        text = event.get('result', '')
        is_error = event.get('is_error', False)
        # ── A resumed conversation its model would not take ──
        # Not the turn's outcome: the orchestrator runs the turn again
        # with the conversation as text (app.ai.model_switch), so
        # nothing is shown and the process ends here.
        if is_error and first_request_failed(self, event_text(event)):
            self.switch_failed = True
            self._is_error_result = True
            self._last_result_event = event_text(event)
            logger.warning(
                'Task %s: resumed session %s failed its first request '
                'under profile %s: %s',
                self.task_id[:8],
                self.resume_session_id,
                self.profile_id,
                self._last_result_event[:300],
            )
            await self._close_stdin('resume_failed', emit=False)
            return
        # ── The breaker's interrupt ─────────────────────────
        # The loop breaker ended this turn for a looping agent
        # (``_park_looping_turn``): the interrupted result is the
        # system's turn end, never the agent's failure. It takes the
        # open-work park below like any turn end; if the work already
        # ended meanwhile, one note continues the task instead.
        # A turn that ended on its own before the interrupt landed
        # (a success result) is just that: the flag only clears.
        if getattr(self, '_interrupted_for_park', False):
            self._interrupted_for_park = False
            if is_error:
                text, is_error = text or '', False
                if self._async_agents:
                    self._release_inactive_async()
                if self._executing and not self._async_agents:
                    await self.send_user_message(LOOP_PARK_WORK_DONE)
                    return
        # ── Open-work guard ─────────────────────────────────
        # A `result` while async subagents this turn launched are
        # still running is NOT the end of the turn: closing stdin here
        # would drop the approvals that work still needs. Re-drive
        # the agent on the live channel instead, within the budget
        # `_TurnHoldMixin` owns.
        if self._executing and not is_error:
            self._note_hold_turn_end()
            # A turn whose model response stopped with NO stop reason,
            # no text and no action is a stream that ended early, not
            # an answer. Observed in CI: "save this as a skill" got a
            # thinking block, stop_reason "", and the CLI closed the
            # turn as success with nothing done. Continue it once.
            if (
                event.get('stop_reason') == ''
                and not (text or '').strip()
                and not self._empty_turn_continued
            ):
                self._empty_turn_continued = True
                await self.send_user_message(EMPTY_TURN_CONTINUE)
                return
            # Verify tracked work against the CLI's own records before
            # holding this result: work the CLI no longer lists (or that
            # outlived the parked bound) is not running, so a turn that
            # ends with a valid result after its work is gone completes
            # successfully instead of parking on a stale entry.
            if self._async_agents:
                self._release_inactive_async()
            if self._async_agents and self._parked_since is not None:
                max_s = _parked_work_max_s()
                if max_s > 0 and time.monotonic() - self._parked_since >= max_s:
                    await self._release_at_park_bound()
            hold_reason = self._async_agents_pending_reason()
            if hold_reason:
                # PARK, don't redrive. The Stop gate already refused
                # the first stop of this wait with the wait rule (one
                # round, like every gate); re-driving here on every
                # turn end built the stop→deny→text→stop loop that
                # rule exists to prevent. The premature result is
                # still intercepted — it never becomes a result card,
                # stdin stays open so the pending work's approvals
                # keep flowing — and the quiescence watchdog is the
                # single owner of "parked with background work": it
                # holds the session until the work ends (its CLI task
                # records release it, or the parked bound settles it).
                # No instruction is injected; nothing is spent from
                # the hold budget.
                now = time.monotonic()
                self._parked_with_open_work = True
                if self._parked_since is None:
                    self._parked_since = now
                previous = self._parked_result or {}
                recorded = (
                    self._recorded_result
                    if self._recorded_result is not None
                    else previous.get('recorded')
                )
                files = list(self._recorded_files) or list(
                    previous.get('files') or []
                )
                self._parked_result = {
                    'text': text,
                    'is_error': bool(is_error),
                    'subtype': event.get('subtype'),
                    'recorded': recorded,
                    'files': files,
                }
                await self._emit_message(
                    'agent_event',
                    json.dumps({'event': 'open_work_parked'}),
                )
                return
        if event.get('subtype') == 'success' and not is_error:
            self._agent_success = True
        # A result message is the "turn ended" signal downstream
        # consumers (UI, the e2e test poll, the follow-up agent
        # loop) depend on — and a process now hosts MANY turns
        # (initial turn, hold redrives, task-notification
        # continuations, injected follow-ups). Every ACCEPTED
        # execute-phase result is a turn boundary and gets its own
        # ``result`` card; ``_result_text`` tracks the LAST one
        # (the process's final word is the deliverable).
        #
        # Keep:
        #   - any non-empty text (real result)
        #   - the first result of a TURN even if empty — the only
        #     end-of-turn signal a chat-mode follow-up session
        #     ever produces, and weaker models (GLM-4.7, observed)
        #     sometimes emit their answer only in a ``thinking``
        #     block, leaving the result text empty.
        # Drop:
        #   - empty non-first results (no payload, no new turn)
        #   - empty planning-phase results
        is_turn_first_result = self._executing and not self._turn_result_seen
        should_emit = text or is_turn_first_result
        if should_emit and self._executing:
            # Last-wins, assigned not sticky: a recovered turn
            # (error result, then a later success) must not ship
            # FAILED; the fold into ``_is_error_result`` happens
            # at process exit. Forced errors (circuit breaker,
            # rc!=0) set ``_is_error_result`` directly and are
            # never cleared here.
            await self._accept_execute_result(
                text, is_error, event.get('subtype')
            )
        elif should_emit:
            # Planning-phase results are conversation, not a turn
            # boundary. The CLI's result repeats the turn's last
            # assistant text, already emitted above: only a result
            # that says something new (e.g. an answer the model
            # gave in no text block) becomes a message.
            self._last_result_event = text
            if is_error:
                self._is_error_result = True
            if text.strip() != self._last_assistant_text.strip() and (
                not (is_error and is_credential_error_result(text))
            ):
                await self._emit_message('assistant', text)
        # Turn termination. The CLI never exits on its own with
        # stdin open (spike-verified), so closing stdin IS the
        # terminator — the question is when. With a linger window
        # configured, the quiescence watchdog in
        # _maybe_close_idle_turn owns it (close only when gates
        # pass, no async subagents pending, and the stream has
        # been quiet); linger=0 preserves the legacy close-at-
        # result. The plan-skip close stays unconditional: an
        # agent that exited plan_then_execute without ExitPlanMode
        # deadlocks otherwise (we wait for stdout, CLI waits for
        # stdin).
        if not self._plan_saved and not self._executing:
            if not await self._nudge_for_plan(is_error):
                await self._close_stdin('plan_skip', emit=False)
        elif self._executing and self._unfinished_note:
            await self._close_stdin('park_bound')
        elif self._executing and self._turn_linger_seconds() <= 0:
            await self._close_stdin('legacy_result_close', emit=False)
