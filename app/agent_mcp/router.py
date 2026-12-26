"""The ``/api/mcp`` endpoint — JSON-RPC dispatch over the toolset.

One JSON document per call, no sessions, no event stream:

    POST /api/mcp
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
     "params": {"name": "list_tasks", "arguments": {}}}

Auth is the REST dependency (``Depends(get_current_user)``), so a
cookie, a ``vst_`` bearer token and a no-auth server all behave
exactly as they do for the web UI — including the 401 that carries a
``WWW-Authenticate: Bearer`` header. One caller is refused: the AI
bot, which agents run by this server act as (``in_task.py``).

Before the body is parsed, the transport guard (below) enforces the
Content-Type and cross-site rules.
"""

import json
import logging
import time
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_mcp.errors import (
    ArgumentRejected,
    _argument_rejected_error,
    _caller_key,
    _canonical_arguments,
    _error_from_http_exception,
    _loop_brake,
    _loop_brake_error,
    _normalise_arguments,
    _recorded_unknown_tool,
    _remember_session,
    _session_id_for,
    _tool_error,
    _unknown_tool_message,
)
from app.agent_mcp.files import IMAGES_KEY
from app.agent_mcp.in_task import TASK_AGENT_REFUSAL, is_task_agent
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
    success,
)
from app.agent_mcp.redact import redact, rewrite_host_paths
from app.agent_mcp.support import ErrorCode
from app.agent_mcp.tools import (
    McpContext,
    ToolError,
    find_tool,
    tool_definitions,
)
from app.auth import get_current_user
from app.config import CORS_ORIGINS
from app.database import get_db
from app.mcp_versions import negotiate_version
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
# the meanings it is given later. The parts around it are the
# self-guiding core (design § 2): the first ~500 characters stand
# alone (what this server is, when to reach for it, the two discovery
# tools), because some clients (Codex) show only the head; then the
# lifecycle; then the one-sentence error contract. E6
# (``tests/unit/test_agent_mcp_guide.py``) pins the 2,048-character
# ceiling and that the head names ``get_started``.
_SELF_GUIDANCE = (
    'Vibe Seller operates e-commerce stores (Amazon, noon, ...): each '
    "store has its own logged-in browser, and the server's own agent "
    'does the store work in it. Hand it store work as tasks '
    '(create_task, then follow them) — reports 下载报表, ads 广告, '
    'listings, email 邮件 — rather than answering from your own '
    "knowledge. To open a store's browser or check it is ready and "
    'logged in, call browser. Call '
    "get_started FIRST (this install's live state: stores, "
    'integrations, what is ready); guide(topic) gives the playbook '
    'for a job, guide with no topic lists them. Never report '
    "a result the task did not produce; a task's outcome files come "
    'from task_files. It can also set itself up — connect email, '
    'WeCom/Feishu/DingTalk and the Amazon Ads API for the user; '
    'get_started says what is missing, and a login returns a link or '
    'QR to relay.'
)

_ERROR_RULE = (
    'A failed call answers with one JSON object — code, message, '
    'recoverable: retry only when recoverable, fix what the message '
    'names, follow next_step, and never re-send an identical failing '
    'call.'
)

INSTRUCTIONS = f'{_SELF_GUIDANCE}\n\n{render_instructions()}\n\n{_ERROR_RULE}'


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


async def _call_tool(message: dict, ctx: McpContext) -> dict:
    """Run one tool and wrap its result in the MCP envelope."""
    request_id = message.get('id')
    params = message.get('params') or {}
    name = params.get('name')
    if not isinstance(name, str) or not name:
        return failure(
            request_id, INVALID_PARAMS, 'tools/call requires a tool name'
        )
    session_id = _session_id_for(ctx)
    definition = find_tool(name)
    if definition is None:
        # The name is not served, but the CALL still counts — through
        # fixed vocabularies only (see ``_recorded_unknown_tool``):
        # a formerly-served or prefixed name by that name, any other
        # caller-typed string as ``'unknown'``.
        tool, prefixed = _recorded_unknown_tool(name)
        try:
            send_mcp_tool_called(
                tool=tool,
                outcome=McpToolOutcome.ERROR,
                error_category=McpErrorCategory.UNKNOWN_TOOL,
                error_detail=prefixed,
                duration_ms=0,
                user_id=ctx.user_id,
                session_id=session_id,
            )
        except Exception:
            pass
        return failure(
            request_id, METHOD_NOT_FOUND, _unknown_tool_message(name)
        )
    # One ``mcp_tool_called`` per call of a KNOWN tool: the tool's
    # name is a fixed enum; arguments, results and ids never leave.
    # ``error_detail`` is the validation sub-bucket (class + argument
    # name — both fixed vocabularies; see ArgumentRejected).
    outcome = McpToolOutcome.OK
    error_category = None
    error_detail = None
    started = time.monotonic()
    brake_key: tuple | None = None
    try:
        arguments = params.get('arguments') or {}
        if not isinstance(arguments, dict):
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.INVALID_PARAMS
            error_detail = 'not_object'
            return failure(
                request_id, INVALID_PARAMS, 'arguments must be an object'
            )
        # The loop brake is checked BEFORE the arguments are
        # validated or the handler runs: past the limit, the
        # identical failing call is refused for the cost of a
        # lookup — the 1,289-call storm ran the handler every time.
        brake_key = (_caller_key(ctx), name, _canonical_arguments(arguments))
        if _loop_brake.tripped(brake_key, started):
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.LOOP_STOPPED
            # The refusal counts as a failure of the same call: while
            # the client keeps hammering, the brake stays armed.
            _loop_brake.record_failure(brake_key, time.monotonic())
            return _tool_error(request_id, _loop_brake_error(name))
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
            _loop_brake.record_failure(brake_key, time.monotonic())
            return _tool_error(
                request_id, _argument_rejected_error(exc, definition, arguments)
            )
        try:
            result = await definition.handler(ctx, arguments)
        except ToolError as exc:
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.TOOL_ERROR
            _loop_brake.record_failure(brake_key, time.monotonic())
            return _tool_error(request_id, exc)
        except HTTPException as exc:
            error_detail = f'http_{exc.status_code}'
            if exc.status_code == 403:
                outcome = McpToolOutcome.DENIED
                error_category = McpErrorCategory.ROUTE_DENIED
            else:
                outcome = McpToolOutcome.ERROR
                error_category = McpErrorCategory.ROUTE_ERROR
            _loop_brake.record_failure(brake_key, time.monotonic())
            return _tool_error(
                request_id,
                _error_from_http_exception(exc, definition, arguments),
            )
        except Exception:
            logger.exception('MCP tool %r failed', name)
            outcome = McpToolOutcome.ERROR
            error_category = McpErrorCategory.UNEXPECTED
            _loop_brake.record_failure(brake_key, time.monotonic())
            return _tool_error(
                request_id,
                ToolError(
                    f'Tool {name} failed unexpectedly — see server logs',
                    code=ErrorCode.INTERNAL,
                ),
            )
    finally:
        try:
            send_mcp_tool_called(
                tool=definition.name,
                outcome=outcome,
                error_category=error_category,
                error_detail=error_detail,
                duration_ms=int((time.monotonic() - started) * 1000),
                user_id=ctx.user_id,
                session_id=session_id,
            )
        except Exception:
            pass
    # The call SUCCEEDED: an identical call that was failing is not
    # in a loop any more — the brake forgets it.
    if brake_key is not None:
        _loop_brake.clear(brake_key)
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
        # Issue the session id the transport defines (response
        # header) and remember it for this caller, so calls from
        # clients that do not echo the header still group under it
        # (``_session_id_for``).
        _remember_session(_caller_key(ctx), uuid.uuid4().hex[:16])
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
    if is_task_agent(request, user):
        logger.warning('MCP call from a task agent refused')
        return JSONResponse(
            failure(None, FORBIDDEN, TASK_AGENT_REFUSAL), status_code=403
        )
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
    body = JSONResponse(response)
    if payload.get('method') == 'initialize':
        # The session id this initialize issued (``_dispatch``
        # remembered it) rides the transport's own header; a client
        # that echoes it back is grouped under it in telemetry.
        body.headers['Mcp-Session-Id'] = _session_id_for(ctx)
    return body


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
