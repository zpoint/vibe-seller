"""Subagent lifecycle tracking + Stop-gate deny helpers for AgentSession.

Mixed into AgentSession via multiple inheritance (sibling of
``_HookMixin`` / ``_StreamMixin``). Methods here reference attributes
initialised by ``_init_subagent_state`` (called from
``AgentSession.__init__``) and call methods defined on the other
mixins (``_send_hook_response``).

Two structural rules live here:

- **A turn cannot end under running async work it launched.** What is
  running is what the CLI's own live list says
  (``system``/``background_tasks_changed``: shells, Monitor watches,
  subagents, workflows, whatever tool comes next); launch acks are read
  as well, for CLIs that send no list. The CLI
  emits its ``result`` as soon as the MAIN agent stops, while that work
  keeps running: async **subagents** (Agent tool)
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
import json
import logging
import re
import time

from app.ai.background_wait import (
    WAIT_FOR_BACKGROUND,
    bash_timeout_deny,
    foreground_wait_deny,
)
from app.ai.claude_backend_utils import BREAKER_LOOP_REASON
from app.database import async_session
from app.models.task import Task

logger = logging.getLogger(__name__)

# A background shell command's launch ack, emitted by BashTool AND
# PowerShellTool (identical phrasings) when a command is auto-backgrounded
# past the blocking budget or run with run_in_background. The captured id
# is the CLI's backgroundTaskId. Deliberately anchored on the
# background-start words plus an ID slot so the TaskOutput/TaskStop
# "No task found with ID" / "is not running" messages never re-track a
# task the agent is only reading/stopping. ``python x.py`` etc. background
# through Bash, so this covers them too. Two ID shapes exist across CLI
# versions: ``with ID: <id>`` and ``(ID: <id>)`` — the latter carries
# auto-backgrounding (timeout / backgrounded-for-message / after running).
_BG_LAUNCH_RE = re.compile(
    r'(?:moved to the background|backgrounded by user|running in '
    r'background)\s*(?:with\s+ID:|\(ID:)\s*([A-Za-z0-9_-]+)'
)
#: Opens the caveat on a run that ended over work still running.
UNFINISHED_WORK_MARK = '后台任务未完成 / Not finished:'
# Terminal task states the CLI reports (``task_notification.status`` or
# ``task_updated.patch.status``). ``running`` and other in-flight states
# are not terminal.
_TASK_TERMINAL_STATES = frozenset({
    'completed',
    'failed',
    'killed',
    'cancelled',
    'canceled',
    'stopped',
    'error',
})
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
# The CLI's registry answer when the agent stops/queries a task the CLI
# no longer tracks: "No task found with ID: <id>" / "No background
# command with ID <id>". Not running is not running — release it.
_TASK_NOT_FOUND_RE = re.compile(
    r'(?:No task found|No background command)\s+with ID:?\s*'
    r'([A-Za-z0-9_-]+)'
)


class _SubagentMixin:
    """Async-subagent tracking + the Stop-hook deny chain."""

    def _init_subagent_state(self):
        """Per-session stream signals; see the module docstring.

        ``_agent_spawn_ids`` are the
        Agent/task tool_use ids spawned by the main agent;
        ``_async_agents`` the subset confirmed ASYNC (launch ack) with
        no completion record yet; ``_async_added_at`` when each entry
        was tracked (so a live-task snapshot only judges entries it
        postdates).
        """
        self._agent_spawn_ids: set[str] = set()
        self._async_agents: dict[str, str] = {}
        # One teaching of the wait rule per wait episode (Stop refusal
        # or the refusal of a wait inside the turn, whichever first).
        self._wait_taught_episode: bool = False
        self._async_added_at: dict[str, float] = {}
        # The CLI's own live background-task snapshot (latest
        # ``system``/``background_tasks_changed``): task ids still
        # running, plus agents waiting on their own background work.
        # None until the CLI reports one (older CLIs never do).
        self._live_background_ids: set[str] | None = None
        self._live_background_at: float = 0.0
        self._live_descriptions: dict[str, str] = {}
        # Live work the park bound gave up on (never held again), and
        # the note that says so on everything the run ships.
        self._abandoned_ids: set[str] = set()
        self._unfinished_note: str | None = None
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

    def _foreground_wait_deny(self, tool_input: dict) -> tuple | None:
        """Refuse a wait inside the turn once per wait episode.

        Shares the episode's one teaching with the Stop refusal: the
        rule both give is the same ("ending your turn is the wait"),
        so whichever comes first teaches it and the other stands down.
        See ``background_wait.foreground_wait_deny``.
        """
        if getattr(self, '_wait_taught_episode', False):
            return None
        deny = foreground_wait_deny(tool_input, self._async_agents)
        if deny is not None:
            self._wait_taught_episode = True
        return deny

    def _tool_loop_breaker_action(
        self, tool_name: str, tool_input: dict
    ) -> tuple[str, str | None]:
        """What a proven identical-call loop gets: ``(action, reason)``,
        action ``'teach'``, ``'park'`` or ``'kill'``.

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
        work pending:

        - the FIRST firing teaches — a deny with the wait rule;
        - every LATER firing ends the turn for the agent and parks it on
          the work (``_park_looping_turn``): the same park a session
          that ends its own turn gets, woken by the completion notice
          or the system check-in. Observed on glm-5.3-flash: the agent
          wrote "I must end my turn now" forty times and polled again
          each time, until the kill took a healthy job down five
          seconds before it finished; parked once, it woke and looped
          again, so a resumed loop is parked again, never killed. The
          loop stays bounded: each burst costs one loop window of
          calls before the next park, and the whole wait ends at the
          park bound (``VIBE_PARKED_WORK_MAX_S``) or the user's stop.

        With nothing pending, the first firing kills, as ever. The
        teaching is once per TASK, not per call shape:
        shape hopping must not buy a fresh "once" (observed: 9bf45a21's
        job_error, four teachings before the kill)."""
        if not getattr(self, '_async_agents', None):
            return 'kill', None
        if not getattr(self, '_loop_taught_task', False):
            self._loop_taught_task = True
            return 'teach', (
                'Your background work is still running, and an answer '
                'that has not changed does not mean it is stuck — its '
                'progress can be slower than your checks. End your turn '
                'to wait: the completion notice, or a system check-in, '
                'brings you back. Continued rapid checks will end this '
                'turn for you.'
            )
        parks = getattr(self, '_loop_parks', 0)
        self._loop_parks = parks + 1
        again = ' again' if parks else ''
        return 'park', (
            'Stopped: the same check, the same answer, again. The system '
            f'is pausing this turn{again} so you wait without spending '
            "calls — the interruption that follows is the system's, not "
            "the user's. Your background work keeps running; its "
            'completion notice, or the next system check-in, wakes you.'
        )

    async def _answer_tool_loop(
        self, tool_name: str, tool_input: dict, deny
    ) -> None:
        """Answer a proven identical-call loop on either hook surface.

        ``deny(reason)`` sends a PreToolUse denial through the channel
        the surface speaks — the hook-callback response or the
        CanUseTool control response; the reason text is the surface's
        only difference."""
        action, reason = self._tool_loop_breaker_action(tool_name, tool_input)
        if action == 'teach':
            logger.warning(
                'Circuit breaker: agent %s looped (%s) with'
                ' background work running — teaching once',
                self.task_id[:8],
                tool_name,
            )
            await deny(reason)
            return
        if action == 'park':
            logger.warning(
                'Circuit breaker: agent %s looped (%s) again with'
                ' background work running — ending the turn and parking',
                self.task_id[:8],
                tool_name,
            )
            await deny(reason)
            await self._park_looping_turn()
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

    async def _park_looping_turn(self) -> None:
        """End the looping turn and let it park on its open work.

        The SDK interrupt ends the CLI's turn without touching its
        background tasks (verified on the pinned CLI: the interrupted
        turn closes with ``error_during_execution`` and the background
        job runs on; its completion notice then starts a new turn on its
        own). ``_interrupted_for_park`` tells the result path that this
        one interrupted result is the system's turn end, not the
        agent's failure: it parks through the SAME branch a session that
        ends its own turn takes (``_handle_result_event``) — one park
        mechanism, one owner (the quiescence watchdog), one bound
        (``VIBE_PARKED_WORK_MAX_S``). The loop window is cleared so a
        resumed loop is judged on fresh evidence.
        """
        self._recent_tool_calls.clear()
        # The loop teaching already gave the wait rule: the Stop gate
        # must not refuse the turn end the system itself asks for.
        self._wait_taught_episode = True
        self._interrupted_for_park = True
        await self._send_interrupt()

    def _track_async_agents(self, event: dict):
        """Maintain the set of still-running ASYNC work (subagents +
        background shell commands), anchored on the CLI's own task
        records — never on a single notice shape.

        Launch ack (``user`` tool_result): a background-shell launch
        ("…background… with ID: <id>" / "…(ID: <id>)") or a structured
        ``tool_use_result.backgroundTaskId``, and an Agent/Task spawn
        whose text starts "Async agent launched successfully".

        Completion — ANY proof the CLI reports the task terminal:
        - ``system``/``task_notification`` with a terminal status;
        - ``system``/``task_updated`` whose ``patch.status`` is terminal
          (the ONLY record some CLI versions emit for a background task
          that finishes while a foreground tool call is in flight);
        - the CLI's own TaskOutput / TaskStop / "No task found with ID"
          tool_result (text or JSON body or structured result);
        - a ``<task-notification …>`` user message (attribute OR element
          id form). One with no recognisable ids clears the set (fail
          open on a format change); one naming only OTHER tasks leaves
          this turn's work alone.

        ``system``/``background_tasks_changed`` snapshots the CLI's live
        task list; ``_release_inactive_async`` uses the latest snapshot
        to release entries it postdates that are no longer listed.
        """
        if event.get('type') == 'system':
            self._track_system_task_record(event)
        else:
            self._track_user_async_record(event)

    def _track_async(self, key: str, label: str):
        """One tracked async entry, stamped for snapshot freshness."""
        if not self._async_agents:
            # Nothing was pending: this launch starts a new wait
            # episode, which may be taught the wait rule once. Work
            # launched while a wait is already running joins THAT
            # episode — re-teaching it spent a refusal and a model call
            # on a rule the agent was already given (observed: a
            # foreground sleep the CLI auto-backgrounded, then a timer
            # of the agent's own, each re-armed the Stop refusal).
            self._wait_taught_episode = False
        # One piece of work, one entry: a subagent's launch ack keys
        # by tool_use id what the live list already keyed by agent id.
        if label != key:
            self._async_agents.pop(label, None)
        self._async_agents[key] = label
        self._async_added_at[key] = time.monotonic()
        # Selects the longer linger tier for this whole process: late
        # notifications and NESTED subagent spawns are invisible to
        # this tracker, so a process that used async work at all gets
        # the grace window. See claude_backend_turns.
        self._had_async_spawns = True

    def _track_system_task_record(self, event: dict):
        """Handle the CLI's structured task lifecycle events."""
        subtype = event.get('subtype')
        if subtype == 'task_notification':
            if event.get('status') != 'running':
                self._release_async(
                    {event.get('task_id'), event.get('tool_use_id')}
                    - {None, ''}
                )
            return
        if subtype == 'task_updated':
            patch = event.get('patch') or {}
            if patch.get('status') in _TASK_TERMINAL_STATES:
                self._release_async(
                    {event.get('task_id'), event.get('tool_use_id')}
                    - {None, ''}
                )
            return
        if subtype == 'background_tasks_changed':
            live = {
                t.get('task_id')
                for t in (event.get('tasks') or [])
                if isinstance(t, dict) and t.get('task_id')
            }
            live |= {i for i in (event.get('waiting_task_ids') or []) if i}
            self._live_background_ids = live
            self._live_background_at = time.monotonic()
            self._hold_listed_work(event.get('tasks') or [])

    def _hold_listed_work(self, tasks: list):
        """Track every live task the CLI lists, whatever launched it.

        The list is the CLI's own answer to "what is still running"; a
        tool whose launch ack nobody parses (Monitor) is otherwise
        invisible, and the run ends on top of it. ``ambient``
        (housekeeping) and ``off_host`` (runs outside this process)
        entries are the ones the CLI says not to stay up for.
        """
        for t in tasks:
            if not isinstance(t, dict) or not t.get('task_id'):
                continue
            if t.get('ambient') or t.get('off_host'):
                continue
            tid = t['task_id']
            self._live_descriptions[tid] = t.get('description') or tid
            if tid in self._abandoned_ids or tid in self._async_agents:
                continue
            if tid not in self._async_agents.values():
                self._track_async(tid, tid)

    async def _release_at_park_bound(self) -> list[str]:
        """Stop holding the run for tracked work; returns the ids.

        Work the CLI no longer vouches for may simply have lost its
        completion record. Work it still LISTS is alive, and ending the
        run stops it — so each listed task gets a ``stop_task`` control
        request BEFORE the caller closes stdin (closing alone leaves a
        ``run_in_background`` shell running past the post-close wait
        ceiling, until the post-close kill), and that is recorded on
        the task and on the result card: a run never reads as
        finished, or as still watching, over a watcher it killed.
        """
        live = self._live_background_ids or set()
        running = [
            (k, v)
            for k, v in self._async_agents.items()
            if k in live or v in live
        ]
        stop_ids: list[str] = []
        for k, v in running:
            tid = k if k in live else v
            if tid and tid not in stop_ids:
                stop_ids.append(tid)
        ids = sorted(self._async_agents)
        self._release_async(set(ids))
        if not running:
            return ids
        self._abandoned_ids |= {i for pair in running for i in pair}
        for tid in stop_ids:
            sent = await self._send_stop_task(tid)
            logger.info(
                'Parked %s: stop_task for %s %s',
                self.task_id[:8],
                tid,
                'sent' if sent else 'not delivered',
            )
        names = ', '.join(
            self._live_descriptions.get(v)
            or self._live_descriptions.get(k)
            or v
            or k
            for k, v in running
        )
        self._unfinished_note = (
            f'{UNFINISHED_WORK_MARK} 本次运行结束时后台任务仍在运行，已被'
            '停止，之后不会再有人盯着，也不会再发通知。 / Background work '
            f'was still running when this run ended ({names}). It has been '
            'stopped: nothing is watching any more, and no later update '
            'will come.'
        )
        await self._record_unfinished(self._unfinished_note)
        return ids

    async def _record_unfinished(self, note: str):
        """The note as a caveat on the row, so every deliverable the
        run resolves to carries it (:mod:`app.task_outcome`)."""
        async with async_session() as db:
            task = await db.get(Task, self.task_id)
            if not task or not self._owns_run(task):
                return
            gaps = [
                g
                for g in json.loads(task.review_gaps or '[]')
                if not g.startswith(UNFINISHED_WORK_MARK)
            ]
            task.review_gaps = json.dumps([*gaps, note], ensure_ascii=False)
            await db.commit()

    @staticmethod
    def _tool_result_text(raw) -> str:
        if isinstance(raw, list):
            return ' '.join(
                b.get('text', '')
                for b in raw
                if isinstance(b, dict) and b.get('type') == 'text'
            )
        return str(raw or '')

    def _track_tool_result(self, block: dict, event: dict):
        """One tool_result: release terminal records, track launches."""
        text = self._tool_result_text(block.get('content'))
        result = event.get('tool_use_result')
        if isinstance(result, dict):
            # TaskStop's success payload carries the stopped task id (no
            # status field): the task is no longer running.
            stopped = str(result.get('message') or '')
            status = result.get('status')
            if result.get('task_id') and (
                'Successfully stopped' in stopped
                or status in _TASK_TERMINAL_STATES
            ):
                self._release_async({result['task_id']})
        done = {
            m.group(1)
            for rx in (
                _TASK_OUTPUT_DONE_RE,
                _TASK_NOT_RUNNING_RE,
                _TASK_NOT_FOUND_RE,
            )
            for m in rx.finditer(text)
        }
        # TaskStop success arrives as a JSON object in the result body
        # too; the structured field above covers newer CLIs, the JSON
        # body older ones.
        stripped = text.strip()
        if stripped.startswith('{') and '"task_id"' in stripped:
            try:
                body = json.loads(stripped)
            except (ValueError, TypeError):
                body = {}
            if isinstance(body, dict):
                msg = str(body.get('message') or '')
                if body.get('task_id') and (
                    'Successfully stopped' in msg
                    or body.get('status') in _TASK_TERMINAL_STATES
                ):
                    done.add(str(body['task_id']))
        if done:
            self._release_async(done)
        # Background shell command — any tool_result can carry the ack.
        bg_id = None
        if isinstance(result, dict):
            raw_id = result.get('backgroundTaskId')
            if isinstance(raw_id, str) and raw_id:
                bg_id = raw_id
        if bg_id is None:
            bg = _BG_LAUNCH_RE.search(text)
            if bg:
                bg_id = bg.group(1)
        if bg_id:
            self._track_async(bg_id, f'shell {bg_id}')
        # Async subagent launch ack (Agent/Task spawns only).
        tid = block.get('tool_use_id')
        if tid in self._agent_spawn_ids and 'Async agent launched' in (text):
            m = re.search(r'agentId:\s*([A-Za-z0-9_-]+)', text)
            self._track_async(tid, m.group(1) if m else '')

    def _track_user_async_record(self, event: dict):
        blocks = event.get('message', {}).get('content', [])
        if isinstance(blocks, str):
            blocks = [{'type': 'text', 'text': blocks}]
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get('type') == 'tool_result':
                self._track_tool_result(block, event)
            elif block.get('type') == 'text':
                self._track_notification_text(block.get('text', ''))

    def _track_notification_text(self, text: str):
        if '<task-notification' not in text:
            return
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
        if ids:
            # Names specific tasks: release exactly those. A notice for
            # some other task (a Monitor, a nested job) must not drop
            # this turn's tracked work.
            self._release_async(ids)
            return
        # Unattributable notification — assume it was ours rather than
        # block the turn forever (fail open on a format change).
        self._async_agents.clear()
        self._async_added_at.clear()
        self._note_async_work_drained()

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
            self._async_added_at.pop(k, None)
        if matched and not self._async_agents:
            # Episode over: nothing pending — the next wait episode
            # may be taught once again.
            self._wait_taught_episode = False
            self._note_async_work_drained()
        return bool(matched)

    def _note_async_work_drained(self):
        """Remember when tracked work dropped to empty during a park."""
        if (
            getattr(self, '_parked_with_open_work', False)
            and not self._async_agents
            and getattr(self, '_work_released_at', None) is None
        ):
            self._work_released_at = time.monotonic()

    def _release_inactive_async(self) -> list[str]:
        """Release entries the CLI's latest live-task snapshot shows ended.

        Only entries the snapshot postdates are judged — a snapshot from
        before a launch says nothing about it. Entries are matched by
        their tracking key and their label value (subagents carry their
        agentId as the value; the snapshot names agents by that id).
        """
        live = getattr(self, '_live_background_ids', None)
        if live is None or not self._async_agents:
            return []
        snap_at = getattr(self, '_live_background_at', 0.0)
        dead = [
            k
            for k, v in self._async_agents.items()
            if snap_at > self._async_added_at.get(k, 0.0)
            and k not in live
            and not (v and v in live)
        ]
        for k in dead:
            self._release_async({k})
        return dead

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
        stop-refusal echoes). ``_wait_taught_episode`` is set by the
        first teaching of the episode — this refusal, or the refusal of
        a wait inside the turn (``_foreground_wait_deny``) — and cleared
        when the pending set empties (episode over) or work is launched
        while nothing was pending (new episode).

        Bounded like every turn hold: past the re-drive
        budget the hook stands down so a lost completion notification
        can never wedge the turn (the result then ships banner-marked
        by the stream path). ``_hold_exhausted`` is that bound
        — attempts AND wall clock, one predicate shared with the result
        branch and the quiescence watchdog.
        """
        if self._hold_exhausted():
            return False
        self._release_inactive_async()
        deny = self._async_agents_pending_reason()
        if not deny:
            return False
        if getattr(self, '_wait_taught_episode', False):
            return False  # already taught this episode; let it park
        self._wait_taught_episode = True
        logger.info(
            'Stop denied %s — %d async subagent(s) still running',
            self.task_id[:8],
            len(self._async_agents),
        )
        await self._send_hook_response(
            request_id, {'decision': 'block', 'reason': deny}
        )
        return True
