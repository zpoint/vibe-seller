"""Shared runtime for the MCP tools: the call context and the helpers
every tool adapter reaches for (argument reading, trimming, summaries,
and the one chokepoint every route call goes through).

Split out of ``tools.py`` when that module passed the repo's 800-line
limit. No tool is registered here.
"""

import asyncio
from dataclasses import dataclass
import enum
import inspect

import fastapi.params
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.agent_mcp.capabilities import current_capabilities
from app.agent_mcp.lifecycle import schedule_fired, task_guidance
from app.auth import CALLER_DEPENDENCIES, CallerCheck
from app.models.store import Store
from app.models.user import User
from app.routers import (
    tasks_conversation as conversation_route,
    tasks_files as tasks_files_route,
    vision as vision_route,
)
from app.schemas.task import TaskResponse
from app.store_refs import StoreRefError, resolve_store_id
from app.task_delete import active_in_subtree, collect_descendants
from app.task_states import ACTIVE, TaskStatus

# Longest text an agent is handed for a single field.
MAX_TEXT_CHARS = 4000
MAX_FILE_CHARS = 8000
# Longest summary of a task result in a LIST response.
MAX_SUMMARY_CHARS = 300
# list_tasks: the limit used when the caller sends none, and its
# ceiling. A bare "what is there?" call must not return the entire
# task history — on a long-lived server that is thousands of rows
# straight into an agent's context.
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
# The shortest per-call timeout a common MCP client enforces: Qoder
# fails any tool call at 60 s, and so does Codex by default
# (`tool_timeout_sec`). A tool that can still be running at that point
# reaches the operator as a failed call, not as an answer.
CLIENT_TOOL_CALL_TIMEOUT_SECONDS = 60
# Long-poll tools (wait_task, workspace_assistant's wait): default and
# ceiling, in seconds. The ceiling must leave headroom under the client
# timeout above for the final poll and the response; at 120 every
# long wait from Qoder failed at 60 s.
DEFAULT_WAIT_SECONDS = 45
MAX_WAIT_SECONDS = 50
WAIT_POLL_SECONDS = 1.0

TERMINAL_STATUSES = {TaskStatus.COMPLETED, TaskStatus.FAILED}
# A plan is ready and waiting for review_plan — the ONE state that
# needs the operator to look at a plan.
NEEDS_OPERATOR_STATUSES = {TaskStatus.PLANNED}
# The task is parked: on child tasks, or on a condition it is waiting
# for. send_message wakes it.
WAITING_STATUSES = {TaskStatus.WAITING}
# The statuses a DELETE refuses while the task itself is in one.
# (The other half of that guard — a running task somewhere in the
# SUBTREE — is asked per task in subtree_has_active.)
_ACTIVE_STATUS_VALUES = {status.value for status in ACTIVE}
# The statuses wait_task returns INSTANTLY for: it wakes on a
# question, a finished task, a plan ready for review, or a task
# parked on a condition. The lifecycle table names wait_task only
# where waiting actually waits — the two are pinned together by
# tests/unit/test_agent_mcp_lifecycle.py. Built from the SAME sets the
# loop breaks on, so a new instant status cannot drift away from the
# table. ONE exception, mirrored in both places: a schedule-FIRED task
# at `planned` (schedule_id set, not is_plan_only) is PRE-execution —
# the queue auto-runs its frozen plan — so the poll does NOT return
# and the table still names wait_task there (see
# app/agent_mcp/lifecycle.py _SCHEDULE_FIRED_MEANINGS).
WAIT_TASK_INSTANT_STATUSES = frozenset(
    TERMINAL_STATUSES | NEEDS_OPERATOR_STATUSES | WAITING_STATUSES
)


def wait_task_instant(task) -> bool:
    """Whether wait_task returns immediately for this task's status.

    The loop's break condition, in one place: the sets above, minus
    the schedule-fired `planned` exception (that state is a
    pre-execution park, not an operator checkpoint — the wait should
    block until the queue starts the frozen plan).
    """
    if task is None:
        return False
    if task.status in NEEDS_OPERATOR_STATUSES and schedule_fired(task):
        return False
    return task.status in WAIT_TASK_INSTANT_STATUSES


class ErrorCode(enum.StrEnum):
    """Why a tool call failed, in terms of what the CALLER should do.

    The split is vibe-ads' whose-fault rule: a code either names a
    fix the caller can make (``bad_arguments``, ``not_found``,
    ``conflict``, ``not_ready`` — the recoverable four), or names a
    state the caller must not hammer (everything else). The wire form
    carries ``recoverable`` derived from the code, never passed in:
    one vocabulary, one truth.
    """

    BAD_ARGUMENTS = 'bad_arguments'  # fix the call; never resend unchanged
    NOT_FOUND = 'not_found'  # the id/name does not exist (list first)
    CONFLICT = 'conflict'  # state moved / wrong state; re-read, then act
    NOT_READY = 'not_ready'  # try again after retry_after_s
    NEEDS_USER = 'needs_user'  # a person must act; relay ask_user, no retry
    FORBIDDEN = 'forbidden'  # the token's role cannot do this
    UNAVAILABLE = 'unavailable'  # server/dependency down; back off
    LOOP_STOPPED = 'loop_stopped'  # identical failing call repeated; stop
    INTERNAL = 'internal'


# The codes a caller may act on and retry: fixing the call, listing
# what exists, re-reading moved state, or waiting. Everything else
# (a person must act, the role cannot, the server is down, the loop
# is stopped, the server is broken) must not be retried as-is.
RECOVERABLE_CODES = frozenset({
    ErrorCode.BAD_ARGUMENTS,
    ErrorCode.NOT_FOUND,
    ErrorCode.CONFLICT,
    ErrorCode.NOT_READY,
})

# The guide topic every error without a concrete next call points
# at. PR 2 serves the playbook; the name is fixed here so both PRs
# agree on it.
GUIDE_TROUBLESHOOTING = 'troubleshooting'


class ToolError(Exception):
    """A tool-level failure.

    Reported to the agent as a successful JSON-RPC response carrying
    ``isError: true`` — the tool ran, its answer is "this did not
    work". A JSON-RPC error is reserved for protocol problems
    (unknown tool, malformed arguments).

    The answer is STRUCTURED (``app/agent_mcp/router.py`` renders it):
    a code that says whose fault it is, a ``recoverable`` flag derived
    from that code, and — wherever the fix is a known call — a
    ``next_step`` that is DIFFERENT from the failing call (the
    corrected arguments, another tool, or ``{'ask_user': …}`` to
    relay). Where no concrete call exists, ``guide`` names the
    playbook topic and the message names the exact fix; a raise site
    must set one or the other, and the no-dead-ends walker
    (``test_wf_agent_mcp_errors``) holds it to that.
    """

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode = ErrorCode.BAD_ARGUMENTS,
        next_step: dict | None = None,
        retry_after_s: int | None = None,
        guide: str | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = ErrorCode(code)
        # {'tool': str, 'args': dict} or {'ask_user': str} — never the
        # identical failing call (the loop brake exists for clients
        # that resend those).
        self.next_step = next_step
        self.retry_after_s = retry_after_s
        self.guide = guide

    @property
    def recoverable(self) -> bool:
        """Whether the caller may act on this error and try again."""
        return self.code in RECOVERABLE_CODES

    def wire(self) -> dict:
        """The JSON object an error result carries (in insertion
        order: code, message, recoverable, then the optional keys)."""
        payload: dict = {
            'code': self.code.value,
            'message': self.message,
            'recoverable': self.recoverable,
        }
        if self.next_step is not None:
            payload['next_step'] = self.next_step
        if self.retry_after_s is not None:
            payload['retry_after_s'] = self.retry_after_s
        if self.guide is not None:
            payload['guide'] = self.guide
        return payload


def call_step(tool: str, args: dict | None = None) -> dict:
    """A ``next_step`` that makes one concrete call."""
    return {'tool': tool, 'args': dict(args or {})}


def ask_user_step(text: str) -> dict:
    """A ``next_step`` that relays one question to the user."""
    return {'ask_user': text}


def list_tasks_step() -> dict:
    """The next step for a task id that does not resolve."""
    return call_step('list_tasks')


def task_not_found(task_id: str) -> ToolError:
    """The one not-found every task tool raises — same shape everywhere."""
    return ToolError(
        f'Task not found: {task_id}',
        code=ErrorCode.NOT_FOUND,
        next_step=list_tasks_step(),
    )


@dataclass
class McpContext:
    """What a tool needs: who is calling, a database session, and the
    HTTP request (a long-running tool checks ``request.is_disconnected``
    so a dropped client ends the wait instead of polling on).

    ``user_id`` is captured AT CONSTRUCTION: the ORM user object is
    expired by a mid-batch rollback (or a commit-expire), and reading
    ``user.id`` after that is a synchronous lazy-load inside the event
    loop. Callers that need the identity later — the dispatcher's
    brake keys, session ids, telemetry — read the plain string.
    """

    user: User
    db: AsyncSession
    request: Request
    user_id: str | None = None

    def __post_init__(self):
        if self.user_id is None and self.user is not None:
            self.user_id = self.user.id


def trim(
    text: str | None, limit: int = MAX_TEXT_CHARS
) -> tuple[str | None, bool]:
    """Cut *text* to *limit* characters, marking that it was cut."""
    if text is None:
        return None, False
    if len(text) <= limit:
        return text, False
    return (
        text[:limit] + f'\n\n[truncated: {len(text)} characters total, '
        f'showing the first {limit}]',
        True,
    )


def require(args: dict, key: str) -> str:
    """Read a required string argument."""
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(
            f'{key} is required',
            # A task id is the one missing field with a concrete way
            # forward: list the tasks and pick one. Every other field
            # has no generic fix — the message names it, the guide
            # topic carries the rule.
            next_step=list_tasks_step() if key == 'task_id' else None,
            guide=None if key == 'task_id' else GUIDE_TROUBLESHOOTING,
        )
    return value.strip()


async def store_slug_for(ctx: McpContext, store_id: str) -> str:
    """The on-disk slug of a store (its ``stores/<slug>/`` folder)."""
    store = await ctx.db.get(Store, store_id)
    if not store:
        raise ToolError(
            f'Store not found: {store_id}',
            code=ErrorCode.NOT_FOUND,
            next_step=call_step('list_stores'),
        )
    return store.slug


async def store_id_for(ctx: McpContext, value: str | None) -> str | None:
    """The store *value* names: an id, or a store's exact name or slug.

    The same resolver the REST routes use for the in-task MCP server
    (``app.store_refs``), so the accepted spellings and the error
    wording are one implementation. An unknown or ambiguous name is one
    factual error pointing at ``list_stores``.
    """
    try:
        return await resolve_store_id(ctx.db, value)
    except StoreRefError as exc:
        raise ToolError(
            exc.message,
            code=(
                ErrorCode.NOT_FOUND
                if exc.status_code == 404
                else ErrorCode.BAD_ARGUMENTS
            ),
            next_step={'tool': 'list_stores', 'args': {}},
        ) from exc


def callers_default_profile(ctx: McpContext) -> str:
    """The profile the web UI would run under — the caller's default.

    The UI's profile picker starts from the signed-in user's
    ``default_profile_id`` and the composer ALWAYS sends it
    (``frontend/src/handlers/retryTask.ts`` and ``sendChatMessage.ts``
    post ``profile_id: <picker value>`` on every retry and follow-up).
    Mirroring that means an omitted ``profile_id`` resolves to this
    value — not to "whatever the task ran under last", which silently
    diverges from what a person clicking the same button would get.
    """
    return ctx.user.default_profile_id or 'default'


class RouteCallError(RuntimeError):
    """An adapter tried to call a route it cannot satisfy.

    Raised by :func:`call_route` — a wiring bug in the tool layer, not
    a tool failure, so it surfaces as an internal error (logged) rather
    than a plausible-looking tool message.
    """


def _caller_check(default) -> CallerCheck | None:
    """The check a parameter's caller dependency applies, if any."""
    if not isinstance(default, fastapi.params.Depends):
        return None
    return CALLER_DEPENDENCIES.get(default.dependency)


async def call_route(fn, *args, **kwargs):
    """Call a FastAPI route handler with every marker param supplied.

    The adapters call route functions directly (that is the design: one
    code path with the web UI). But a direct call bypasses FastAPI's
    dependency injection: if someone later adds a ``Depends(...)`` or
    ``Query(...)`` parameter to a route, the adapter's call would not
    fail — the parameter would silently receive the MARKER OBJECT as
    its value, and break somewhere far away, or worse, keep "working"
    while reading a default the caller never chose.

    So every adapter call goes through here, which inspects the
    signature and refuses the call when a parameter whose default is a
    FastAPI marker (or has no default at all) is not supplied. Plain
    defaults (``include_archived: bool = True``) are the route's own
    business and are honoured.

    The markers are ``Param`` (Query/Header/Path/Cookie), ``Depends``
    and ``Body`` — three separate classes, not one hierarchy:
    ``Depends`` is not a ``Param`` and ``Body`` is neither (Form and
    File subclass Body). All three are checked, or a route that grows
    a body parameter would slip past.

    Supplying a caller dependency (``_user=ctx.user``) skips what the
    dependency would have checked about that caller — ``require_admin``
    refusing a member. So the check a route's caller dependency
    declares (``app.auth.CALLER_DEPENDENCIES``) runs here on the
    supplied caller, before the route: a route's role requirement is
    its own signature, honoured by both doors, and no adapter can
    forget it.

    A route may be ``async def`` or a plain ``def`` — FastAPI's
    documented pattern for blocking filesystem work, where it runs the
    handler in its threadpool. This seam mirrors that contract exactly:
    a ``def`` route goes to a thread here too, so an MCP adapter never
    freezes the event loop with work the web UI would have offloaded.
    """
    signature = inspect.signature(fn)
    try:
        bound = signature.bind_partial(*args, **kwargs)
    except TypeError as exc:
        raise RouteCallError(
            f'{fn.__module__}.{fn.__qualname__} cannot be called with '
            f'these arguments: {exc}'
        ) from exc
    supplied = set(bound.arguments)
    for name, param in signature.parameters.items():
        if name in supplied or param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        default = param.default
        if default is inspect.Parameter.empty:
            raise RouteCallError(
                f'{fn.__module__}.{fn.__qualname__} requires '
                f'{name!r}, which the adapter did not supply'
            )
        if isinstance(
            default,
            fastapi.params.Param | fastapi.params.Depends | fastapi.params.Body,
        ):
            raise RouteCallError(
                f'{fn.__module__}.{fn.__qualname__} takes {name!r} '
                f'from FastAPI ({default!r}); the adapter must supply '
                'an explicit value'
            )
    for name, value in bound.arguments.items():
        check = _caller_check(signature.parameters[name].default)
        if check is not None:
            check(value)
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    result = await asyncio.to_thread(fn, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


async def pending_question_for(ctx: McpContext, task) -> dict | None:
    """The question the agent is waiting on, live or parked — ONE source.

    A live session holds its question in memory; when the agent's
    process dies the question is parked on the task row. Every tool
    that reports a task asks HERE, so they cannot disagree about
    whether a question is outstanding — and ``wait_task``'s wake
    condition ("a question appeared") is the same fact.
    """
    if task is None:
        return None
    live = await call_route(
        conversation_route.get_pending_questions,
        task.id,
        db=ctx.db,
        _user=ctx.user,
    )
    if live.get('pending'):
        return {
            'request_id': live.get('request_id'),
            'questions': live.get('questions', []),
        }
    return None


async def pending_image_for(ctx: McpContext, task) -> dict | None:
    """The image-confirm card parked on a task, if any — ONE source.

    The task agent's generate call blocks on a future until a human
    confirms or cancels (``app/routers/vision.py``); the card lives in
    memory and is recoverable through the same route the UI uses on
    reconnect (``GET /image/pending``). Every tool that reports a task
    asks here, so guidance, ``wait_task`` and ``image_request``
    cannot disagree about whether a card is showing.
    """
    if task is None:
        return None
    pending = await call_route(
        vision_route.get_pending_image_request,
        task.id,
        current_user=ctx.user,
    )
    return pending if pending.get('pending') else None


def iter_task_files(task_id: str):
    """The task's user-visible workspace files (BLOCKING: to_thread).

    The route's own walk (``app/routers/tasks_files.py``), so a tool
    and the UI cannot disagree about what counts as a produced file —
    dotfiles and infra names (``.claude``, ``CLAUDE.md``…) are not
    files the task produced.
    """
    task_dir = tasks_files_route._TASKS_DIR / task_id
    if not task_dir.is_dir():
        return
    yield from tasks_files_route._walk_task_files(task_dir)


def task_files_count(task_id: str) -> int:
    """How many files a task produced (BLOCKING: to_thread)."""
    return sum(1 for _ in iter_task_files(task_id))


def task_has_files(task_id: str) -> bool:
    """Whether a task produced any file (BLOCKING: to_thread).

    Early-exits at the first file — the flag ``guidance_for`` resolves
    for every COMPLETED task in a listing, so it must not walk a whole
    workspace to answer a yes/no question.
    """
    for _ in iter_task_files(task_id):
        return True
    return False


async def subtree_has_active(ctx: McpContext, task) -> bool:
    """Whether ANY task in this task's subtree is ACTIVE.

    The DELETE guard is a property of the TREE, not of the row:
    ``app/task_delete.py`` refuses while any task in the subtree is
    ACTIVE ("stop them first"). A parent that failed while a child
    still runs is a real shape (fanout batches, sub-task trees), and
    offering ``delete_task`` there promises a call the route refuses.

    The query is the ROUTE's own, so the guidance and the route
    cannot disagree about whether a delete is allowed.

    A task that is ACTIVE itself answers True without a query — its
    own status already blocks the delete.
    """
    if task.status in _ACTIVE_STATUS_VALUES:
        return True
    ids = await collect_descendants(ctx.db, task.id)
    if len(ids) == 1:
        # No descendants — the root's own status already answered it.
        return False
    return bool(await active_in_subtree(ctx.db, ids))


async def guidance_for(ctx: McpContext, task) -> dict:
    """The status/meaning/next-actions block every task result carries.

    ``status``, ``status_meaning`` and ``next_actions`` — the
    lifecycle table, with the pending-question flag resolved from
    the same source ``wait_task`` uses, the pending-image flag from
    the vision route's own recover-card endpoint, the delete-allowed
    flag resolved with the delete route's own subtree query, and —
    for a COMPLETED task — the produced-files flag from the task
    files route's own walk (in a thread; the walk is blocking), so
    ``task_files`` leads the next actions exactly when there is
    something to fetch.

    A task that is gone (deleted mid-call) has no guidance to give:
    the empty block is the honest answer, and the callers that know
    the task is missing simply omit it.
    """
    if task is None:
        return {}
    pending = await pending_question_for(ctx, task)
    pending_image = await pending_image_for(ctx, task)
    has_files = False
    if task.status == TaskStatus.COMPLETED:
        has_files = await asyncio.to_thread(task_has_files, task.id)
    found = task_guidance(
        task,
        has_pending_question=pending is not None,
        has_active_descendant=await subtree_has_active(ctx, task),
        has_pending_image=pending_image is not None,
        has_files=has_files,
    )
    found['next_actions'] = current_capabilities().usable(found['next_actions'])
    return found


def task_summary(task: TaskResponse) -> dict:
    """A list-sized view of a task — no plan, no result body."""
    result, _ = trim(task.result, MAX_SUMMARY_CHARS)
    return {
        'id': task.id,
        'title': task.title,
        'status': task.status,
        'store_id': task.store_id,
        'plan_mode': task.plan_mode,
        'ai_profile_id': task.ai_profile_id,
        'result_summary': result,
        'error': task.error,
        'created_at': task.created_at,
        'updated_at': task.updated_at,
    }
