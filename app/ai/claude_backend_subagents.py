"""Subagent lifecycle tracking + Stop-gate deny helpers for AgentSession.

Mixed into AgentSession via multiple inheritance (sibling of
``_HookMixin`` / ``_StreamMixin``). Methods here reference attributes
initialised by ``_init_subagent_state`` (called from
``AgentSession.__init__``) and call methods defined on the other
mixins (``_send_hook_response``).

Two structural rules live here:

- **A turn cannot end under running async work it launched.** The CLI
  emits its ``result`` as soon as the MAIN agent stops, but two kinds of
  async work it launched keep running: async **subagents** (Agent tool)
  and **background shell commands** (Claude Code auto-backgrounds any
  Bash that exceeds its blocking budget — a slow ``find`` is the classic
  case — and ``run_in_background`` does so explicitly). Closing stdin
  under either default-denies its remaining tool calls / orphans the
  process (observed live: a subagent died mid-verification claiming
  it was "running in the background"; and an orphaned background ``find``
  poisoned the next ``--resume`` with a reconciliation notification that
  aborted the turn). Both are tracked in ``_async_agents`` so the turn
  waits for each one's ``<task-notification>`` before ending.
"""

import asyncio
import logging
import re

from app.ai.background_wait import WAIT_FOR_BACKGROUND, bash_timeout_deny
from app.ai.claude_backend_utils import BREAKER_LOOP_REASON

logger = logging.getLogger(__name__)

# A background shell command's launch ack, emitted by BashTool AND
# PowerShellTool (identical phrasings) when a command is auto-backgrounded
# past the blocking budget or run with run_in_background. The captured id
# is the CLI's backgroundTaskId. Deliberately anchored on these three
# start-only prefixes so the TaskOutput/TaskStop "(No task) found with ID"
# messages never re-track a task the agent is only reading/stopping.
# ``python x.py`` etc. background through Bash, so this covers them too.
_BG_LAUNCH_RE = re.compile(
    r'(?:moved to the background|backgrounded by user|running in '
    r'background) with ID:\s*([A-Za-z0-9_-]+)'
)
# The CLI's OWN answer that a task has finished, from TaskOutput
# (``<task_id>X</task_id> … <status>completed</status>``) or TaskStop
# ("Task X is not running (status: completed)"). Either is as final as a
# <task-notification>, and sometimes it is the only completion there is:
# an agent that polls a background subagent with TaskOutput consumes the
# result, and no notification reached the stream for it.
_DONE_STATES = r'(?:completed|failed|killed|cancelled|canceled|stopped|error)'
_TASK_OUTPUT_DONE_RE = re.compile(
    r'<task_id>\s*([A-Za-z0-9_-]+)\s*</task_id>.*?<status>\s*'
    + _DONE_STATES
    + r'\s*</status>',
    re.S,
)
_TASK_NOT_RUNNING_RE = re.compile(
    r'Task\s+([A-Za-z0-9_-]+)\s+is not running \(status:\s*'
    + _DONE_STATES
    + r'\)'
)


class _SubagentMixin:
    """Async-subagent tracking + the Stop-hook deny chain."""

    def _init_subagent_state(self):
        """Per-session stream signals; see the module docstring.

        ``_agent_spawn_ids`` are the
        Agent/Task tool_use ids spawned by the main agent;
        ``_async_agents`` the subset confirmed ASYNC (launch ack) with
        no ``<task-notification>`` completion yet.
        """
        self._agent_spawn_ids: set[str] = set()
        self._async_agents: dict[str, str] = {}
        # tool_use ids a SUBAGENT made (its events carry a parent id), so
        # the PreToolUse hook can tell who is calling — see
        # tool_call_guards.subagent_finish_deny.
        self._subagent_tool_use_ids: set[str] = set()
        self._empty_turn_continued: bool = False

    def _async_agents_pending_reason(self) -> str | None:
        """Deny reason while async work launched this turn is still
        running — async subagents (Agent tool) OR background shell
        commands (Bash/PowerShell), both tracked in ``_async_agents``."""
        pending = getattr(self, '_async_agents', None)
        if not pending:
            return None
        ids = ', '.join(v or k for k, v in pending.items())
        return (
            f'{len(pending)} background task(s) you launched this turn '
            f'are still running ({ids}) — async subagents and/or '
            'backgrounded shell commands. This refusal is the only one: '
            'after it you may end your turn and park — the session stays '
            "open, and each task's completion notice (or its own "
            'timeout, which stops it and notifies) wakes you to '
            'incorporate the result. Never claim the work is finished '
            'while it still runs. '
            f'{WAIT_FOR_BACKGROUND} If one is no longer needed, tell the '
            'user what you launched and why you are abandoning it, and '
            'stop it (TaskStop) before finishing.'
        )

    def _bash_wait_cadence_deny(self, tool_input: dict) -> tuple | None:
        """One round per call shape of the over-cadence foreground deny.

        An over-cadence foreground Bash call is refused once with the
        wait rule as the reason; resubmitting the same command passes
        (the agent decides), while a different over-cadence command
        later gets its own one refusal — a refusal spent early must
        not open the door to every later blocking wait. See
        ``background_wait.bash_timeout_deny``.
        """
        shapes = getattr(self, '_cadence_denied_shapes', None)
        if shapes is None:
            shapes = self._cadence_denied_shapes = set()
        deny = bash_timeout_deny(tool_input, self._async_agents, shapes)
        if deny is not None:
            shapes.add(tool_input.get('command') or '')
        return deny

    def _tool_loop_breaker_action(
        self, tool_name: str, tool_input: dict
    ) -> tuple[bool, str | None]:
        """Whether a proven identical-call loop stops the session.

        A kill is the right answer only when nothing else explains the
        identical answers. While background work this session launched
        is still running (``_async_agents`` — the tracked launch acks
        and completion notices, never a guess), they are also the
        honest state of watching slow work — a progress file that has
        not moved YET — and the kill takes that work down with the
        session (observed: an agent polling ``tail -1 reconcile.log``
        about once a second while its reconciliation walked 20 stores;
        one slow store held the last line still for six polls and the
        breaker killed a job that was three quarters done). So with
        work pending, the FIRST firing denies with the wait rule
        instead, and only a loop that continues after being told stops
        the session — there is no path that allows the loop forever.

        The teaching is once per TASK, not per call shape: the first
        shape-hopping run (9bf45a21's job_error) spent its teaching
        four times over — each rewritten command (``pwd && …``, a
        ``sleep 40`` variant, ``cat``, a bare ``true``) got its own
        "once" — and only the fifth firing killed a session whose
        background reconciliation was still running. One teaching is
        what the wait rule needs to be understood by; every firing
        after that first one stops."""
        if not getattr(self, '_async_agents', None):
            return True, None
        if getattr(self, '_loop_taught_task', False):
            return True, None
        self._loop_taught_task = True
        return False, (
            'Your background work is still running, and an answer '
            'that has not changed does not mean it is stuck — its '
            'progress can be slower than your checks. Wait in one '
            'move that returns when there is news (the completion '
            'notice arrives on its own) instead of checking every '
            'few seconds. Continued rapid checks will stop this '
            'session.'
        )

    async def _answer_tool_loop(
        self, tool_name: str, tool_input: dict, deny
    ) -> None:
        """Answer a proven identical-call loop on either hook surface.

        ``deny(reason)`` sends a PreToolUse denial through the channel
        the surface speaks — the hook-callback response or the
        CanUseTool control response; the reason text is the surface's
        only difference."""
        stop, teach = self._tool_loop_breaker_action(tool_name, tool_input)
        if not stop:
            logger.warning(
                'Circuit breaker: agent %s looped (%s) with'
                ' background work running — teaching once',
                self.task_id[:8],
                tool_name,
            )
            await deny(teach)
            return
        logger.warning(
            'Circuit breaker: agent %s stuck in loop (%s), stopping',
            self.task_id[:8],
            tool_name,
        )
        await deny(BREAKER_LOOP_REASON)
        self._is_error_result = True
        self._error_category = 'agent_loop'
        asyncio.create_task(self.stop())

    def _track_async_agents(self, event: dict):
        """Maintain the set of still-running ASYNC work (subagents +
        background shell commands):

        - subagent launch ack: the tool_result for an Agent/Task spawn
          whose text starts "Async agent launched successfully" (sync
          spawns return the subagent's final answer instead).
        - background-shell launch ack: any tool_result carrying a
          "…background… with ID: <id>" line (Bash/PowerShell auto-
          background or run_in_background). Keyed by that id.
        - completion, any of three records naming the task in a
          terminal state: the stream's ``system``/``task_notification``
          event (the one current CLIs actually emit); a
          ``<task-notification …>`` user message (older CLIs echoed it;
          attribute OR element id form); or the CLI's own TaskOutput /
          TaskStop tool_result. The last is not optional: an agent that
          polled a background subagent with TaskOutput got
          ``<status>completed</status>`` and nothing else reached the
          stream. A user-message notification carrying no id we can match
          clears the whole set (fail open — never wedge a turn on a format
          change).
        """
        if event.get('type') == 'system':
            # The CLI's structured completion record, and on current
            # CLIs the ONLY one: stream-json never echoes the
            # ``<task-notification>`` message it feeds the model (zero of
            # them across whole CI runs), so an entry held until that
            # message arrives is held forever. Every turn that launched a
            # subagent then read as "still running" at its result, burnt
            # all five hold re-drives, and shipped with the open-work
            # banner and the last re-drive's one-liner ("Done.") as its
            # card. A finished
            # task is not running: release it here. If the CLI still runs
            # a turn to deliver the notice, that turn's result is just a
            # later card (last-wins, see claude_backend_turns).
            if event.get('subtype') == 'task_notification' and (
                event.get('status') != 'running'
            ):
                self._release_async(
                    {event.get('task_id'), event.get('tool_use_id')}
                    - {None, ''}
                )
            return
        blocks = event.get('message', {}).get('content', [])
        if isinstance(blocks, str):
            blocks = [{'type': 'text', 'text': blocks}]
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_result':
                raw = block.get('content')
                if isinstance(raw, list):
                    text = ' '.join(
                        b.get('text', '')
                        for b in raw
                        if isinstance(b, dict) and b.get('type') == 'text'
                    )
                else:
                    text = str(raw or '')
                # Background shell command (Bash/PowerShell) — a THIRD
                # kind of async work, launched by ANY tool_result (not
                # just Agent/Task spawns), so this is OUTSIDE the
                # _agent_spawn_ids gate. Keyed by its backgroundTaskId
                # (== the id in its later <task-notification>).
                done = {
                    m.group(1)
                    for rx in (_TASK_OUTPUT_DONE_RE, _TASK_NOT_RUNNING_RE)
                    for m in rx.finditer(text)
                }
                self._release_async(done)
                bg = _BG_LAUNCH_RE.search(text)
                if bg:
                    self._async_agents[bg.group(1)] = f'shell {bg.group(1)}'
                    self._had_async_spawns = True
                    # New work = a new wait episode: the Stop gate may
                    # teach the park rule once for it.
                    self._stop_refused_episode = False
                # Async subagent launch ack (Agent/Task spawns only).
                tid = block.get('tool_use_id')
                if tid in self._agent_spawn_ids and 'Async agent launched' in (
                    text
                ):
                    m = re.search(r'agentId:\s*([A-Za-z0-9_-]+)', text)
                    self._async_agents[tid] = m.group(1) if m else ''
                    # Selects the longer linger tier for this whole
                    # process: late notifications and NESTED subagent
                    # spawns are invisible to this tracker, so a
                    # process that used async work at all gets the
                    # grace window. See claude_backend_turns.
                    self._had_async_spawns = True
            elif block.get('type') == 'text':
                text = block.get('text', '')
                if '<task-notification' not in text:
                    continue
                # Both id shapes: attribute form (subagent notifications,
                # ``task-id="…"``) and element form (background-shell
                # notifications, ``<task-id>…</task-id>``).
                ids = set(
                    re.findall(
                        r'(?:task-id|tool-use-id|agent-id)'
                        r'="([^"]+)"',
                        text,
                    )
                )
                ids |= set(
                    re.findall(
                        r'<(?:task-id|tool-use-id|agent-id)>([^<]+)</',
                        text,
                    )
                )
                if not self._release_async(ids):
                    # Unattributable notification — assume it was ours
                    # rather than block the turn forever.
                    self._async_agents.clear()

    def _release_async(self, ids: set[str]) -> bool:
        """Drop tracked async work named by any of ``ids`` (its
        tool_use id or its agent/task id); True if any matched."""
        matched = [
            k
            for k, v in self._async_agents.items()
            if k in ids or (v and v in ids)
        ]
        for k in matched:
            del self._async_agents[k]
        if matched and not self._async_agents:
            # Episode over: nothing pending — the next wait episode's
            # Stop may be refused once again.
            self._stop_refused_episode = False
        return bool(matched)

    # ── Stop-hook deny chain ────────────────────────────────────────
    # Called in order by the STOP_CALLBACK handler in
    # claude_backend_hooks; first deny wins.

    async def _deny_stop_if_async_agents_running(self, request_id) -> bool:
        """Deny Stop while background subagents launched this turn are
        still running; return True if denied.

        ONE refusal per wait EPISODE, not per wake: the refusal exists
        to teach the rule once ("you may park; the work's notice or
        the heartbeat will wake you"), and a heartbeat wake is part of
        the same episode, not a new one — refusing again after every
        heartbeat forced the agent into an extra reply per wake
        (measured live: one third of a parked Qwen run's calls were
        stop-refusal echoes). ``_stop_refused_episode`` is set by the
        first denial and cleared when the pending set empties (episode
        over) or new work is launched (new episode).

        Bounded like every turn hold: past the re-drive
        budget the hook stands down so a lost completion notification
        can never wedge the turn (the result then ships banner-marked
        by the stream path). ``_hold_exhausted`` is that bound
        — attempts AND wall clock, one predicate shared with the result
        branch and the quiescence watchdog.
        """
        if self._hold_exhausted():
            return False
        deny = self._async_agents_pending_reason()
        if not deny:
            return False
        if getattr(self, '_stop_refused_episode', False):
            return False  # already taught this episode; let it park
        self._stop_refused_episode = True
        logger.info(
            'Stop denied %s — %d async subagent(s) still running',
            self.task_id[:8],
            len(self._async_agents),
        )
        await self._send_hook_response(
            request_id, {'decision': 'block', 'reason': deny}
        )
        return True
