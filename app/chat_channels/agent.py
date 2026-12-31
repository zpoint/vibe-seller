"""The agent behind one chat: a Claude Code session on our own MCP.

It is an external MCP client like Codex: it reaches Vibe Seller only
through ``/api/mcp`` with the binding's ``vst_`` token, so it has that
user's role and the routes a token may never touch stay closed. Chat
text is its input, so it gets no shell and no file tools.
"""

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
from pathlib import Path

from app.agent_mcp.capabilities import CHAT
from app.agent_mcp.registry import tool_definitions
from app.ai.claude_backend_utils import system_prompt_file
from app.ai.model_switch import event_text, first_request_failed
from app.ai.profiles import DEFAULT_PROFILE_ID
from app.ai.workspace_assistant import WorkspaceAgentSession
from app.chat_channels import progress, words
from app.chat_channels.words import inert_text
from app.config import BACKEND_PORT, VIBE_SELLER_DIR
from app.errors import STREAM_ERROR_MAP, terminal_error_category
from app.prompts import CHAT_CHANNEL_PROMPT

logger = logging.getLogger(__name__)

SERVER = 'vibe-seller'
_PREFIX = f'mcp__{SERVER}__'
#: Tools that set a task in motion again. These and ``create_task``
#: subscribe the chat to the task; looking at one does not.
_STEERING = {'send_message', 'answer_question', 'review_plan'}
#: Names the Messages API gives a ``tool_use`` block for a tool the
#: request did not offer (the model tried one it was not given): no
#: call ran, so it is not a chat tool call.
_PLACEHOLDER_TOOLS = frozenset({'DeferredToolPlaceholder'})

#: The tools the chat's session may call. Public because the F-8 test
#: (``tests/unit/test_chat_mcp_text.py``) checks the chat's MCP text never
#: names a tool outside it.
DISPATCH_TOOLS = CHAT.tools
#: All a server notice may use: reading the task it is about.
_NOTICE_TOOLS = frozenset({
    'get_pending_questions',
    'get_task',
    'task_files',
})
_NOTICE_MAX_TURNS = 6
#: How long a session may take to exit once its input ends.
EXIT_SECONDS = 5
#: How much of the earlier chat a new session is given.
_HISTORY_MESSAGES = 12
_HISTORY_CHARS = 2000

#: Where the session's replies land, said in its system prompt: the
#: agent cannot tell from the messages.
_PRIVATE_CHAT = (
    'This is a **private chat**: only this person reads your replies, and '
    'results come back here.'
)
_GROUP_CHAT = (
    'This is a **group chat**: every member sees your replies, and results '
    'come back to this group.'
)

OnTask = Callable[[str], Awaitable[None]]


class ChatAgentSession(WorkspaceAgentSession):
    def __init__(
        self,
        *,
        token: str,
        on_task: OnTask,
        read_only: bool = False,
        resume: str = '',
        **kwargs,
    ):
        super().__init__(resume=resume, **kwargs)
        self._read_only = read_only
        #: The CLI's session id, once it has started one.
        self.cli_session_id = ''
        #: Main-agent context size of the latest API call, from the
        #: thread's UsageMeter (same value a task's context_tokens is).
        self.context_tokens: int | None = None
        #: True only while the server itself sends a CLI command.
        self._command = False
        self._compacted = False
        self._token = token
        self._on_task = on_task
        #: The launch's MCP config (it holds the token) is still on disk.
        self._config_on_disk = False
        #: tool_use id -> task id ('' until ``create_task`` returns it).
        self._pending: dict[str, str] = {}
        self._reply: asyncio.Future | None = None

    # ── Launch ───────────────────────────────────────────

    def _cwd(self) -> Path:
        return VIBE_SELLER_DIR / 'chat'

    def _tool_flags(self) -> list[str]:
        # No built-in tools at all; wait_task would hold the chat.
        allowed, limit = DISPATCH_TOOLS, []
        if self._read_only:
            allowed = _NOTICE_TOOLS
            limit = ['--max-turns', str(_NOTICE_MAX_TURNS)]
        # Taken out of the model's reach, not just asked of it; a tool
        # added later is out until listed above.
        names = ','.join(
            f'{_PREFIX}{d["name"]}'
            for d in tool_definitions()
            if d['name'] not in allowed
        )
        return ['--tools', '', '--disallowedTools', names, *limit]

    def _adjust_env(self, env: dict, settings: dict) -> None:
        # Second line behind ``inert_text``: no file is read, by any
        # route into the CLI.
        permissions = settings.setdefault('permissions', {})
        permissions['deny'] = [*permissions.get('deny', []), 'Read']
        # Our own server is on loopback: never through a proxy.
        settings_env = settings.setdefault('env', {})
        hosts = env.get('NO_PROXY') or env.get('no_proxy') or ''
        entries = [h for h in hosts.split(',') if h] + ['127.0.0.1']
        value = ','.join(dict.fromkeys(entries))
        for target in (env, settings_env):
            target['NO_PROXY'] = target['no_proxy'] = value

    def _load_global_mcp(self) -> bool:
        return False

    def _mock_mcp_config(self) -> dict | None:
        return self._mcp_config()

    def _mcp_config(self) -> dict:
        self._config_on_disk = True
        return {
            'mcpServers': {
                SERVER: {
                    'type': 'http',
                    'url': f'http://127.0.0.1:{BACKEND_PORT}/api/mcp',
                    'headers': {
                        'Authorization': f'Bearer {self._token}',
                        words.HEADER: self.task_id,
                    },
                }
            }
        }

    def _prompt_with_history(self) -> str:
        if self.resume_session_id:
            return self.prompt  # the resumed session has the conversation
        # Inline: this agent has no file tools, so the task agents'
        # "read the history file" form would hide the conversation.
        recent = [
            f'[{m["role"]}]: {m["content"][:_HISTORY_CHARS]}'
            for m in self.message_history[-_HISTORY_MESSAGES:]
            if m.get('role') in ('user', 'assistant') and m.get('content')
        ]
        if not recent:
            return self.prompt
        earlier = '\n\n'.join(recent)
        return f'Earlier in this chat:\n\n{earlier}\n\n---\n\n{self.prompt}'

    async def _discard_config(self) -> None:
        """Delete the token-bearing file: the CLI has read it."""
        if not self._config_on_disk:
            return
        self._config_on_disk = False
        path = system_prompt_file(self.task_id, None).with_suffix('.mcp.json')
        await asyncio.to_thread(path.unlink, missing_ok=True)

    async def stop(self):
        # End of input is how this CLI exits on its own; the signals are
        # for one that does not.
        if self._proc and self._proc.returncode is None:
            await self._close_stdin('chat_stop', emit=False)
            try:
                async with asyncio.timeout(EXIT_SECONDS):
                    await self._proc.wait()
            except TimeoutError:
                pass
        await super().stop()
        await self._discard_config()

    # ── Turns ────────────────────────────────────────────

    async def _send_stdin(self, msg: dict, *, label: str = 'stdin') -> bool:
        """The one way text reaches the CLI: the chat's messages and all
        the server adds to them."""
        if msg.get('type') == 'user' and not self._command:
            message = msg['message']
            content = inert_text(message['content'])
            msg = {**msg, 'message': {**message, 'content': content}}
        return await super()._send_stdin(msg, label=label)

    async def compact(self) -> bool:
        """Have the CLI compact this (resumed) session. Only for a session
        made for it: the command goes past ``inert_text``."""
        self._command = True
        await self.ask('/compact')
        return self._compacted

    async def ask(self, text: str) -> str:
        """Run one turn and return the agent's reply."""
        self._clear_errors()
        self._reply = asyncio.get_running_loop().create_future()
        if self._task is None:
            self.prompt = text
            await asyncio.to_thread(self._cwd().mkdir, 0o700, True, True)
            await self.start()
            if not self.turn_in_flight:
                self._finish('')
        elif not await self.send_user_message(text):
            self._finish('')
        return await self._reply

    def _clear_errors(self) -> None:
        """Each turn starts with no error from the previous one."""
        self._result_text = ''
        self._last_result_event = ''
        self._last_result_is_error = False
        self._is_error_result = False
        self._error_category = None
        self._fatal_error = None
        self._credential_rejections = 0
        self._connection_failures = 0
        self.switch_failed = False

    @property
    def error_category(self) -> str | None:
        """The classified failure of the last turn, or None on success."""
        if self._is_error_result or self._fatal_error:
            return self._error_category or 'unknown'
        return None

    def _finish(self, text: str) -> None:
        if self._reply and not self._reply.done():
            self._reply.set_result(text)

    async def _turn_done(self):
        self._finish(self._result_text or '')
        self._result_text = None

    async def _emit_process_done(self, **extra):
        await self._discard_config()
        self.turn_in_flight = False
        self._finish('')

    async def _emit_message(self, role: str, content: str):
        """Nothing is streamed or stored; only the reply leaves."""

    async def _handle_event(self, event: dict):
        meter = getattr(self, '_usage_meter', None)
        if meter is not None:
            delta = meter.feed(event)
            if delta is not None and delta.context_tokens is not None:
                self.context_tokens = delta.context_tokens
        if event.get('type') == 'system' and event.get('subtype') == 'init':
            await self._discard_config()
            self.cli_session_id = event.get('session_id') or ''
        if event.get('subtype') == 'compact_boundary':
            self._compacted = True
        self._note_error(event)
        await self._note_tasks(event)
        if event.get('type') == 'result' and event.get('is_error'):
            # An error result is not a reply: the server words the failure
            # (``app.chat_channels.errors``) from its category, unless
            # the conversation runs the turn again (``resume_failed``).
            self.switch_failed = first_request_failed(self, event_text(event))
            await self._finish_error(event.get('result') or '')
            return
        await super()._handle_event(event)

    def _note_error(self, event: dict) -> None:
        """Read the same structured error signals the task session reads,
        so a chat turn gets the task's category and the same early stop
        on a rejected key or an unreachable endpoint."""
        etype = event.get('type')
        if etype == 'assistant':
            err_type = event.get('error')
            if err_type and not self._error_category:
                self._error_category = STREAM_ERROR_MAP.get(err_type, err_type)
            # A completed request: the endpoint answered.
            self._connection_failures = 0
        elif etype == 'system' and event.get('subtype') == 'api_retry':
            err_type = event.get('error')
            if err_type and not self._error_category:
                self._error_category = STREAM_ERROR_MAP.get(err_type, err_type)
            if err_type == 'authentication_failed':
                self._on_credential_rejected()
            elif event.get('error_status') is None:
                self._on_endpoint_unreachable()
            else:
                self._connection_failures = 0

    async def _finish_error(self, text: str) -> None:
        """End an error turn with no raw CLI text as the answer."""
        self._last_result_event = text
        self._is_error_result = True
        self._error_category = terminal_error_category(
            self._error_category, text, fatal_error=bool(self._fatal_error)
        )
        self._result_text = ''
        self.turn_in_flight = False
        await self._turn_done()

    async def _note_tasks(self, event: dict) -> None:
        content = event.get('message', {}).get('content')
        if not isinstance(content, list):
            return
        for block in content:
            if block.get('type') == 'tool_use':
                raw = str(block.get('name') or '')
                if not raw or raw in _PLACEHOLDER_TOOLS:
                    continue  # the API's stand-in for a tool not offered
                if not raw.startswith(_PREFIX) and (
                    raw in DISPATCH_TOOLS or raw in _NOTICE_TOOLS
                ):
                    # The model's short spelling of one of the session's
                    # own tools: the CLI answers "No such tool
                    # available", so nothing ran.
                    logger.info(
                        'chat %s: tool name without prefix: %s',
                        self.task_id,
                        raw,
                    )
                    continue
                # What a chat asked of the server, names only.
                logger.info('chat tool %s: %s', self.task_id, raw)
                name = raw.removeprefix(_PREFIX)
                task_id = (block.get('input') or {}).get('task_id')
                if name == 'create_task':
                    self._pending[block.get('id')] = ''
                elif task_id and name in _STEERING:
                    self._pending[block.get('id')] = task_id
            elif (
                block.get('type') == 'tool_result'
                and block.get('tool_use_id') in self._pending
            ):
                # Subscribe once the call has run: the task's status now
                # reflects it.
                task_id = self._pending.pop(block.get('tool_use_id'))
                if block.get('is_error'):
                    continue
                task_id = task_id or _created_task_id(block.get('content'))
                if task_id:
                    await self._on_task(task_id)


def _created_task_id(content) -> str | None:
    if isinstance(content, list):
        content = ''.join(
            part.get('text', '') for part in content if isinstance(part, dict)
        )
    try:
        value = json.loads(content or '')
    except ValueError:
        return None
    return value.get('task_id') if isinstance(value, dict) else None


def system_prompt(is_group: bool) -> str:
    """The chat bot's instructions: the channel prompt with the live
    progress cadence filled in, and the chat's kind."""
    channel = CHAT_CHANNEL_PROMPT
    for key, value in progress.prompt_facts().items():
        channel = channel.replace('{' + key + '}', value)
    return f'{channel}\n{_GROUP_CHAT if is_group else _PRIVATE_CHAT}'


def new_session(
    key: str,
    *,
    token: str,
    profile_id: str,
    history: list[dict],
    on_task: OnTask,
    is_group: bool,
    read_only: bool = False,
    resume: str = '',
) -> ChatAgentSession:
    return ChatAgentSession(
        read_only=read_only,
        resume=resume,
        token=token,
        on_task=on_task,
        session_key=key,
        prompt='',
        system_prompt_extra=system_prompt(is_group),
        profile_id=profile_id or DEFAULT_PROFILE_ID,
        message_history=history,
    )
