"""Stream reader + event handling for AgentSession.

Mixed into AgentSession via multiple inheritance.  Methods here
reference attributes initialised by AgentSession.__init__ and call
other methods defined on the primary class.
"""

import asyncio
from datetime import UTC, datetime
import json
import logging
import time

from app.ai.background_wait import heartbeat_ms
from app.ai.claude_backend_tripwire import _TripwireMixin
from app.ai.claude_backend_utils import (
    AGENT_DEBUG,
    discard_custom_mcp_config,
    get_next_seq,
)
from app.ai.model_switch import (
    event_text,
    first_request_failed,
    is_model_answer,
    shows_image,
)
from app.ai.stop_gates.listing_upload_gate import rollover_upload_markers
from app.ai.stream_event_trace import trace_stream_event
from app.ai.task_status_reconcile import reconcile_streaming_run_status
from app.database import async_session
from app.errors import (
    STREAM_ERROR_MAP,
    is_credential_error_result,
    terminal_error_category,
)
from app.events.bus import event_bus
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.task_status_cas import save_agent_plan
from app.task_usage import meter_event
from app.todos import valid_todos

logger = logging.getLogger(__name__)

# ``authentication_failed`` api_retry events tolerated before the run is
# stopped (see ``_StreamMixin._on_credential_rejected``).
AUTH_REJECTIONS_BEFORE_STOP = 2

# Consecutive status-less api_retry events tolerated before the run is
# stopped as a dead endpoint (see
# ``_StreamMixin._on_endpoint_unreachable``). Five, from the pinned
# CLI's measured backoff (2.1.x: ~0.5s, 1s, 2s, 4.5s, 9s, 19s, …):
# five attempts span ~17s — enough for a short blip (a wifi roam, a
# DNS refresh) to clear — while attempt six alone waits ~19s and the
# full ten-attempt schedule sums to ~10 minutes of a "running" task
# that cannot succeed.
CONNECTION_FAILURES_BEFORE_STOP = 5

# How long to wait on a single `stdout.readline()` before issuing
# a stall-reaper heartbeat bump. The model can take minutes to
# generate a multi-KB tool input on slow providers; we need to
# distinguish that from a wedged subprocess. Picked at 60s so
# heartbeats land just inside `_maybe_bump_updated_at`'s 60s
# throttle. Module-level so tests can patch.
_READLINE_HEARTBEAT_TIMEOUT_S = 60.0


class _StreamMixin(_TripwireMixin):
    """Stdout/stderr readers and stream-json event handlers."""

    # Why the run was ended by the backend rather than by the agent —
    # the task's error when set (``task_finalize`` prefers it over the
    # CLI's last result, which after an interrupt says nothing useful).
    _fatal_error: str | None = None
    _credential_rejections = 0
    _connection_failures = 0
    #: ``app.ai.model_switch``: the model answered at least once in this
    #: process; the resumed conversation failed its first request.
    model_answered = False
    switch_failed = False

    def _on_credential_rejected(self):
        """End the run once the provider has rejected the credential twice.

        The CLI retries a 401 like any transient error — ten backed-off
        attempts, 3+ minutes of a "running" task with nothing on screen
        — and then fails anyway: a rejected key does not recover by
        waiting. The FIRST rejection is let through, because that is
        when Claude Code refreshes an expired OAuth login (the
        ``default`` profile) and the retry succeeds; a second one is
        final.
        """
        self._credential_rejections += 1
        if self._credential_rejections < AUTH_REJECTIONS_BEFORE_STOP:
            return
        if self._fatal_error:
            return
        self._fatal_error = (
            f'The AI provider rejected the credentials of profile '
            f'"{self.profile_id}" (HTTP 401) — stopped instead of '
            f'retrying. Update the API key in Settings → AI.'
        )
        self._is_error_result = True
        self._error_category = 'auth_failed'
        logger.warning(
            'Task %s: provider rejected profile %s credentials %d times '
            '— stopping the run',
            self.task_id[:8],
            self.profile_id,
            self._credential_rejections,
        )
        asyncio.create_task(self.stop())

    def _on_endpoint_unreachable(self):
        """End the run once retries stop reaching the endpoint at all.

        An ``api_retry`` with no ``error_status`` is a request that
        never got an HTTP answer — connection refused, DNS failure,
        unreachable (the pinned CLI reports ``error: "unknown"`` with
        ``error_status: null``; measured live against both a refused
        and an unresolvable endpoint). Unlike a 429/5xx, where the
        endpoint ANSWERED and the CLI's backoff is doing its job, a
        run that cannot reach its endpoint only rides out a backoff
        designed for a reachable service — ~10 minutes of a "running"
        task on the pinned CLI's schedule — and then fails anyway.
        Same shape as the credential-rejection stop: a short blip
        recovers within the first few attempts; past
        ``CONNECTION_FAILURES_BEFORE_STOP`` consecutive status-less
        retries the run fails with its category.
        """
        self._connection_failures += 1
        if self._connection_failures < CONNECTION_FAILURES_BEFORE_STOP:
            return
        if self._fatal_error:
            return
        self._fatal_error = (
            f'The AI service of profile "{self.profile_id}" could not '
            f'be reached after {CONNECTION_FAILURES_BEFORE_STOP} '
            f'consecutive attempts — stopped instead of retrying. '
            f'Check the service address in Settings → AI and the '
            f'network, then retry.'
        )
        self._is_error_result = True
        self._error_category = 'connection_failed'
        logger.warning(
            'Task %s: endpoint of profile %s unreachable after %d '
            'consecutive connection failures — stopping the run',
            self.task_id[:8],
            self.profile_id,
            self._connection_failures,
        )
        asyncio.create_task(self.stop())

    async def _stream_stderr(self):
        """Read stderr and log it in real-time for debugging."""
        try:
            while self._proc and self._proc.stderr:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                text = line.decode('utf-8', errors='replace').strip()
                if text:
                    logger.warning(
                        'Agent stderr [%s]: %s',
                        self.task_id[:8],
                        text,
                    )
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(
                'Stderr reader error for %s: %s',
                self.task_id[:8],
                e,
            )

    async def _stream_output(self):
        """Read stdout line by line, parse stream-json events."""
        try:
            while self._proc and self._proc.stdout:
                # Timed readline serves two masters: the stall-
                # reaper heartbeat (a healthy provider can compose a
                # multi-KB tool input for 5+ min with ZERO deltas —
                # deepseek, task 73032910 — and must not be reaped
                # while the subprocess is alive) and the turn
                # watchdog (a pending soft linger needs finer wakeups
                # than 60s or a 5s quiet-tier close lands a minute
                # late — so shrink the timeout only while a close is
                # actually plausible).
                timeout_s = _READLINE_HEARTBEAT_TIMEOUT_S
                linger = self._turn_linger_seconds()
                if (
                    linger > 0
                    and self._turn_result_seen
                    and not self._input_closed
                ):
                    timeout_s = min(timeout_s, max(1.0, linger))
                if self._parked_with_open_work and not self._input_closed:
                    # Parked heartbeats, liveness checks and the settled
                    # result all run on this tick: tick at the wait
                    # cadence, never the coarse stall-reaper interval.
                    timeout_s = min(timeout_s, max(1.0, heartbeat_ms() / 1000))
                try:
                    line = await asyncio.wait_for(
                        self._proc.stdout.readline(),
                        timeout=timeout_s,
                    )
                except TimeoutError:
                    if self._proc and self._proc.returncode is None:
                        # Subprocess still running. Give the turn
                        # watchdog its tick (soft linger / hard idle /
                        # post-close kill escalation), then bump the
                        # stall-reaper heartbeat — UNLESS stdin is
                        # already closed and the CLI is overstaying:
                        # keeping the heartbeat then would shield a
                        # wedged process from every backstop (the
                        # documented GLM stall-after-result).
                        await self._idle_tick()
                        continue
                    # Subprocess died with no output — exit loop so
                    # the wait/cleanup path runs.
                    break
                if not line:
                    break
                text = line.decode('utf-8', errors='replace').strip()
                if not text:
                    continue
                # A keep_alive says the process exists, not that the turn
                # is moving: a CLI waiting out its background work after
                # stdin closed sends one every 30s, which held off the
                # post-close escalation and every other backstop.
                if text.startswith('{"type":"keep_alive"'):
                    await self._idle_tick()
                    continue
                # Any stdout traffic (events, control requests,
                # subagent activity) means the turn is alive — reset
                # the quiescence timer, and give the stall reaper the
                # same answer. Liveness used to be bumped per event
                # KIND (text/thinking/tool-input deltas, persisted
                # messages), so each kind the CLI added was invisible
                # until someone listed it: a model thinking for 3 min
                # streamed ~500 ``system/thinking_tokens`` events a
                # minute and was reaped as stalled. Throttled inside.
                self._last_activity_at = time.monotonic()
                if (
                    self._parked_with_open_work
                    and self._work_released_at is not None
                ):
                    # A continuation turn is streaming after the work
                    # drained: keep the settle window quiet-relative so
                    # its result lands before the held one is promoted.
                    self._work_released_at = self._last_activity_at
                await self._maybe_bump_updated_at()

                try:
                    event = json.loads(text)
                except json.JSONDecodeError:
                    await self._emit_message('assistant', text)
                    continue

                etype = event.get('type', '')
                if etype == 'control_request':
                    await self._handle_control_request(event)
                else:
                    await self._handle_event(event)

            # stdout closed — close stdin through the shared path (so
            # the post-close clock is armed) and wait for the process
            # with the SAME bound the watchdog enforces. The old inline
            # close + unbounded ``_proc.wait()`` was the one place the
            # "stdin closed + grace + alive = escalate" contract was
            # not enforced: a CLI stalling after its final result wedged
            # the task forever (see _wait_process_exit_after_close).
            await self._close_stdin('stdout_eof', emit=False)
            return_code = await self._wait_process_exit_after_close()

            await self._apply_exit_code(return_code)

            # The LAST accepted result's error state is the turn's:
            # an intermediate error a later turn recovered from must
            # not ship FAILED, and a final error must. Forced errors
            # (circuit breaker, rc!=0 above) are already set and are
            # never cleared by a benign last result.
            if getattr(self, '_last_result_is_error', False):
                self._is_error_result = True

            # Categorize from the result text when events set no
            # category; the not-logged-in marker overrides (errors.py).
            if self._is_error_result:
                # A planning-phase failure leaves _result_text empty
                # (only execute-phase results set it): the last result
                # event carries the CLI's line there.
                self._error_category = terminal_error_category(
                    self._error_category,
                    self._result_text or self._last_result_event,
                    fatal_error=bool(self._fatal_error),
                )

            # Plan-skip fallback: agent exited plan_then_execute
            # without calling ExitPlanMode, so _executing was
            # never set and _result_text stayed empty.  Use the
            # last result event text so plan-skip detection in
            # auto_run_task can see the result.
            if (
                not self._result_text
                and self._last_result_event
                and self.mode == 'plan_then_execute'
                and not self._plan_saved
                and return_code == 0
            ):
                self._result_text = self._last_result_event

            # Save the result — never a credential-error line (the
            # last result event's is_error plus the CLI's exact line).
            if return_code == 0 and not (
                self._last_result_is_error
                and is_credential_error_result(self._result_text)
            ):
                if self._result_text:
                    await self._save_result(self._result_text)

            # Exited plan mode with no plan — benign or a dead run,
            # depending on whether execution ever started.
            if (
                self.mode == 'plan_then_execute'
                and not self._plan_saved
                and return_code == 0
            ):
                await self._settle_missing_plan()

            await event_bus.emit(
                'agent_done',
                {
                    'task_id': self.task_id,
                    'return_code': return_code,
                    'mode': self.mode,
                },
            )

        except asyncio.CancelledError:
            await event_bus.emit(
                'agent_done',
                {
                    'task_id': self.task_id,
                    'return_code': -1,
                    'interrupted': True,
                },
            )
        except Exception as e:
            logger.exception(
                'Agent stream error for task %s: %s',
                self.task_id,
                e,
            )
            await self._emit_message('system', f'Agent error: {e}')
        finally:
            # Snapshot any unanswered AskUserQuestion requests before
            # the handler coroutines get a chance to pop them. The
            # task runner reads `_last_pending_questions` after
            # `done` fires to decide between FAILED and WAITING —
            # `stop()` does the same capture on its own path, but
            # natural subprocess exit never calls `stop()`.
            if self._pending_questions and not self._last_pending_questions:
                self._last_pending_questions = dict(self._pending_questions)
            # End-of-session signal. Runs no matter how the reader
            # exits (normal, cancelled, exception). May also be set
            # from `stop()`'s early-return defensive path —
            # `asyncio.Event.set()` is idempotent, so extra calls are
            # harmless and waiters observe only the first.
            # `_wait_for_session_end` blocks on this instead of
            # polling `running` / `is_running`, closing the race
            # where a waiter could exit between the subprocess dying
            # and a retry registering a fresh session under the same
            # task_id.
            self.done.set()

    async def _idle_tick(self):
        """The process is alive and the turn is quiet: watchdog, then
        the stall-reaper heartbeat (not after stdin closed)."""
        await self._maybe_close_idle_turn()
        if self._stdin_closed_at is None:
            await self._maybe_bump_updated_at()

    async def _handle_event(self, event: dict):
        """Route stream-json events to SSE."""
        etype = event.get('type', '')

        # Partial parts: one STREAM_DELTA line below, not a full dump.
        if AGENT_DEBUG and etype != 'stream_event':
            logger.info(
                'AGENT_DEBUG [%s] event=%s',
                self.task_id[:8],
                json.dumps(event, ensure_ascii=False)[:2000],
            )

        await meter_event(
            self.task_id, self._usage_meter, self._usage_provider, event
        )

        if etype in ('user', 'system'):
            self._track_async_agents(event)
        if etype == 'user':
            # Feed the loop breaker: a repeat call is only a loop if
            # its answer repeats too (claude_backend_utils.check_tool_loop).
            self._note_tool_results(event)
            # The output tripwire (app/ai/output_tripwire): a tool
            # result showing a vendor's private path is recorded (log
            # + a transcript notice); the task keeps running.
            await self._scan_tool_results_tripwire(event)
            if shows_image(event):
                await self._persist_image_session()

        if etype == 'assistant':
            # Capture error category from assistant error events
            # (e.g. {"error": "authentication_failed"})
            err_type = event.get('error')
            if err_type and not self._error_category:
                self._error_category = STREAM_ERROR_MAP.get(err_type, err_type)
            # An assistant message is a COMPLETED request: the endpoint
            # answered, so any connection-failure streak is over.
            self._connection_failures = 0
            content = event.get('message', {}).get('content', [])
            if is_model_answer(event):
                self.model_answered = True
            elif first_request_failed(self, event_text(event)):
                return  # the result event right after it ends the run
            for block in content:
                if block.get('type') == 'text':
                    if self._executing:
                        self._exec_phase_text_parts.append(block['text'])
                    self._last_assistant_text = block['text']
                    # A credential error is not an answer — never a
                    # card. Gated on the event's STRUCTURED error
                    # field plus the CLI's exact line, so a legitimate
                    # answer that starts like one is never eaten.
                    if not (
                        err_type and is_credential_error_result(block['text'])
                    ):
                        await self._emit_message('assistant', block['text'])
                elif block.get('type') == 'thinking':
                    thinking = block.get('thinking', '')
                    if thinking:
                        await self._emit_message('thinking', thinking)
                elif block.get('type') == 'tool_use':
                    self._had_tool_use = True
                    tool_name = block.get('name', '')
                    tool_input = block.get('input', {})
                    # Q&A finalize signal (see task_status_reconcile):
                    # a real tool action after the last answer = progress
                    # toward done. Exclude AskUserQuestion (the question).
                    if 'AskUserQuestion' not in tool_name:
                        self._tool_use_since_answer = True
                    # Subagent-originated events carry the id of the
                    # Agent/Task tool_use that spawned them; the main
                    # agent's own events have it null. This is the
                    # spawn-tracking key for async agents.
                    parent_id = event.get('parent_tool_use_id')
                    if parent_id and block.get('id'):
                        self._subagent_tool_use_ids.add(block['id'])
                    if tool_name in ('Agent', 'Task') and not parent_id:
                        # Track main-agent spawns so the launch ack
                        # (tool_result) can flag async agents.
                        _bid = block.get('id')
                        if _bid:
                            self._agent_spawn_ids.add(_bid)
                    todos = (
                        valid_todos(tool_input.get('todos'))
                        if tool_name == 'TodoWrite'
                        else None
                    )
                    if todos is not None:  # None: not TodoWrite, or malformed
                        await event_bus.emit(
                            'task_todos',
                            {
                                'task_id': self.task_id,
                                'todos': todos,
                            },
                        )
                        await self._persist_todos(todos)
                    await self._emit_message(
                        'tool_use',
                        json.dumps(
                            {
                                'tool': tool_name,
                                'input': tool_input,
                            },
                            ensure_ascii=False,
                        ),
                    )

        elif etype == 'result':
            await self._handle_result_event(event)

        elif etype == 'stream_event':
            # Partial-message SSE part (CLAUDE_CODE_INCLUDE_PARTIAL_
            # MESSAGES=1). The any-line bump above already fed the
            # stall-reaper heartbeat; this branch only CONSUMES it (no
            # agent_event row per part, no frontend re-emit).
            if AGENT_DEBUG:
                trace_stream_event(self.task_id, event)

        elif etype == 'content_block_delta':
            delta = event.get('delta', {})
            dtype = delta.get('type')
            # Per-delta trace for diagnosing stream stalls (e.g.
            # whether ``input_json_delta`` is arriving during long
            # tool-input composition but failing to trigger the
            # heartbeat). Gated on AGENT_DEBUG so prod logs stay
            # clean.
            if AGENT_DEBUG:
                try:
                    if dtype == 'text_delta':
                        sz = len(delta.get('text', '') or '')
                    elif dtype == 'thinking_delta':
                        sz = len(delta.get('thinking', '') or '')
                    elif dtype == 'input_json_delta':
                        sz = len(delta.get('partial_json', '') or '')
                    else:
                        sz = -1
                    logger.info(
                        'STREAM_DELTA task=%s type=%s size=%d',
                        self.task_id[:8],
                        dtype,
                        sz,
                    )
                except Exception:
                    pass
            if dtype == 'text_delta':
                await self._emit_ephemeral('delta', delta.get('text', ''))
            elif dtype == 'thinking_delta':
                await self._emit_ephemeral(
                    'thinking_delta',
                    delta.get('thinking', ''),
                )
            elif dtype == 'input_json_delta':
                # Tool-input composition (e.g. a multi-KB Write call's
                # `content` arg). The partial JSON is not user-readable
                # so we don't surface it via SSE — but the model IS
                # making forward progress and the stall reaper must
                # see that. Without this bump, `Task.updated_at` goes
                # stale during long tool-input generation and the
                # reaper kills a healthy agent (see seq 188–194 in
                # task 73032910 — 5+ min Write of a 32KB audit report
                # was killed mid-generation). Throttled internally to
                # ≤1 DB write / 60s.
                await self._maybe_bump_updated_at()

        elif etype == 'system':
            if event.get('subtype') == 'init':
                # The CLI has read its --mcp-config files by now; the
                # custom-MCP one carries third-party tokens in clear.
                await asyncio.to_thread(
                    discard_custom_mcp_config, self.task_id, self.task_dir
                )
            sid = event.get('session_id')
            if sid:
                first = self.session_id is None
                self.session_id = sid
                if first and event.get('subtype') == 'init':
                    # New execution turn: move the prior turn's upload
                    # markers aside so this turn's upload gate is armed
                    # only by its own uploads. Once per session.
                    rollover_upload_markers(self.task_dir)
                # Persist task.session_id at the init event, not only
                # at end-of-stream. `--resume X` keeps the session id
                # as X (Claude Code does NOT mint a new id unless
                # --fork-session is passed, which we never do), so
                # this early write is either:
                #   - a no-op for --resume runs (value already in DB)
                #   - the authoritative write for fresh runs
                # The reason we can't rely on end-of-stream alone:
                # Claude Code sometimes stalls between emitting its
                # final `result` event and exiting the process (seen
                # with GLM-4.7), which defers `_save_result`
                # indefinitely and leaves task.session_id=NULL.
                # Skip when resume_session_id is set — task.session_id
                # is already that value, so the DB round-trip has
                # nothing to contribute.
                if (
                    first
                    and event.get('subtype') == 'init'
                    and not self.resume_session_id
                ):
                    await self._persist_session_id(sid)
            # Capture error category from api_retry events
            # (e.g. {"subtype": "api_retry", "error": "unknown"})
            if event.get('subtype') == 'api_retry':
                err_type = event.get('error')
                if err_type and not self._error_category:
                    self._error_category = STREAM_ERROR_MAP.get(
                        err_type, err_type
                    )
                if err_type == 'authentication_failed':
                    self._on_credential_rejected()
                elif event.get('error_status') is None:
                    # No HTTP status at all: the request never reached
                    # an endpoint (refused / DNS / unreachable).
                    self._on_endpoint_unreachable()
                else:
                    # The endpoint ANSWERED (429/5xx/...): the CLI's
                    # own retry policy stands, and any connection
                    # streak from before it did is over.
                    self._connection_failures = 0

        else:
            await self._emit_message(
                'agent_event',
                json.dumps(event, ensure_ascii=False),
            )

    async def _save_design_plan(
        self, plan_text: str, *, waits_for_approval: bool = True
    ) -> bool:
        """Save the plan to DB and emit SSE update.

        ``waits_for_approval`` False: the plan runs at once, so the
        task is never ``planned``, the session is not parked and the
        lifecycle owner keeps waiting for the session to end.

        Returns False when the task is no longer in a planning status —
        another path (the hand-off of a schedule planner's plan, a stop)
        already moved it — and the plan was not saved (see
        :func:`app.task_status_cas.save_agent_plan`). The caller must
        then refuse the ExitPlanMode. A DB error is logged and returns
        True, leaving the flow as it was.
        """
        try:
            async with async_session() as db:
                # For --resume runs the session id is a no-op (value
                # already in DB); for fresh runs it's the
                # end-of-plan-phase checkpoint.
                status = await save_agent_plan(
                    db,
                    self.task_id,
                    plan_text,
                    waits_for_approval=waits_for_approval,
                    session_id=self.session_id,
                )
            if status is None:
                logger.warning(
                    'Task %s is no longer planning; its late ExitPlanMode '
                    'plan was not saved',
                    self.task_id[:8],
                )
                return False
            await event_bus.emit(
                'task_update',
                {
                    'task_id': self.task_id,
                    'status': status,
                    'plan': plan_text,
                    'error': None,
                },
            )
            self._plan_saved = True
            # Wake any waiter in `_wait_for_session_end` (interactive
            # plan mode) so ownership of the task can pass to
            # `execute_planned_task` while the session stays alive
            # awaiting user approval. An auto-approved plan does not
            # park: its waiter (possibly started while the task was in
            # Review) must stay on the session end, or the task would
            # be finalized while the plan executes.
            if waits_for_approval:
                self.plan_saved_event.set()
        except Exception as e:
            logger.error(
                'Failed to save design plan for task %s: %s',
                self.task_id,
                e,
            )
        return True

    async def _emit_ephemeral(self, role: str, content: str):
        """Emit SSE event only — no DB persistence.

        Use for streaming deltas (text, thinking) that are
        ephemeral and reconstructed from complete blocks.
        Also bumps ``Task.updated_at`` (throttled to once per
        60 s) so the stall reaper sees activity during long
        streaming responses.
        """
        await event_bus.emit(
            'task_message',
            {
                'task_id': self.task_id,
                'role': role,
                'content': content,
            },
        )
        await self._maybe_bump_updated_at()

    async def _maybe_bump_updated_at(self):
        """Throttled ``Task.updated_at`` bump (≤1 write / 60 s).

        Keeps the stall reaper happy during slow delta streaming
        without the cost of a DB write per chunk.
        """
        now = datetime.now(UTC)
        last = getattr(self, '_last_updated_at_bump', None)
        if last and (now - last).total_seconds() < 60:
            return
        self._last_updated_at_bump = now
        try:
            async with async_session() as db:
                task = await db.get(Task, self.task_id)
                if task:
                    task.updated_at = now.isoformat()
                    await db.commit()
        except Exception:
            logger.debug(
                'Failed to bump updated_at for %s',
                self.task_id[:8],
                exc_info=True,
            )

    async def _emit_message(self, role: str, content: str):
        """Emit a task message event via SSE and persist to DB."""
        await self._emit_ephemeral(role, content)
        reconciled_to: str | None = None
        try:
            async with self._emit_lock:
                async with async_session() as db:
                    seq = await get_next_seq(db, self.task_id)
                    msg = TaskMessage(
                        task_id=self.task_id,
                        role=role,
                        content=content,
                        seq=seq,
                    )
                    db.add(msg)
                    # Bump Task.updated_at in the same txn so
                    # stall_reaper's activity signal reflects reality
                    # — without this, `updated_at` only moves on
                    # lifecycle transitions (init / plan / result /
                    # first tool-use) and a busy agent gets reaped
                    # after 5 min despite dozens of messages.
                    task = await db.get(Task, self.task_id)
                    if task is not None:
                        task.updated_at = datetime.now(UTC).isoformat()
                        # Backstop invariant: a session that streams is
                        # live, so it can't still be QUEUED/PENDING.
                        # Reconcile once (see task_status_reconcile) so a
                        # missed on_start transition can't strand the
                        # task — which disables the input bar AND blinds
                        # the RUNNING-only stall reaper. A session that
                        # was told to stop passes ``_stopping``: its
                        # late events are residue of an ended turn and
                        # must not flip a row queued for a NEW one.
                        if not self._status_reconciled:
                            self._status_reconciled = True
                            reconciled_to = reconcile_streaming_run_status(
                                task, stopping=self._stopping
                            )
                            if reconciled_to:
                                logger.warning(
                                    'Task %s streamed while not RUNNING — '
                                    'reconciled to %s',
                                    self.task_id[:8],
                                    reconciled_to,
                                )
                    await db.commit()
            # Broadcast the corrected status OUTSIDE the txn/lock so
            # every client (and the reaper's next pass) leaves QUEUED.
            if reconciled_to is not None:
                await event_bus.emit(
                    'task_update',
                    {'task_id': self.task_id, 'status': reconciled_to},
                )
        except Exception as e:
            logger.warning(
                'Failed to persist message for task %s: %s',
                self.task_id,
                e,
            )

    async def _persist_todos(self, todos: list[dict]):
        """Save current todo list to the task record in DB."""
        try:
            async with async_session() as db:
                task = await db.get(Task, self.task_id)
                if task:
                    task.todos = json.dumps(todos, ensure_ascii=False)
                    await db.commit()
        except Exception:
            logger.debug(
                'Failed to persist todos for task %s',
                self.task_id,
                exc_info=True,
            )
