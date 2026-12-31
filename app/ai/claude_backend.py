"""Claude Code CLI backend for AI agent.

Spawns `claude` as a subprocess with bidirectional stream-json protocol:
  -p --print                   (non-interactive / headless mode)
  --input-format stream-json   (send prompts via stdin as JSON)
  --output-format stream-json  (structured streaming output on stdout)
  --permission-mode plan|bypassPermissions (native plan mode or full access)
  --permission-prompt-tool stdio (control protocol for hooks)
  --add-dir ~/.vibe-seller     (workspace with skills + knowledge)
  --append-system-prompt-file  (injects store context, by file)

Native plan mode flow:
  1. Agent starts with --permission-mode plan (read-only tools)
  2. SDK initialize message configures PreToolUse hooks
  3. Agent calls ExitPlanMode → HookCallback → CanUseTool
  4. Backend captures plan, optionally waits for user approval
  5. Approve with updatedPermissions: SetMode → bypassPermissions
  6. Agent continues executing in same session with full access
"""

import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import sys
import time
import uuid

from app.ai.agent_proxy import (
    apply_model_path,
    launch_settings,
)
from app.ai.claude_backend_hooks import _HookMixin
from app.ai.claude_backend_mcp import _McpSdkMixin
from app.ai.claude_backend_persist import _PersistMixin
from app.ai.claude_backend_stream import _StreamMixin
from app.ai.claude_backend_subagents import _SubagentMixin
from app.ai.claude_backend_turns import _TurnLifecycleMixin
from app.ai.claude_backend_utils import (
    AGENT_DEBUG,
    DRAIN_TIMEOUT,
    INTERRUPT_TIMEOUT,
    SIGNAL_TIMEOUT,
    apply_agent_venv_path as apply_agent_venv_path,  # re-export
    permission_mode_for_agent,
    resolve_claude_binary,
    task_mcp_flags,
)
from app.ai.claude_isolation import (
    isolation_settings,
    setting_sources_flags,
    uses_user_settings,
)
from app.ai.compaction import build_history_prompt, dump_history_file
from app.ai.launch_artifacts import build_launch_artifacts
from app.ai.model_pricing import ModelPrice, price_for, provider_for_preset
from app.ai.profiles import (
    DEFAULT_PROFILE_ID,
    ProfileManager,
    preset_id_for_env,
)
from app.ai.usage_meter import UsageMeter
from app.browser.bh_daemons import LEGACY_DAEMON_PATTERN, kill_bh_daemons
from app.browser.daemon_reaper import task_prefix_for_bu_name
from app.browser.downloads import store_downloads_dir
from app.browser.process_utils import kill_with_escalation, taskkill_tree
from app.custom_mcp import load_launch_servers
from app.env_options import Options
from app.platform import IS_WINDOWS, find_processes_by_pattern
from app.task_reaper import arm_agent_job, win_spawn_creationflags
from app.workspace.manager import (
    VIBE_SELLER_DIR,
    workspace_manager,
)

logger = logging.getLogger(__name__)


class SessionLaunchCancelled(Exception):
    """A stop arrived before the agent process was spawned."""


class AgentSession(
    _HookMixin,
    _StreamMixin,
    _PersistMixin,
    _SubagentMixin,
    _TurnLifecycleMixin,
    _McpSdkMixin,
):
    """Manages a single claude -p subprocess for a task."""

    def __init__(
        self,
        task_id: str,
        prompt: str,
        store_slug: str | None = None,
        system_prompt_extra: str = '',
        mode: str = 'execute',
        profile_id: str = DEFAULT_PROFILE_ID,
        message_history: list[dict] | None = None,
        no_store: bool = False,
        auto_approve_plan: bool = False,
        task_dir: Path | None = None,
        persist_prompt: bool = True,
    ):
        self.task_id = task_id
        self.prompt = prompt
        self.store_slug = store_slug
        self.system_prompt_extra = system_prompt_extra
        self.mode = mode  # "execute" or "plan_then_execute"
        self.profile_id = profile_id
        self.message_history = message_history or []
        self.no_store = no_store
        self.auto_approve_plan = auto_approve_plan
        self.task_dir = task_dir
        # False for follow-up spawns/retries: the conversation router
        # already persisted the user's message, and persisting it again
        # in start() duplicated every follow-up message (fresh-session
        # and dead-session-resume paths).
        self.persist_prompt = persist_prompt
        # Set by the backend at launch (``_bind_run_liveness``): a
        # predicate on the task row allowing persistence only while this
        # session still owns the run, and the launch-cancel event a stop
        # sets so a pre-spawn start() aborts instead of spawning.
        self.persist_guard = None
        self.launch_cancel: asyncio.Event | None = None
        self._expected_retry: int = 0
        self.resume_session_id: str | None = None
        # Live usage meter: models.dev provider for this launch's
        # profile (set in start() once the env is resolved).
        self._usage_provider: str | None = None
        self._usage_meter = UsageMeter(self._price_of)
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self._result_text = ''
        self._last_result_event = ''  # plan-skip fallback
        self._agent_success = False  # CLI reported success
        self._is_error_result = False
        self._error_category: str | None = None
        self.session_id: str | None = None
        # Plan approval state (native plan mode)
        self._plan_approval_event: asyncio.Event = asyncio.Event()
        self._plan_approved: bool = False
        self._plan_saved: bool = False
        # Session-lifecycle events. `done` is an idempotent
        # end-of-session signal — typically set from `_stream_output`'s
        # `finally` (normal, cancelled, or error path), with a
        # defensive fallback set in `stop()` for the corner case where
        # `start()` died before the reader was spawned. `asyncio.Event`
        # sets are idempotent, so repeat sets are harmless; waiters
        # observe the first. Callers should await it instead of
        # polling `running` / `is_running`.
        # `plan_saved_event` fires when `_save_design_plan` commits a
        # plan; interactive plan-mode waiters use it to hand ownership
        # to `execute_planned_task` while the session stays alive
        # waiting for user approval. Cleared on approve/reject so it
        # doesn't short-circuit a subsequent wait after the caller
        # resumes execution.
        self.done: asyncio.Event = asyncio.Event()
        self.plan_saved_event: asyncio.Event = asyncio.Event()
        self._executing: bool = mode in ('execute', 'auto')
        # Every assistant text emitted during the exec phase, in
        # order. Used by the Stop-hook handler to capture multi-
        # message output — e.g. an agent that writes the full report
        # then a brief "Done." closing would otherwise lose the body,
        # because the SDK's Stop-hook payload exposes only the literal
        # last message. Reset by each session.start().
        self._exec_phase_text_parts: list[str] = []
        self._last_assistant_text = ''  # see _handle_event, planning result
        # Control protocol state for AskUserQuestion
        self._pending_questions: dict[
            str, dict
        ] = {}  # request_id -> control_request
        self._answer_events: dict[
            str, asyncio.Event
        ] = {}  # request_id -> event
        self._answers: dict[str, dict] = {}  # request_id -> answers dict
        # Snapshot of pending questions at teardown, read by the task
        # runner after the subprocess exits. Survives past the hook
        # handler's `.pop()` on each request so an agent that exits
        # mid-AskUserQuestion can be parked in WAITING instead of
        # failing silently.
        self._last_pending_questions: dict[str, dict] = {}
        self._question_park = None  # question_wait.QuestionPark, on timeout
        # True once a plan waiting for review timed out and this session
        # is stopping to free its slot (the task stays PLANNED).
        self._plan_park = False
        # Whether the agent produced any tool_use block at all.
        # Used by task_runner to detect text-only exits (agent
        # wrote questions as prose instead of calling
        # AskUserQuestion).
        self._had_tool_use: bool = False
        self._asked_user_question: bool = False  # see task_status_reconcile
        self._tool_use_since_answer: bool = False
        self._status_reconciled: bool = False
        self._stopping: bool = False
        # True once the TURN TERMINATOR has fired — the quiescence
        # watchdog / legacy result-close / plan-skip close / stop()
        # closed stdin (or stdout hit EOF). ``running`` then reports
        # "not input-capable" so follow-ups route to a fresh
        # ``--resume`` session instead of a dying pipe; delivery is
        # additionally confirmed per-write via ``_send_stdin``'s
        # return value.
        self._input_closed: bool = False
        # Circuit breaker: rolling window of recent tool calls
        # ({id, sig, result}); answers are filled in from the stream by
        # claude_backend_subagents._note_tool_results. A loop is the
        # call AND its result — see claude_backend_utils.check_tool_loop.
        self._recent_tool_calls: list[dict] = []
        # Review-authorship + async-subagent stream signals — see
        # claude_backend_subagents._init_subagent_state.
        self._init_subagent_state()
        # Turn lifecycle (quiescence watchdog) state — see
        # claude_backend_turns._init_turn_state.
        self._init_turn_state()
        # PreToolUse-hook state. See app.ai.bash_safety and
        # app.ai.claude_backend_utils.check_skill_prereqs.
        self._loaded_skills: set[str] = set()
        self._catalog_read: bool = False
        # Serialize message persistence so seq + created_at stay in order
        self._emit_lock: asyncio.Lock = asyncio.Lock()

    async def _cleanup_browser_daemons(self):
        """Kill browser-harness daemons spawned for this task.

        They are found by pid file: ``BU_NAME`` carries the task's 8-char
        id (``bu-{slug}-{id8}[-w<N>].pid`` / ``bu-web-{id8}.pid``).
        Legacy 0.12 daemons (kept for one upgrade cycle) are found by
        argv: full UUID in ``--cdp-url`` (Ziniao) or the 8-char prefix in
        ``--session`` (Chrome). The 8-char prefix has ~1/4 billion
        collision chance per pair — accepted for best-effort cleanup.

        All psutil-based, so it works on every platform.
        """
        if not self.task_id:
            return
        tid8 = self.task_id[:8]
        try:
            # By pid file: this task's sessions, --worker slots included.
            await kill_bh_daemons(
                lambda name: task_prefix_for_bu_name(name) == tid8
            )
            # Legacy 0.12: match by argv.
            daemons = await find_processes_by_pattern(LEGACY_DAEMON_PATTERN)
            pids: set[int] = set()
            for pid, cmdline in daemons.items():
                if self.task_id in cmdline:
                    pids.add(pid)
                elif '--session' in cmdline and f'-{tid8}' in cmdline:
                    pids.add(pid)
            for pid in pids:
                await kill_with_escalation(pid)
            if pids:
                logger.info(
                    '[%s] Cleaned up %d legacy browser-use daemon(s): %s',
                    self.task_id[:8],
                    len(pids),
                    sorted(pids),
                )
        except Exception:
            pass  # Best-effort cleanup

    def _check_launch_cancel(self) -> None:
        if self.launch_cancel is not None and self.launch_cancel.is_set():
            raise SessionLaunchCancelled()

    async def start(self):
        """Spawn claude and send init messages via stdin."""
        self._check_launch_cancel()
        # Note: Per-task daemon cleanup happens in stop(), not here.
        # This avoids a race where a retry could kill its own new daemon.
        # Orphan cleanup is handled by the periodic reaper (daemon_reaper.py).

        # Ensure workspace and venv exist
        await workspace_manager.ensure_init()

        # Permission mode depends on agent mode — see
        # `permission_mode_for_agent` for the mapping. Extracted as a
        # pure helper so a unit test pins the rule (a regression on
        # this line leaves plan-only Tasks unable to call ExitPlanMode).
        perm_mode = permission_mode_for_agent(self.mode)

        mock_cli = Options.MOCK_CLI.get()
        ws_dir = self.task_dir or VIBE_SELLER_DIR
        if mock_cli:
            # Test mode: use mock CLI script instead of real claude.
            # Resolve to absolute path since cwd may differ.
            mock_cli_abs = os.path.abspath(mock_cli)
            cmd = [
                sys.executable,
                mock_cli_abs,
                f'--mode={self.mode}',
                # The mock refuses what the real CLI refuses in this mode.
                '--permission-mode',
                perm_mode,
            ]
            # The mock also gets the real vibe-seller MCP registration
            # (mock_cli.py's [[MOCK_SPAWN_SUBTASKS]] spawns it).
            await self._register_vibe_seller_mcp(ws_dir)
            cmd.extend(['--mcp-config', str(ws_dir / '.mcp.json')])
        else:
            cmd = [
                resolve_claude_binary(),
                '-p',
                '--output-format',
                'stream-json',
                '--input-format',
                'stream-json',
                '--verbose',
                '--permission-mode',
                perm_mode,
                '--permission-prompt-tool',
                'stdio',
            ]

        if not mock_cli:
            # Model is set via ANTHROPIC_MODEL in the subprocess env
            # (built from the profile).  Do NOT pass --model from
            # os.environ — that would use the server's default and
            # ignore per-profile model overrides.

            # Resume previous session if available
            if self.resume_session_id:
                cmd.extend(['--resume', self.resume_session_id])

            # Add workspace directory if it exists
            if ws_dir.exists():
                cmd.extend(['--add-dir', str(ws_dir)])

            # Block global playwright MCP, and scheduling tools: a headless
            # task agent exits, so a wakeup or cron it sets never fires.
            cmd.extend([
                '--disallowedTools',
                'mcp__playwright__*,mcp__browser-use__*,'
                'ScheduleWakeup,CronCreate,CronDelete,CronList',
            ])

            # Register vibe-seller MCP server (must run before the
            # mcp_json check so the file exists in the task dir).
            await self._register_vibe_seller_mcp(ws_dir)

            # The machine user's own Claude Code setup stays out of a
            # non-default profile's session (app.ai.claude_isolation).
            cmd.extend(setting_sources_flags(self.profile_id))

            # Build system prompt (assembled by build_system_extra)
            system_prompt = self.system_prompt_extra or ''
            if AGENT_DEBUG:
                logger.info(
                    'AGENT_DEBUG [%s] system_prompt (%d chars):\n%s',
                    self.task_id[:8],
                    len(system_prompt),
                    system_prompt[:5000],
                )
                logger.info(
                    'AGENT_DEBUG [%s] user_prompt:\n%s',
                    self.task_id[:8],
                    self.prompt[:2000],
                )

        env = ProfileManager.get_env_for_profile(self.profile_id)
        self._usage_provider = provider_for_preset(preset_id_for_env(env))
        user_settings = uses_user_settings(self.profile_id)
        load_global_mcp = ProfileManager.get_load_global_mcp(self.profile_id)
        # ONE --settings file per launch. It always carries the
        # backend-owned settings (the CLI's auto-mode classifier off —
        # claude_backend_hooks are the ONE permission authority), the
        # config isolation (no user CLAUDE.md, auto memory locked off)
        # and gains the model-path landing (chosen proxy, or NO_PROXY
        # naming the model host) in the same payload.
        settings = {
            **launch_settings(),
            **isolation_settings(VIBE_SELLER_DIR, env),
        }
        # The model connection takes the shared proxy decision
        # (#168 and the S3 dead-ALL_PROXY follow-up).
        await apply_model_path(
            env,
            self.task_id,
            settings,
            self._emit_message,
            user_settings=user_settings,
        )
        if not mock_cli:
            # EVERY launch artifact — system-prompt file, --settings
            # payload and the browser-use guard
            # apply_agent_venv_path lays down — is written in ONE
            # thread hop. start() is async; the event loop must never
            # touch the disk (scripts/check_blocking_async.py). The
            # argv extensions below are pure.
            artifacts = await asyncio.to_thread(
                build_launch_artifacts,
                self.task_id,
                self.task_dir,
                system_prompt,
                settings,
                env=env,
                store_slug=self.store_slug,
                # Globals on with the user source off: the CLI no
                # longer loads the user-scope MCP servers, so they are
                # read here and handed over by file.
                user_mcp_env=(
                    env if load_global_mcp and not user_settings else None
                ),
                # Fresh from the DB every launch (app.custom_mcp).
                custom_mcp=await load_launch_servers(self.task_id, env),
            )
            if artifacts['system_prompt'] is not None:
                cmd.extend([
                    '--append-system-prompt-file',
                    str(artifacts['system_prompt']),
                ])
            cmd.extend(['--settings', str(artifacts['settings'])])
            cmd.extend(task_mcp_flags(ws_dir, load_global_mcp, artifacts))
        logger.info(
            'Starting agent for task %s (mode=%s, profile=%s, '
            'base_url=%s, model=%s) resume=%s',
            self.task_id,
            self.mode,
            self.profile_id,
            env.get('ANTHROPIC_BASE_URL', '<default>'),
            env.get('ANTHROPIC_MODEL', '<default>'),
            self.resume_session_id or '-',
        )
        # Pass task ID for multi-client CDP proxy isolation
        env['VIBE_TASK_ID'] = self.task_id

        # Closing stdin ends the run (claude_backend_turns), so background
        # work left at that point is stopped now, by the CLI that owns
        # its processes, not after the CLI's own 10 minute wait.
        env.setdefault('CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS', '5000')

        # The store's download dir, RESOLVED for this server's VIBE_HOME.
        # The one path an agent must never guess from a doc: hardcoded
        # default-home spellings sent a test task's agent into another
        # server's home on a multi-home machine (it mkdir'd the dir and
        # repointed Page.setDownloadBehavior there). The CDP mux now
        # rewrites any outside pin, but the agent should also KNOW the
        # right dir: skills and scripts reference this variable, and the
        # store context in the system prompt spells the same path.
        if self.store_slug:
            env['VIBE_STORE_DOWNLOADS'] = store_downloads_dir(self.store_slug)

        # Pin Claude Code's TaskList directory to a per-task path
        # (default is session UUID, which is regenerated per spawn
        # and unreachable from follow-up sessions). The Stop-hook
        # completion gate reads from this exact path.
        env['CLAUDE_CODE_TASK_LIST_ID'] = f'vibe-{self.task_id[:8]}'

        # Claude Code auto-commits the fresh task repo right after
        # `git init`; with no global git identity (fresh machines, CI
        # runners per #181) that commit dies on `Author identity
        # unknown`. An env identity fixes it without touching any git
        # config; setdefault keeps one the user already exported.
        env.setdefault('GIT_AUTHOR_NAME', 'Vibe Seller Agent')
        env.setdefault('GIT_AUTHOR_EMAIL', 'agent@vibe-seller.local')
        env.setdefault('GIT_COMMITTER_NAME', 'Vibe Seller Agent')
        env.setdefault('GIT_COMMITTER_EMAIL', 'agent@vibe-seller.local')

        # start_new_session=True puts claude and every descendant into
        # a fresh POSIX session/process group. We do not rely on this
        # to stop cross-task pkill (pkill matches by cmdline, not
        # group) — that's enforced in app/ai/bash_safety.py — but the
        # isolated group is what `_force_kill` signals via
        # `os.killpg` so the whole subtree (claude → MCP server →
        # tools) tears down atomically.
        # On Windows `nohup`-style children escape the group kill:
        # spawn frozen into this task's job object, then resume, so
        # task-end reaping (app/task_reaper.py) reaches them too.
        self._check_launch_cancel()
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=100 * 1024 * 1024,
            env=env,
            cwd=str(ws_dir) if ws_dir.exists() else None,
            start_new_session=True,
            creationflags=win_spawn_creationflags(),
        )
        await arm_agent_job(self.task_id, self._proc.pid)

        # Start readers FIRST so we can process responses to
        # SDK initialize and user messages as they arrive.
        self._stderr_task = asyncio.create_task(self._stream_stderr())
        self._task = asyncio.create_task(self._stream_output())

        # Send SDK initialize with hooks BEFORE user messages.
        # plan_then_execute: hooks for ExitPlanMode + auto-approve
        # auto/execute: hooks for AskUserQuestion + circuit breaker
        if self.mode == 'plan_then_execute':
            await self._send_sdk_initialize()
        elif self.mode in ('auto', 'execute'):
            await self._send_sdk_initialize_auto()

        # Persist the initial user prompt so it appears in the
        # history file when sessions are reconstructed (e.g. on
        # profile switch).  Skip when replaying history — those
        # messages are already in the DB — and skip for follow-up
        # spawns (persist_prompt=False): the conversation router
        # already saved the user's message, and saving it again here
        # duplicated it (fresh-session and dead-session-resume paths
        # both arrive with an empty message_history).
        if self.persist_prompt and not self.message_history:
            await self._persist_opening_prompt()

        # Build the user prompt, optionally embedding prior
        # conversation history.  Instead of stuffing ALL messages
        # into the prompt (which can overflow the context window),
        # dump full history to a JSON file and embed only the
        # last few messages inline.  The agent is instructed to
        # read the file before proceeding.
        prompt = self.prompt
        if not self.resume_session_id and self.message_history:
            history_file = dump_history_file(self.task_id, self.message_history)
            history_ctx = build_history_prompt(
                self.message_history, history_file
            )
            if history_ctx:
                prompt = history_ctx + '\n\n---\n\n' + prompt

        await self._send_stdin({
            'type': 'user',
            'message': {'role': 'user', 'content': prompt},
        })

    async def _send_stdin(self, msg: dict, *, label: str = 'stdin') -> bool:
        """Write a JSON message to stdin; True = reached a live pipe
        (the router falls back to a ``--resume`` spawn on False so a
        follow-up racing the turn terminator is never lost)."""
        if not self._proc or not self._proc.stdin or self._input_closed:
            # Dropping an approval/hook reply after the channel is closed
            # is a contract violation (the CLI default-denies the tool).
            if self._input_closed and label in (
                'control_response',
                'hook_response',
            ):
                logger.warning(
                    'Dropping %s for %s: control channel closed — tool '
                    'will default-deny (review/lifecycle race).',
                    label,
                    self.task_id[:8],
                )
            return False
        line = json.dumps(msg, ensure_ascii=False) + '\n'
        if AGENT_DEBUG:
            logger.info(
                'AGENT_DEBUG [%s] %s=%s',
                self.task_id[:8],
                label,
                line[:2000],
            )
        try:
            self._proc.stdin.write(line.encode('utf-8'))
            await self._proc.stdin.drain()
        except (
            BrokenPipeError,
            ConnectionResetError,
            OSError,
            RuntimeError,
        ):
            return False
        # A successful write is turn activity — the watchdog must not
        # close under a message the CLI is about to act on.
        self._last_activity_at = time.monotonic()
        return True

    def _price_of(self, model: str | None) -> ModelPrice:
        return price_for(self._usage_provider, model)

    async def _send_interrupt(self):
        """Send an SDK interrupt control request.

        If the CLI doesn't support this control request it will be
        silently ignored and the timeout cascade in stop() handles it.
        """
        await self._send_stdin({
            'type': 'control_request',
            'request_id': str(uuid.uuid4()),
            'request': {'subtype': 'interrupt'},
        })

    async def _send_stop_task(self, task_id: str) -> bool:
        """Ask the CLI to stop one background task.

        ``stop_task`` takes the id the CLI's live list
        (``system/background_tasks_changed``) names. Verified against
        CLI 2.1.358: the task is killed at once and the CLI reports
        ``system/task_updated`` with ``patch.status: killed``. Closing
        stdin does NOT stop a ``run_in_background`` shell that fast —
        it outlives the 5s post-close ceiling and only the post-close
        kill ends it.
        """
        return await self._send_stdin(
            {
                'type': 'control_request',
                'request_id': str(uuid.uuid4()),
                'request': {'subtype': 'stop_task', 'task_id': task_id},
            },
            label='stop_task',
        )

    async def _force_kill(self):
        """Escalate signals: SIGINT → SIGTERM → SIGKILL.

        We spawned `claude` with ``start_new_session=True``, so its
        PID is the leader of its own POSIX process group. Signal the
        whole group via ``os.killpg`` so claude AND every descendant
        (MCP server, tool subprocesses) tear down atomically — if we
        only signalled the leader, an MCP server could survive long
        enough to race the next agent's startup. ``os.killpg`` is
        POSIX-only; on platforms without it (Windows) we fall back to
        signalling just the leader.

        On Windows there is no process group to signal and
        ``send_signal(SIGINT)`` raises ``ValueError`` for a
        non-console subprocess, so we skip the SIGINT/SIGTERM phase
        and go straight to ``kill()`` (TerminateProcess) below.
        """
        if not self._proc or self._proc.returncode is not None:
            return
        pid = self._proc.pid
        use_killpg = hasattr(os, 'killpg')
        escalation = [] if IS_WINDOWS else [signal.SIGINT, signal.SIGTERM]
        for sig in escalation:
            try:
                if use_killpg:
                    os.killpg(pid, sig)
                else:
                    self._proc.send_signal(sig)
            except ProcessLookupError:
                return
            try:
                await asyncio.wait_for(
                    self._proc.wait(), timeout=SIGNAL_TIMEOUT
                )
                return
            except TimeoutError:
                continue
        # Final escalation: SIGKILL the group; on Windows (no process
        # group) taskkill_tree kills the whole tree so the MCP server +
        # skill_cli.daemon + browser-use children die too — killing only
        # the leader would orphan the browser daemon, which then keeps
        # driving browser/start on the shared Ziniao.
        try:
            if use_killpg:
                os.killpg(pid, signal.SIGKILL)
            elif IS_WINDOWS:
                await taskkill_tree(pid, timeout=SIGNAL_TIMEOUT)
            else:
                self._proc.kill()
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(self._proc.wait(), timeout=SIGNAL_TIMEOUT)
        except TimeoutError:
            pass

    async def stop(self):
        """Gracefully interrupt the running agent.

        Sequence: SDK interrupt → wait for Result → signal escalation.
        """
        if self._stopping:
            return
        # Snapshot pending questions BEFORE unblocking events —
        # the hook handler will `.pop()` each request from
        # `_pending_questions` as soon as the event fires.
        if self._pending_questions:
            self._last_pending_questions = dict(self._pending_questions)
        # No process or already exited — just unblock waiters
        if not self._proc or self._proc.returncode is not None:
            for evt in self._answer_events.values():
                evt.set()
            self._plan_approval_event.set()
            # Defensive: if `_stream_output` ran, its finally already
            # set this. If start() died before the reader was even
            # spawned, this prevents any `_wait_for_session_end`
            # waiter from hanging on the unset event.
            self.done.set()
            return

        self._stopping = True

        # Unblock any pending events so handler coroutines exit
        for evt in self._answer_events.values():
            evt.set()
        self._plan_approval_event.set()

        # Ask Claude to finish gracefully
        await self._send_interrupt()

        # Wait for _task (which reads Claude's final Result)
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(
                    asyncio.shield(self._task),
                    timeout=INTERRUPT_TIMEOUT,
                )
                return  # clean exit
            except TimeoutError:
                pass  # escalate
            except Exception:
                logger.warning(
                    '[%s] Error in agent task during shutdown',
                    self.task_id[:8],
                    exc_info=True,
                )

        # Signal escalation
        await self._force_kill()

        # Give _task time to drain final output
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(
                    asyncio.shield(self._task),
                    timeout=DRAIN_TIMEOUT,
                )
            except TimeoutError:
                pass
            except Exception:
                logger.warning(
                    '[%s] Error draining agent output',
                    self.task_id[:8],
                    exc_info=True,
                )

        # Last resort: cancel reader tasks
        for t in [self._task, getattr(self, '_stderr_task', None)]:
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass

        # Kill orphaned browser-harness daemons for this task
        await self._cleanup_browser_daemons()

    async def submit_answer(self, request_id: str, answers: dict) -> bool:
        """Deliver an answer; False once decided (a first answer, or stop)."""
        if (evt := self._answer_events.get(request_id)) is None or evt.is_set():
            return False
        self._answers[request_id] = answers
        evt.set()
        return True

    async def send_user_message(self, message: str) -> bool:
        """Send a follow-up user message; True = delivered. A
        delivered message OPENS A NEW TURN — ``_turn_result_seen``
        resets so the next accepted result is that turn's own card
        (gate redrives route through here too)."""
        if self._stopping:
            return False
        self._turn_result_seen = False
        self._recorded_result = None
        self._recorded_files = []
        return await self._send_stdin({
            'type': 'user',
            'message': {
                'role': 'user',
                'content': message,
            },
        })

    async def approve_plan(self):
        """Approve the pending plan — agent continues executing."""
        self._plan_approved = True
        # Reset so a subsequent `_wait_for_session_end` call (e.g. by
        # `execute_planned_task`) waits on `done` only and isn't
        # short-circuited by the stale plan-saved signal.
        self.plan_saved_event.clear()
        self._plan_approval_event.set()

    async def reject_plan(self, feedback: str = ''):
        """Reject the pending plan — agent re-plans."""
        self._rejection_feedback = feedback
        self._plan_approved = False
        # Cleared for the same reason as approve_plan: the next plan
        # save will re-set it cleanly.
        self.plan_saved_event.clear()
        self._plan_approval_event.set()

    @property
    def running(self) -> bool:
        if self._proc is None or self._proc.returncode is not None:
            return False
        # Once we've closed stdin (post-result, end-of-stream) or
        # entered ``stop()``, the process is alive but no longer
        # input-capable.  Treat the session as not-running so
        # ``send_user_message`` callers fall through to the resume
        # path instead of writing into a dying pipe.
        return not (self._input_closed or self._stopping)
