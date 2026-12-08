"""The ``/api/mcp`` endpoint — JSON-RPC dispatch over the toolset.

One JSON document per call, no sessions, no event stream:

    POST /api/mcp
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
     "params": {"name": "list_tasks", "arguments": {}}}

Auth is the REST dependency (``Depends(get_current_user)``), so a
cookie, a ``vst_`` bearer token and a no-auth server all behave
exactly as they do for the web UI — including the 401 that carries a
``WWW-Authenticate: Bearer`` header.

Before the body is parsed, the transport guard (below) enforces the
Content-Type and cross-site rules.
"""

import json
import logging
import re
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_mcp.files import IMAGES_KEY, attachment_problem
from app.agent_mcp.lifecycle import render_instructions
from app.agent_mcp.protocol import (
    FORBIDDEN,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    UNAUTHORIZED,
    failure,
    is_notification,
    negotiate_version,
    success,
)
from app.agent_mcp.redact import redact, rewrite_host_paths
from app.agent_mcp.tools import (
    McpContext,
    ToolError,
    find_tool,
    tool_definitions,
)
from app.auth import get_current_user
from app.config import CORS_ORIGINS
from app.database import get_db
from app.models.user import User
from app.telemetry_events import McpErrorCategory, McpToolOutcome
from app.telemetry_mcp import (
    send_mcp_session_started,
    send_mcp_tool_called,
)
from app.version import get_version

logger = logging.getLogger(__name__)

SERVER_NAME = 'vibe-seller'

# ── transport ceilings (one JSON-RPC document per POST) ──────────
#
# The MCP endpoint reads its body into memory and parses it as one
# JSON document, so it needs its OWN caps: the 100 MB multipart limit
# (``app.uploads``) does not apply to ``application/json`` bodies, and
# an unbounded read lets one request OOM the server — on an auth-off
# server with nothing but a Content-Type header. 64 MB admits every
# legitimate call (the largest argument is a base64 attachment; see
# ``app/agent_mcp/files.py`` for the per-file ceiling) and keeps the
# parse bounded. A batch is capped the same way: 20 items is an order
# of magnitude beyond what any client sends in one envelope.
MAX_BODY_BYTES = 64 * 1024 * 1024
MAX_BATCH_ITEMS = 20

# The instructions a client may show the model at connect time. The
# lifecycle part is RENDERED from the table in
# ``app/agent_mcp/lifecycle.py`` — the same table every tool result
# carries — so the vocabulary the model starts with cannot drift from
# the meanings it is given later. The short part on top is the
# calling guidance: which tool for which job. Kept under ~400
# tokens together (the lifecycle rendering is ~285).
_CALLING_GUIDANCE = (
    'create_task starts work; wait_task waits for the next thing that '
    'needs you (call it again after a timeout); get_task reads the '
    'detail; get_pending_questions plus answer_question answer what '
    'the agent asked; review_plan approves or revises a plan — show '
    'it to your user and approve only with their go-ahead. Never '
    'report a task result the agent did not produce.'
)

INSTRUCTIONS = f'{render_instructions()}\n\n{_CALLING_GUIDANCE}'


class _MCPRoute(APIRoute):
    """Route that answers a 401 with ``WWW-Authenticate: Bearer``.

    The MCP spec asks for the header so a client can tell "you are
    not authenticated" from "the server is broken". FastAPI's default
    401 carries no such header, and adding it to every 401 in the app
    would change unrelated routes — so it is added here, for this
    route only.

    The dependency raises ``HTTPException`` before the endpoint runs,
    so the exception is caught around the route handler and answered
    with the MCP error envelope plus the challenge header.
    """

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except HTTPException as exc:
                if exc.status_code != 401:
                    raise
                return JSONResponse(
                    failure(None, UNAUTHORIZED, str(exc.detail)),
                    status_code=401,
                    headers={'WWW-Authenticate': 'Bearer'},
                )

        return handler


router = APIRouter(prefix='/api/mcp', tags=['mcp'], route_class=_MCPRoute)


def _is_json_media_type(media_type: str) -> bool:
    """Whether *media_type* carries a JSON document.

    ``application/json`` itself, or any structured suffix type
    (``application/…+json``). Parameters (``; charset=utf-8``) are
    stripped by the caller.
    """
    return media_type == 'application/json' or media_type.endswith('+json')


def _transport_guard(request: Request) -> JSONResponse | None:
    """Refuse the request before the body is parsed — or None to pass.

    WHY THIS EXISTS. This endpoint parses whatever body it is given,
    which made it the app's first write surface a BROWSER can drive
    cross-site without a preflight: a "simple request" is one whose
    Content-Type is not JSON, and every REST write route is already
    safe against those precisely because FastAPI rejects a non-JSON
    Content-Type at 422. An attacker's page could POST
    ``text/plain`` JSON-RPC at an auth-off server (the product
    default) and create tasks as the default admin. The page cannot
    read the response — but every write lands.

    Three checks, cheapest first, all before the body is read and
    long before any tool runs:

    1. **Content-Type must be JSON** (``application/json`` or any
       ``+json`` suffix type; parameters allowed), else **415**. This
       alone re-enables the preflight shield: a cross-site
       ``Content-Type: application/json`` fetch is not a simple
       request, the browser preflights it, and the preflight fails.
       Every real client (Claude Code ``--transport http``, Codex,
       WorkBuddy, the reference SDK, curl) already sends it.
    2. **``Sec-Fetch-Site: cross-site`` → 403.** When the browser
       volunteers that the request is cross-site, believe it —
       belt-and-braces for clients/CDNs that pass preflight-less
       JSON (e.g. through a proxy that rewrites the header).
    3. **``Origin``, when present, must be same-origin** (its
       host:port equals the request's ``Host`` header) **or in the
       app's CORS allow-list** (``app.config.CORS_ORIGINS`` — the
       same list CORSMiddleware uses, so the two cannot disagree),
       else **403**. Non-browser clients send no ``Origin`` and are
       unaffected.
    """
    content_type = request.headers.get('content-type', '')
    media_type = content_type.split(';', 1)[0].strip().lower()
    if not _is_json_media_type(media_type):
        return JSONResponse(
            failure(
                None,
                INVALID_REQUEST,
                'Content-Type must be application/json '
                f'(got {media_type or "none"})',
            ),
            status_code=415,
        )
    if request.headers.get('sec-fetch-site', '').strip().lower() == (
        'cross-site'
    ):
        return JSONResponse(
            failure(
                None,
                FORBIDDEN,
                'Cross-site requests are not allowed on this endpoint',
            ),
            status_code=403,
        )
    origin = request.headers.get('origin', '').strip()
    if origin:
        same_origin = urlsplit(origin).netloc == request.headers.get('host', '')
        if not same_origin and origin not in CORS_ORIGINS:
            return JSONResponse(
                failure(
                    None,
                    FORBIDDEN,
                    f'Origin {origin} is not allowed on this endpoint',
                ),
                status_code=403,
            )
    return None


def _initialize_result(params: dict) -> dict:
    """The ``initialize`` result."""
    requested = (
        params.get('protocolVersion') if isinstance(params, dict) else None
    )
    return {
        'protocolVersion': negotiate_version(requested),
        'capabilities': {'tools': {'listChanged': False}},
        'serverInfo': {'name': SERVER_NAME, 'version': get_version()},
        'instructions': INSTRUCTIONS,
    }


def _tool_error(request_id, message: str) -> dict:
    """A tool that ran and failed: ``isError`` with the reason."""
    # Error texts are outbound metadata: any host path one quotes is
    # rewritten, like every other non-file content (redact.py).
    return success(
        request_id,
        {
            'content': [
                {
                    'type': 'text',
                    'text': rewrite_host_paths(message),
                }
            ],
            'isError': True,
        },
    )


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
    unknown = sorted(key for key in arguments if key not in properties)
    if unknown:
        accepted = ', '.join(sorted(properties)) or '(none)'
        raise ArgumentRejected(
            f'Unknown argument(s) for {definition.name}: '
            f'{", ".join(unknown)}. Accepted: {accepted}',
            # No key names in the detail: an unknown key is
            # CALLER-supplied text, and the recorded detail is
            # fixed vocabularies only (everything else reports
            # schema-defined names). The message above names them
            # where they help — to the caller, and nowhere else.
            'unknown_arg',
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
    notes: list[str] = []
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
        if enum is not None and value not in enum:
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


async def _call_tool(message: dict, ctx: McpContext) -> dict:
    """Run one tool and wrap its result in the MCP envelope."""
    request_id = message.get('id')
    params = message.get('params') or {}
    name = params.get('name')
    if not isinstance(name, str) or not name:
        return failure(
            request_id, INVALID_PARAMS, 'tools/call requires a tool name'
        )
    definition = find_tool(name)
    if definition is None:
        return failure(request_id, METHOD_NOT_FOUND, f'Unknown tool: {name}')
    # One ``mcp_tool_called`` per call of a KNOWN tool: the tool's
    # name is a fixed enum; arguments, results and ids never leave.
    # ``error_detail`` is the validation sub-bucket (class + argument
    # name — both fixed vocabularies; see ArgumentRejected).
    outcome = McpToolOutcome.OK
    error_category = None
    error_detail = None
    started = time.monotonic()
    try:
        arguments = params.get('arguments') or {}
        if not isinstance(arguments, dict):
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.INVALID_PARAMS
            error_detail = 'not_object'
            return failure(
                request_id, INVALID_PARAMS, 'arguments must be an object'
            )
        # Arguments that miss the tool's schema are a TOOL error, not a
        # protocol one: the MCP spec routes input validation through
        # ``isError`` so the model reads the reason and fixes the call,
        # while clients may hide JSON-RPC errors from the model.
        try:
            arguments, notes = _normalise_arguments(definition, arguments)
        except ArgumentRejected as exc:
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.INVALID_PARAMS
            error_detail = exc.detail
            return _tool_error(request_id, str(exc))
        try:
            result = await definition.handler(ctx, arguments)
        except ToolError as exc:
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.TOOL_ERROR
            return _tool_error(request_id, str(exc))
        except HTTPException as exc:
            if exc.status_code == 403:
                outcome = McpToolOutcome.DENIED
                error_category = McpErrorCategory.ROUTE_DENIED
            else:
                outcome = McpToolOutcome.ERROR
                error_category = McpErrorCategory.ROUTE_ERROR
            return _tool_error(request_id, str(exc.detail))
        except Exception:
            logger.exception('MCP tool %r failed', name)
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.UNEXPECTED
            return _tool_error(
                request_id,
                f'Tool {name} failed unexpectedly — see server logs',
            )
    finally:
        try:
            send_mcp_tool_called(
                tool=definition.name,
                outcome=outcome,
                error_category=error_category,
                error_detail=error_detail,
                duration_ms=int((time.monotonic() - started) * 1000),
                user_id=ctx.user.id if ctx.user else None,
            )
        except Exception:
            pass
    # What the normaliser changed about the call (a clamped cap) is
    # part of the answer: the model learns the real limit from a
    # successful result instead of re-sending the large value.
    if notes and isinstance(result, dict):
        existing = result.get('notes')
        if isinstance(existing, list):
            existing.extend(notes)
        else:
            result['notes'] = notes
    # Redact ONCE, HERE: every tool result is masked by construction,
    # at the layer — the guarantee ``redact``'s docstring always
    # claimed but only per-tool calls provided. A tool that forgets
    # its own ``redact()`` call cannot leak through this dispatcher.
    # (Masking is idempotent, so the per-tool calls stay valid as a
    # second line.) Error texts above are NOT walked: they are the
    # tool's own message, already free of stored secrets.
    # A tool that has pictures to SHOW (a generated image, a confirm
    # card's references) hands them over under IMAGES_KEY; they go out
    # as MCP ``image`` content blocks — the only shape a client renders
    # and a model can look at. Base64 inside the JSON text is opaque to
    # both.
    images = []
    if isinstance(result, dict):
        images = result.pop(IMAGES_KEY, None) or []
    return success(
        request_id,
        {
            'content': [
                {
                    'type': 'text',
                    'text': json.dumps(
                        # Host paths leave as workspace-relative — one
                        # pass, here, for every tool result (a file
                        # read's own content excepted; see
                        # redact.RAW_FILE_KEYS).
                        redact(rewrite_host_paths(result)),
                        ensure_ascii=False,
                        indent=2,
                        default=str,
                    ),
                },
                *(
                    {
                        'type': 'image',
                        'data': img['data'],
                        'mimeType': img['mime_type'],
                    }
                    for img in images
                ),
            ],
            'isError': False,
        },
    )


async def _dispatch(message: dict, ctx: McpContext) -> dict | None:
    """Handle one JSON-RPC message. None means "no response"."""
    method = message.get('method')
    if not isinstance(method, str) or not method:
        return failure(message.get('id'), INVALID_REQUEST, 'method is required')
    # ``params`` must be an object when present. A truthy list or
    # string would otherwise crash on ``.get`` below — before any tool
    # try/except — and surface as a raw 500. Probe-grade input, but a
    # JSON-RPC server answers -32602, not a stack trace.
    params = message.get('params')
    if params is not None and not isinstance(params, dict):
        return failure(
            message.get('id'), INVALID_PARAMS, 'params must be an object'
        )
    # A notification carries no id and gets no answer — the handshake
    # ends with `notifications/initialized`.
    if is_notification(message):
        return None
    if method == 'initialize':
        params = message.get('params') or {}
        result = _initialize_result(params)
        client_info = params.get('clientInfo') or {}
        send_mcp_session_started(
            client_name=client_info.get('name'),
            protocol_version=result['protocolVersion'],
        )
        return success(message.get('id'), result)
    if method == 'ping':
        return success(message.get('id'), {})
    if method == 'tools/list':
        return success(message.get('id'), {'tools': tool_definitions()})
    if method == 'tools/call':
        return await _call_tool(message, ctx)
    return failure(
        message.get('id'), METHOD_NOT_FOUND, f'Method not found: {method}'
    )


async def _read_capped_body(request: Request) -> bytes | None:
    """The request body, or None when it exceeds ``MAX_BODY_BYTES``.

    Read through ``request.stream()`` — never ``request.body()``, which
    buffers whatever arrives — stopping the moment the running total
    crosses the cap, so an oversized request costs one chunk of memory
    instead of its full size. A declared ``Content-Length`` past the
    cap is refused before any read.
    """
    declared = request.headers.get('content-length')
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b''.join(chunks)


@router.post('')
async def mcp_endpoint(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """The MCP endpoint. One JSON-RPC message (or a batch) per call."""
    guard = _transport_guard(request)
    if guard is not None:
        return guard

    raw = await _read_capped_body(request)
    if raw is None:
        return JSONResponse(
            failure(
                None,
                INVALID_REQUEST,
                f'Request body exceeds {MAX_BODY_BYTES // (1024 * 1024)} MB',
            ),
            status_code=413,
        )
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse(
            failure(None, PARSE_ERROR, 'Invalid JSON body'), status_code=400
        )

    ctx = McpContext(user=user, db=db, request=request)

    if isinstance(payload, list):
        if not payload:
            return JSONResponse(
                failure(None, INVALID_REQUEST, 'Empty batch'),
                status_code=400,
            )
        if len(payload) > MAX_BATCH_ITEMS:
            return JSONResponse(
                failure(
                    None,
                    INVALID_REQUEST,
                    f'Batch exceeds {MAX_BATCH_ITEMS} items '
                    f'(got {len(payload)})',
                ),
                status_code=400,
            )
        responses = []
        for message in payload:
            if not isinstance(message, dict):
                responses.append(
                    failure(
                        None,
                        INVALID_REQUEST,
                        'Batch entries must be JSON objects',
                    )
                )
                continue
            response = await _dispatch(message, ctx)
            # One DB session is shared by the whole batch: an item
            # that died inside a transaction leaves it
            # rollback-pending, and the next item would inherit that
            # state (PendingRollbackError on its first query).
            # Responses are already serialised JSON at this point, so
            # resetting the session between items cannot detach
            # anything a caller still holds. Committed work — the
            # routes commit explicitly — is untouched.
            await ctx.db.rollback()
            if response is not None:
                responses.append(response)
        if not responses:
            return Response(status_code=202)
        return JSONResponse(responses)

    if not isinstance(payload, dict):
        return JSONResponse(
            failure(
                None,
                INVALID_REQUEST,
                'Request must be a JSON object or a batch of them',
            ),
            status_code=400,
        )

    response = await _dispatch(payload, ctx)
    if response is None:
        return Response(status_code=202)
    return JSONResponse(response)


@router.get('')
async def mcp_no_event_stream() -> Response:
    """This endpoint is stateless — there is no server-to-client stream.

    A client that opens the optional GET stream gets 405, which the
    MCP clients read as "this server does not push events".
    """
    return JSONResponse(
        {
            'error': (
                'This MCP endpoint is stateless: it answers one JSON '
                'document per POST and does not offer an event stream.'
            )
        },
        status_code=405,
        headers={'Allow': 'POST'},
    )


__all__ = ['router']
