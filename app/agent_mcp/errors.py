"""The error contract's machinery: how a failing call is judged,
answered, contained and counted.

Split out of ``router.py`` when that module passed the repo's
800-line limit. Everything here answers ONE question — "this call
failed; what does the caller do now?" — in five parts:

* **The wire form** (:func:`_tool_error`): an ``isError`` result
  whose one text content is the error's JSON object (code, message,
  recoverable, next_step…), the same object riding
  ``structuredContent``.
* **Route mapping** (:func:`_error_from_http_exception`): a route's
  ``HTTPException`` status says whose fault the failure is; the
  table says it to an agent.
* **The loop brake** (:class:`_LoopBrake`): the identical failing
  call, past five failures in ten seconds, is refused without
  running the handler — the containment for the observed
  1,289-calls-in-four-minutes storm.
* **Session identity** (:func:`_session_id_for`): the anonymous id
  ``mcp_tool_called`` groups by.
* **Argument judging** (:func:`_normalise_arguments` and friends):
  the schema enforced in one place — rejections that name the fix,
  coercion of what is unambiguous, and the retired-argument grace
  path (a removed argument is dropped with a note, never refused;
  the external MCP schema is a public interface).

The vocabulary itself — ``ErrorCode`` and ``ToolError`` — lives in
``app/agent_mcp/support.py``, where the tool layer raises it.
"""

from collections import OrderedDict, deque
import difflib
import hashlib
import json
import re
import time

from fastapi import HTTPException

from app.agent_mcp.capabilities import current_capabilities
from app.agent_mcp.files import attachment_problem
from app.agent_mcp.protocol import success
from app.agent_mcp.redact import redact, rewrite_host_paths
from app.agent_mcp.registry import TOOLS, find_tool
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    ErrorCode,
    McpContext,
    ToolError,
)


def _tool_error(request_id, error: ToolError) -> dict:
    """A tool that ran and failed: ``isError`` with the error contract.

    The one text content is the error's JSON object — code (whose
    fault), message (a complete human sentence on its own),
    ``recoverable``, and wherever the fix is a known call the
    ``next_step`` that makes it. The same object rides
    ``structuredContent`` for clients that read it over the text.
    ``guide`` names a playbook topic; a caller without ``guide`` (the
    chat bot) is not told of one it cannot open.
    """
    payload = error.wire()
    caps = current_capabilities()
    if caps.tools is not None and 'guide' not in caps.tools:
        payload.pop('guide', None)
    # Outbound metadata is host-path-rewritten like every other
    # non-file content (redact.py), and a next_step that echoes
    # caller arguments is redacted too — an id or path is fine to
    # return, a secret an operator pasted must stay write-only.
    payload['message'] = rewrite_host_paths(payload['message'])
    if 'next_step' in payload:
        payload['next_step'] = redact(rewrite_host_paths(payload['next_step']))
    return success(
        request_id,
        {
            'content': [
                {
                    'type': 'text',
                    'text': json.dumps(payload, ensure_ascii=False),
                }
            ],
            'structuredContent': payload,
            'isError': True,
        },
    )


# Route exceptions, by HTTP status, onto the error contract. A route
# is the same code the web UI runs, so its status codes already say
# whose fault the failure is — this table just says it to an agent.
# A structured detail (``{'code', 'message'}``) keeps its message
# text: the route already wrote the sentence a person reads.
_STATUS_TO_CODE = {
    400: ErrorCode.BAD_ARGUMENTS,
    422: ErrorCode.BAD_ARGUMENTS,
    401: ErrorCode.FORBIDDEN,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    409: ErrorCode.CONFLICT,
    423: ErrorCode.NOT_READY,
    425: ErrorCode.NOT_READY,
    429: ErrorCode.NOT_READY,
    502: ErrorCode.UNAVAILABLE,
    503: ErrorCode.UNAVAILABLE,
    504: ErrorCode.UNAVAILABLE,
}


def _retry_after_seconds(exc: HTTPException) -> int | None:
    """The route's ``Retry-After`` header, in whole seconds, if any."""
    value = (exc.headers or {}).get('Retry-After')
    if value is None or not str(value).strip().isdigit():
        return None
    return max(1, int(value))


def _error_from_http_exception(
    exc: HTTPException, definition, arguments: dict
) -> ToolError:
    """Map a route's ``HTTPException`` onto the error contract."""
    code = _STATUS_TO_CODE.get(exc.status_code, ErrorCode.INTERNAL)
    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get('message') or detail)
    else:
        message = str(detail)
    next_step = _next_step_for_code(code, definition, arguments)
    # A route error has no derivable corrected call (the route's own
    # message names its reason); where the by-code chain has no
    # natural move, the guide topic carries it.
    return ToolError(
        message,
        code=code,
        next_step=next_step,
        retry_after_s=_retry_after_seconds(exc)
        if code is ErrorCode.NOT_READY
        else None,
        guide=None if next_step is not None else GUIDE_TROUBLESHOOTING,
    )


# Tools whose not-found ids resolve to the tool's own listing — the
# resource-specific manages that take an id the generic chain below
# (task_id / store_id / schedule_id) does not know.
_NOT_FOUND_STEPS = {
    'manage_email_account': {
        'tool': 'manage_email_account',
        'args': {'action': 'list'},
    },
    'manage_ziniao_account': {
        'tool': 'manage_ziniao_account',
        'args': {'action': 'list'},
    },
    'manage_profile': {'tool': 'manage_profile', 'args': {'action': 'list'}},
    'manage_chat_bot': {'tool': 'manage_chat_bot', 'args': {'action': 'list'}},
    'manage_skill': {'tool': 'manage_skill', 'args': {'action': 'list'}},
}


def _next_step_for_code(code: ErrorCode, definition, arguments: dict):
    """The concrete next call for a mapped route error, by code.

    Never the failing call itself: not_found points at the listing
    that names real ids, conflict at the fresh read, forbidden at the
    user (the role cannot change by retrying). Only codes with a
    natural move get one; the message carries the rest.
    """
    properties = definition.input_schema.get('properties', {})
    if code is ErrorCode.NOT_FOUND:
        listing = _NOT_FOUND_STEPS.get(definition.name)
        if listing is not None:
            return listing
        if 'task_id' in properties:
            return {'tool': 'list_tasks', 'args': {}}
        if 'store_id' in properties:
            return {'tool': 'list_stores', 'args': {}}
        if 'schedule_id' in properties:
            return {'tool': 'list_schedules', 'args': {}}
        if 'path' in properties:
            # A path that does not resolve: the tree names the real
            # ones (the route's own 404 message says which file).
            return {'tool': 'workspace_file', 'args': {'action': 'tree'}}
    if code is ErrorCode.CONFLICT:
        if 'task_id' in properties:
            task_id = arguments.get('task_id')
            args = {'task_id': task_id} if isinstance(task_id, str) else {}
            return {'tool': 'get_task', 'args': args}
        if 'schedule_id' in properties:
            return {'tool': 'get_attention', 'args': {}}
    if code is ErrorCode.FORBIDDEN:
        return {
            'ask_user': (
                'This needs an account with more access than the '
                'token has — ask your user to do it in the Vibe '
                'Seller UI (Settings), or reconnect with a token '
                'that holds the role.'
            )
        }
    return None


# ── the loop brake ────────────────────────────────────────────
#
# WHY THIS EXISTS. One Hermes install sent the same failing
# ``wait_task`` call 1,289 times in four minutes (6 calls/s): the
# prose error named the argument to fix, the client resent the call
# unchanged anyway, and every resend ran the handler. The brake
# makes the identical failing call a refusal that costs nothing:
# past ``LOOP_BRAKE_MAX_FAILURES`` failures inside the window, the
# same (caller, tool, arguments) is answered ``loop_stopped`` with a
# retry hint and the handler does not run. A SUCCESS clears the
# count (the call stopped failing); the window is short, so a client
# that backs off and comes back later is unaffected.
LOOP_BRAKE_MAX_FAILURES = 5
LOOP_BRAKE_WINDOW_SECONDS = 10.0
LOOP_BRAKE_RETRY_AFTER_S = 10
_LOOP_BRAKE_MAX_KEYS = 1000


class _LoopBrake:
    """Per-process failure counts for identical calls (LRU-bounded).

    Module state, like the app's other rate state
    (``app.telemetry_mcp``'s call window): a restart starts it over,
    and nothing about it leaves the process. Touched only from the
    event loop (``_call_tool``), so it needs no lock.
    """

    def __init__(self, capacity: int = _LOOP_BRAKE_MAX_KEYS):
        self._capacity = capacity
        self._failures: OrderedDict[tuple, deque[float]] = OrderedDict()

    def tripped(self, key: tuple, now: float) -> bool:
        """Whether *key* has failed too often inside the window."""
        times = self._failures.get(key)
        if not times:
            return False
        self._failures.move_to_end(key)
        cutoff = now - LOOP_BRAKE_WINDOW_SECONDS
        return sum(1 for t in times if t > cutoff) >= (LOOP_BRAKE_MAX_FAILURES)

    def record_failure(self, key: tuple, now: float) -> None:
        """Count one failure of *key*; prune the window and the LRU."""
        times = self._failures.setdefault(key, deque())
        self._failures.move_to_end(key)
        times.append(now)
        cutoff = now - LOOP_BRAKE_WINDOW_SECONDS
        while times and times[0] <= cutoff:
            times.popleft()
        while len(self._failures) > self._capacity:
            self._failures.popitem(last=False)

    def clear(self, key: tuple) -> None:
        """Forget *key*'s failures — its call just succeeded."""
        self._failures.pop(key, None)


_loop_brake = _LoopBrake()


def _loop_brake_error(tool_name: str) -> ToolError:
    """The refusal an identical failing call gets, past the limit."""
    return ToolError(
        f'The same {tool_name} call has failed '
        f'{LOOP_BRAKE_MAX_FAILURES} times in the last '
        f'{int(LOOP_BRAKE_WINDOW_SECONDS)} seconds, so the server '
        'refuses it without running it — resending an identical '
        'failing call cannot succeed. Fix the call as the previous '
        f'error described, or wait {LOOP_BRAKE_RETRY_AFTER_S} seconds '
        'and try a changed call.',
        code=ErrorCode.LOOP_STOPPED,
        retry_after_s=LOOP_BRAKE_RETRY_AFTER_S,
    )


def _canonical_arguments(arguments: dict) -> str:
    """A stable spelling of a call's arguments (the brake's identity).

    Key-sorted compact JSON: two argument objects that mean the same
    call are the same key, whatever order the client serialised in.
    """
    try:
        return json.dumps(
            arguments, sort_keys=True, separators=(',', ':'), default=str
        )
    except (TypeError, ValueError):
        return repr(arguments)


# ── session identity for telemetry ────────────────────────────
#
# The endpoint is stateless (one JSON document per POST), so a call
# had no session to group by — the PostHog study could count calls
# but not per-session behaviour. ``initialize`` now issues an
# ``Mcp-Session-Id`` RESPONSE header (the Streamable HTTP
# transport's own mechanism); a client that echoes it back is
# grouped by it. One that does not falls back to the id its caller
# last initialized in this process, and a caller that never
# initialized (a restarted server, an old client) to a hash of its
# identity and the process epoch — three levels, all anonymous: the
# id is a random uuid or a digest, never the token.
_PROCESS_EPOCH = time.time()
_SESSIONS_BY_CALLER: OrderedDict[str, str] = OrderedDict()
_MAX_REMEMBERED_SESSIONS = 1000


def _caller_key(ctx: McpContext) -> str:
    """The caller's identity for brake keys and session fallbacks.

    The bearer credential when there is one (hashed — the value
    never leaves the process), else the user id: two tokens of one
    user are two callers to the brake, one cookie session is its
    user.
    """
    auth = ctx.request.headers.get('authorization')
    if auth:
        return hashlib.sha256(auth.encode()).hexdigest()[:16]
    return ctx.user_id or 'anonymous'


def _remember_session(caller: str, session_id: str) -> None:
    """Keep the latest initialize's session for this caller (LRU)."""
    _SESSIONS_BY_CALLER[caller] = session_id
    _SESSIONS_BY_CALLER.move_to_end(caller)
    while len(_SESSIONS_BY_CALLER) > _MAX_REMEMBERED_SESSIONS:
        _SESSIONS_BY_CALLER.popitem(last=False)


def _session_id_for(ctx: McpContext) -> str:
    """The session id this call is counted under."""
    header = ctx.request.headers.get('mcp-session-id', '').strip()
    if header:
        return header[:64]
    caller = _caller_key(ctx)
    remembered = _SESSIONS_BY_CALLER.get(caller)
    if remembered:
        return remembered
    return hashlib.sha256(f'{caller}:{_PROCESS_EPOCH}'.encode()).hexdigest()[
        :16
    ]


# ── unknown tool names ─────────────────────────────────────────
#
# Telemetry gap (PostHog, 30 days): calls to unknown tool names
# returned before ``mcp_tool_called`` fired, so nothing was learned
# about WHAT clients tried to reach. They are recorded now, but
# only through fixed vocabularies: a name that was once served (and
# has since been removed) by its own spelling; a prefixed spelling
# of a current tool (``mcp__vibe-seller__create_task``) by the tool
# it names, with ``error_detail='prefixed'``; anything else as
# ``'unknown'``. The raw caller-supplied string never reaches
# telemetry.

# Tool names a released version served and the current one does
# not. Git history (checked 2026-12-15, every commit that touched
# ``app/agent_mcp``): none has ever been removed, so this ships
# EMPTY — when a tool is retired, add its name here and its callers
# stay countable by name for one more release cycle.
FORMER_TOOL_NAMES: frozenset[str] = frozenset()

# Prefix separators a client's tool namespace can leave on a name,
# and this server's own namespace spellings.
_PREFIX_SEPARATORS = ('__', '.', ':')
_NAMESPACE_PREFIXES = ('vibe_seller_', 'vibe-seller-')


def _unprefixed_tool_name(name: str) -> str:
    """*name* without a client's tool-namespace prefix."""
    for separator in _PREFIX_SEPARATORS:
        if separator in name:
            return name.rsplit(separator, 1)[-1]
    for prefix in _NAMESPACE_PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name


def _recorded_unknown_tool(name: str) -> tuple[str, str | None]:
    """``(tool, error_detail)`` for an unknown tool's telemetry."""
    if name in FORMER_TOOL_NAMES:
        return name, None
    stripped = _unprefixed_tool_name(name)
    if stripped != name and find_tool(stripped) is not None:
        return stripped, 'prefixed'
    return 'unknown', None


def _unknown_tool_message(name: str) -> str:
    """The METHOD_NOT_FOUND message, teaching the real spelling."""
    stripped = _unprefixed_tool_name(name)
    match = find_tool(stripped)
    if match is not None and stripped != name:
        return (
            f'Unknown tool: {name}. Did you mean {match.name}? '
            'Tool names have no prefix.'
        )
    served = sorted(tool.name for tool in TOOLS)
    close = difflib.get_close_matches(stripped or name, served, n=3)
    if close:
        return (
            f'Unknown tool: {name}. Closest served tools: '
            + ', '.join(close)
            + '.'
        )
    return f'Unknown tool: {name}. Call tools/list for every served tool.'


# Insertion order matters: bool BEFORE int, because every Python
# bool is an int instance and must map to 'boolean'.
_JSON_TYPE_OF = {
    bool: 'boolean',
    int: 'integer',
    float: 'number',
    str: 'string',
    list: 'array',
    dict: 'object',
    type(None): 'null',
}


def _json_type_name(value) -> str:
    for cls, name in _JSON_TYPE_OF.items():
        if isinstance(value, cls):
            return name
    return 'unknown'


class ArgumentRejected(Exception):
    """Arguments that miss a tool's schema, with why.

    Raised by :func:`_normalise_arguments`. Carries the message the
    calling model reads (an ``isError`` result naming the argument and
    the accepted values) and the recorded detail
    ``<class>:<argument name>`` — both fixed vocabularies: the classes
    are the raise sites below, the names come from the schema, so no
    caller-supplied text is ever reported.
    """

    def __init__(self, message: str, detail: str):
        super().__init__(message)
        self.detail = detail


# Text that is EXACTLY a number or a boolean — the shapes a model
# client emits when it serialises an argument as a JSON string
# ("30", "true"). Regexes, not float()/int(), because those happily
# parse "nan", "inf" and "1_000" — none of which is a JSON number.
_INTEGER_TEXT = re.compile(r'[+-]?\d+')
_NUMBER_TEXT = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?')


def _coerced(name: str, spec: dict, value):
    """*value* as the type its schema declares, when unambiguous.

    A number or boolean that arrived as a JSON string, and an
    integer-valued float (JSON Schema: 5.0 IS an integer), are the
    value the schema means — coerced, not merely tolerated, so a
    handler reads a real ``int``/``float``/``bool``. A whole ARRAY or
    OBJECT sent as a JSON string (``attachments: "[{...}]"`` — the
    shape a client that serialises twice produces) is parsed when the
    parsed value has the declared type; anything else is returned
    unchanged for the type check to judge.
    """
    declared = spec.get('type')
    allowed = {declared} if isinstance(declared, str) else set(declared or ())
    if isinstance(value, str):
        text = value.strip()
        if 'integer' in allowed and _INTEGER_TEXT.fullmatch(text):
            return int(text)
        if 'number' in allowed and _NUMBER_TEXT.fullmatch(text):
            return float(text)
        if 'boolean' in allowed and text in ('true', 'false'):
            return text == 'true'
        if 'array' in allowed or 'object' in allowed:
            parsed = _json_text_value(text)
            if parsed is not _NOT_JSON and (
                (isinstance(parsed, list) and 'array' in allowed)
                or (isinstance(parsed, dict) and 'object' in allowed)
            ):
                return parsed
    if 'integer' in allowed and isinstance(value, float) and value.is_integer():
        return int(value)
    return value


# Sentinel distinguishing "not JSON text" from a parsed JSON null.
_NOT_JSON = object()


def _json_text_value(text: str):
    """The JSON value *text* parses to, or :data:`_NOT_JSON`.

    Strictly JSON — ``json.loads`` accepts ``NaN``/``Infinity`` and
    bare ``true`` is fine, but a plain word like ``abc`` is not JSON,
    and those must stay ``bad_type`` rejections, not surprises.
    """
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return _NOT_JSON


def _past_argument_keys() -> frozenset[str]:
    """Argument names some tool's schema once served and no longer does.

    Derived from the registered ``retired_args`` — the same
    git-history research that registers them — so the telemetry
    vocabulary and the grace path cannot drift apart.
    """
    return frozenset(
        key
        for definition in TOOLS
        for key in (*definition.retired_args, *definition.renamed_args)
    )


def _unknown_arg_detail(unknown: list[str]) -> str:
    """The recorded sub-bucket for an unknown-argument rejection.

    A key some tool's schema once had is a fixed vocabulary (the
    schema's own name) and is recorded by name — those rejections
    are what decides the NEXT grace path. Anything else the caller
    typed is ``other``: caller-supplied text never reaches
    telemetry.
    """
    past = _past_argument_keys()
    known = [key for key in unknown if key in past]
    if known:
        return f'unknown_arg:{",".join(known)}'
    return 'unknown_arg:other'


def _schema_conforming_args(definition, arguments: dict) -> dict:
    """The subset of *arguments* the tool's schema accepts as-is.

    The next step of an :class:`ArgumentRejected` error is the SAME
    call with everything the schema refuses removed — always a
    different call from the one that failed, and one the caller
    completes by fixing what the error's message names. Large values
    are dropped rather than echoed: a next step is a pointer, not a
    payload.
    """
    properties = definition.input_schema.get('properties', {})
    kept: dict = {}
    for name, value in arguments.items():
        spec = properties.get(name)
        if spec is None or value is None:
            continue
        try:
            if len(json.dumps(value, default=str)) > 200:
                continue
        except (TypeError, ValueError):
            continue
        value = _coerced(name, spec, value)
        declared = spec.get('type')
        allowed = (
            {declared} if isinstance(declared, str) else set(declared or ())
        )
        if allowed and _json_type_name(value) not in allowed:
            continue
        enum = spec.get('enum')
        if enum is not None and value not in enum:
            continue
        if isinstance(value, int | float) and not isinstance(value, bool):
            if 'minimum' in spec and value < spec['minimum']:
                continue
        if isinstance(value, list):
            if 'maxItems' in spec and len(value) > spec['maxItems']:
                continue
            if name == 'attachments' and attachment_problem(value):
                # The call-level attachment caps are enforced at the
                # same place as the schema; a next step that repeats
                # an over-cap attachments array is the identical
                # failing call.
                continue
        kept[name] = value
    return kept


def _argument_rejected_error(
    exc: 'ArgumentRejected', definition, arguments: dict
) -> ToolError:
    """An :class:`ArgumentRejected` as a contract error.

    The next step is the same call minus everything the schema
    refused (see :func:`_schema_conforming_args`) — a different call
    the caller completes by fixing what the message names. A missing
    task_id points at ``list_tasks`` instead (the id cannot be
    invented); a missing anything-else has no generic corrected
    call, so the guide topic carries it and the message names the
    field.
    """
    if exc.detail.startswith('missing_required:'):
        missing = exc.detail.split(':', 1)[1].split(',')
        if missing == ['task_id']:
            return ToolError(
                str(exc),
                code=ErrorCode.BAD_ARGUMENTS,
                next_step={'tool': 'list_tasks', 'args': {}},
            )
        return ToolError(
            str(exc),
            code=ErrorCode.BAD_ARGUMENTS,
            guide=GUIDE_TROUBLESHOOTING,
        )
    return ToolError(
        str(exc),
        code=ErrorCode.BAD_ARGUMENTS,
        next_step={
            'tool': definition.name,
            'args': _schema_conforming_args(definition, arguments),
        },
    )


def _normalise_arguments(definition, arguments: dict) -> tuple[dict, list[str]]:
    """Validate and normalise *arguments* against the tool's schema.

    The advertised schema is the single source of the tool's contract,
    and this is the one place it is enforced. One pass, three jobs:

    * **Reject what would silently change meaning**: unknown keys
      (``additionalProperties: false``), missing required keys (a
      null or empty string counts as missing — the tools treat those
      as absent), wrong types, off-enum values, attachment arrays
      over the transport cap. Every rejection names the argument and
      the accepted values, so one round trip fixes the call — a
      silently ignored or coerced-away argument is the worst failure
      mode for an agent (it believes it filtered by store and gets
      every task instead).
    * **Coerce what is unambiguous**: "30" is 30, "true" is true,
      5.0 is 5, and a whole array or object sent as a JSON string
      ("[{...}]") is its parsed value — see :func:`_coerced`.
    * **Retire with a note, never a refusal**: an argument the tool
      ONCE served (``ToolDef.retired_args``) is dropped and answered
      in ``notes`` — the external MCP schema is a public interface,
      and clients cache schemas across releases (the
      ``messages_limit`` storm taught five installs that the hard
      way). A renamed argument (``ToolDef.renamed_args``) moves to its
      new name and a retired action (``ToolDef.retired_actions``)
      still runs — each with its note, for one release.
    * **Clamp past a declared ``maximum`` — those are transport
      caps**: page sizes bound the response, wait lengths stay under
      the ~60 s client tool timeout. A caller asking for a two-minute
      wait or "everything" has stated intent, not an error; landing
      ON the cap and saying so in ``notes`` teaches the real limit in
      a successful answer. Handlers can therefore read the value
      without re-clamping: what arrives is within the advertised
      ceiling by construction.
    * **Reject below a declared ``minimum``**: a minimum is business
      logic (a schedule's interval, a page size's floor), and silently
      raising a caller's value would change what the call means —
      ``interval_value: 0`` must not quietly become a schedule that
      fires every 1 unit.

    Returns ``(normalised arguments, notes)``; raises
    :class:`ArgumentRejected` when the call may not proceed.
    """
    schema = definition.input_schema
    properties = schema.get('properties', {})
    notes: list[str] = []
    retired = definition.retired_args
    if retired:
        dropped = [key for key in arguments if key in retired]
        if dropped:
            notes.extend(retired[key] for key in dropped)
            arguments = {
                key: value
                for key, value in arguments.items()
                if key not in retired
            }
    renamed = definition.renamed_args
    if renamed and any(old in arguments for old in renamed):
        arguments = dict(arguments)
        for old, new in renamed.items():
            if old not in arguments:
                continue
            value = arguments.pop(old)
            if arguments.get(new) is None:
                arguments[new] = value
                notes.append(f'{old} is now called {new}; send {new}')
            else:
                notes.append(f'{old} ignored: {new} was also sent')
    action = arguments.get('action')
    retired_action = (
        definition.retired_actions.get(action)
        if isinstance(action, str)
        else None
    )
    if retired_action is not None:
        notes.append(retired_action)
    unknown = sorted(key for key in arguments if key not in properties)
    if unknown:
        accepted = ', '.join(sorted(properties)) or '(none)'
        raise ArgumentRejected(
            f'Unknown argument(s) for {definition.name}: '
            f'{", ".join(unknown)}. Accepted: {accepted}',
            # The recorded sub-bucket names a key only when some
            # schema has served it (a fixed vocabulary); anything
            # else the caller typed stays out of telemetry.
            _unknown_arg_detail(unknown),
        )
    missing = [
        key
        for key in schema.get('required', [])
        if arguments.get(key) in (None, '')
    ]
    if missing:
        raise ArgumentRejected(
            f'Missing required argument(s) for {definition.name}: '
            f'{", ".join(missing)}',
            f'missing_required:{",".join(missing)}',
        )
    normalised: dict = {}
    for name, value in arguments.items():
        if value is None:
            # A null optional counts as absent — the tools treat it
            # that way (``args.get('limit') or DEFAULT``), so a
            # client that sends explicit nulls is not punished.
            continue
        spec = properties[name]
        value = _coerced(name, spec, value)
        declared = spec.get('type')
        allowed = (
            {declared} if isinstance(declared, str) else set(declared or ())
        )
        actual = _json_type_name(value)
        if allowed and actual not in allowed:
            raise ArgumentRejected(
                f'argument {name} must be '
                f'{" or ".join(sorted(allowed))} (got {actual}) '
                f'(tool {definition.name})',
                f'bad_type:{name}',
            )
        enum = spec.get('enum')
        retired_value = name == 'action' and retired_action is not None
        if enum is not None and value not in enum and not retired_value:
            shown = repr(value)
            if len(shown) > 40:
                shown = shown[:37] + '...'
            raise ArgumentRejected(
                f'argument {name} must be one of {enum} (got {shown}) '
                f'(tool {definition.name})',
                f'bad_enum:{name}',
            )
        if isinstance(value, int | float) and not isinstance(value, bool):
            if 'minimum' in spec and value < spec['minimum']:
                # A MINIMUM is business logic (see the docstring):
                # below it is a rejection naming the bound, never a
                # silent raise.
                raise ArgumentRejected(
                    f'argument {name} must be >= {spec["minimum"]} '
                    f'(tool {definition.name})',
                    f'out_of_range:{name}',
                )
            if 'maximum' in spec and value > spec['maximum']:
                notes.append(
                    f'{name} clamped to {spec["maximum"]} (the schema maximum)'
                )
                value = spec['maximum']
        if isinstance(value, list) and 'maxItems' in spec:
            if len(value) > spec['maxItems']:
                raise ArgumentRejected(
                    f'argument {name} accepts at most '
                    f'{spec["maxItems"]} items (tool {definition.name})',
                    f'max_items:{name}',
                )
        if name == 'attachments':
            # The call-level attachment caps (count, total decoded
            # bytes) are a property of the TRANSPORT, not of each
            # tool: enforced here, every tool that accepts
            # attachments is bounded the same way — a tool that
            # forgets to call decode_uploads cannot stage a hundred
            # files. NOT clamped: dropping files a caller staged
            # would silently change what the call does.
            problem = attachment_problem(value)
            if problem:
                raise ArgumentRejected(
                    f'{problem} (tool {definition.name})',
                    'attachment:attachments',
                )
        normalised[name] = value
    return normalised, notes
