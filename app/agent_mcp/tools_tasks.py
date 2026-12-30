"""The task tools: list, follow, question, review, stop, retry. One module per tool family, split out of ``tools.py`` when
that module passed the repo's 800-line limit; the contract they
follow is documented there. ``create_task`` lives in
``tools_task_create.py`` (this module passed the limit again when
attachments landed), ``send_message`` in ``tools_task_messages.py``
(again, when uploads did).
"""

import asyncio
import time
from typing import Any

from app import ads_client, ads_run_workspaces, database
from app.agent_mcp.answers import UnknownQuestionKey, map_answers
from app.agent_mcp.capabilities import Capabilities
from app.agent_mcp.lifecycle import schedule_fired
from app.agent_mcp.paging import budgeted_page
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_WAIT_SECONDS,
    MAX_LIST_LIMIT,
    MAX_WAIT_SECONDS,
    NEEDS_OPERATOR_STATUSES,
    TERMINAL_STATUSES,
    WAIT_POLL_SECONDS,
    WAITING_STATUSES,
    ErrorCode,
    McpContext,
    ToolError,
    call_route,
    callers_default_profile,
    guidance_for,
    pending_image_for,
    pending_question_for,
    require,
    task_files_count,
    task_not_found,
    task_summary,
    trim,
)
from app.agent_mcp.tools_image_request import compact_image_card
from app.chat_channels import (
    confirm,
    words as chat_words,
)
from app.models.task import Task
from app.routers import (
    tasks as tasks_route,
    tasks_conversation as conversation_route,
)
from app.routers.tasks_conversation import RetryRequest
from app.task_states import TaskStatus
from app.telemetry_via import CHAT_BOT, current_via
from app.utils.moment import moment


@tool(
    'list_tasks',
    'List tasks, newest first. Filter by store and/or status. Page '
    "with cursor: the answer's next_cursor continues the listing "
    '(pass it back as cursor); it is null on the last page. Keep the '
    'same filters across the pages of one listing.',
    schema({
        'store_id': {
            'type': ['string', 'null'],
            'description': (
                'Only tasks for this store. Omit for every task. '
                'Use "__none__" for tasks with no store.'
            ),
        },
        'status': {
            'type': ['string', 'null'],
            'enum': [
                'pending',
                'queued',
                'designing',
                'planned',
                'running',
                'waiting',
                'completed',
                'failed',
            ],
            'description': 'Only tasks in this status.',
        },
        'limit': {
            'type': 'integer',
            'minimum': 1,
            'maximum': MAX_LIST_LIMIT,
            'description': (
                'Maximum number of tasks to return '
                f'(default {DEFAULT_LIST_LIMIT}, max {MAX_LIST_LIMIT}). '
                'A page also stops at a size budget, so it may hold '
                'fewer — follow next_cursor either way.'
            ),
        },
        'cursor': {
            'type': ['string', 'null'],
            'description': (
                'Continue a previous page: the next_cursor value that '
                'page returned. Omit for the newest tasks.'
            ),
        },
    }),
    annotations={'readOnlyHint': True},
)
async def list_tasks(ctx: McpContext, args: dict) -> dict:
    # The dispatcher clamps `limit` into the schema's declared range.
    limit = args.get('limit') or DEFAULT_LIST_LIMIT
    # KEYSET paging, not offset: the list is newest-first, so a task
    # created between two pages would shift every offset (duplicates
    # on one page, skips on the next). The cursor names the row to
    # continue AFTER — a row new rows cannot move.
    cursor = args.get('cursor') or None
    tasks = await call_route(
        tasks_route.list_tasks,
        store_id=args.get('store_id') or None,
        status=args.get('status') or None,
        cursor=cursor,
        limit=limit,
        db=ctx.db,
        _user=ctx.user,
    )
    # Bounded by count AND by payload characters — one page can never
    # outgrow a client's tool-output limit (paging.py). The per-task
    # cost is its summary plus its guidance block (the guidance is
    # async, so its ~300 chars are a fixed allowance here).

    def _size(task) -> int:
        summary = task_summary(task)
        return (
            len(str(summary.get('result_summary') or ''))
            + len(str(summary.get('error') or ''))
            + 300
        )

    page, more_in_window = budgeted_page(tasks, 0, limit, _size)
    summaries = []
    for task in page:
        summary = task_summary(task)
        summary.update(await guidance_for(ctx, task))
        summaries.append(summary)
    # A full fetch may have rows past the window; a budget-cut page
    # has rows past the page. Either way the LAST SERVED row is where
    # the next page continues — encoded as the opaque cursor.
    more = bool(page) and (more_in_window is not None or len(tasks) == limit)
    next_cursor = (
        tasks_route.encode_task_cursor(page[-1].created_at, page[-1].id)
        if more
        else None
    )
    return {
        'tasks': summaries,
        'next_cursor': next_cursor,
        # When this list was taken: a snapshot, so an agent quoting it
        # later can see how old it is.
        'listed_at': moment(),
    }


_GET_TASK = (
    'Get one task: status, plan, result, error and any pending '
    'question. Long fields are truncated.'
)

_GET_TASK_FOLLOW = (
    ' To FOLLOW a running task, wait_task is the right call — it '
    'returns the moment something needs you — rather than polling '
    'get_task.'
)

_GET_TASK_NO_WAIT = (
    ' A chat cannot poll or wait: Vibe Seller tells the chat when a '
    'watched task needs attention or finishes.'
)


def _get_task_description(caps: Capabilities) -> str:
    return _GET_TASK + (_GET_TASK_FOLLOW if caps.waits else _GET_TASK_NO_WAIT)


@tool(
    'get_task',
    _get_task_description,
    schema(
        {'task_id': {'type': 'string', 'description': 'The task id.'}},
        required=['task_id'],
    ),
    annotations={'readOnlyHint': True},
)
async def get_task(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    task = await call_route(
        tasks_route.get_task, task_id, db=ctx.db, _user=ctx.user
    )
    pending = await pending_question_for(ctx, task)
    guidance = await guidance_for(ctx, task)
    plan, plan_cut = trim(task.plan)
    result, result_cut = trim(task.result)
    description, desc_cut = trim(task.description)
    # The output the task produced, counted through the task-files
    # route's own walk: an agent that reads a COMPLETED task sees the
    # files exist before deciding to fetch them (half of task-creating
    # runs never did — the answer never pointed at the output).
    files_count = await asyncio.to_thread(task_files_count, task.id)
    # The ads run workspaces the task's agent opened: the same served
    # cards the task page shows. The person opens one from that page
    # (the link is one-time and minted on their click, so none is
    # handed out here).
    try:
        ads_workspaces = await ads_run_workspaces.cards_for(ctx.db, task.id)
    except ads_client.AdsServiceError:
        ads_workspaces = []
    return {
        **guidance,
        'id': task.id,
        'title': task.title,
        'store_id': task.store_id,
        'schedule_id': task.schedule_id,
        'plan_mode': task.plan_mode,
        'ai_profile_id': task.ai_profile_id,
        'description': description,
        'plan': plan,
        'result': result,
        'error': task.error,
        'error_category': task.error_category,
        'files_count': files_count,
        'ads_workspaces': ads_workspaces,
        'pending_question': (
            {
                'request_id': pending.get('request_id'),
                'questions': pending.get('questions', []),
            }
            if pending
            else None
        ),
        'truncated': {
            'description': desc_cut,
            'plan': plan_cut,
            'result': result_cut,
        },
        'created_at': task.created_at,
        'updated_at': task.updated_at,
    }


@tool(
    'wait_task',
    'THE way to follow a running task — the loop is create_task → '
    'wait_task (call it again on timeout) → task_files. Returns as '
    'soon as the agent asks a '
    'question, a plan is ready for review, the task finishes '
    '(completed/failed), or it is left waiting — or when the timeout '
    'expires, whichever comes first. Poll with it instead of sleeping: '
    'a call that returns timed_out=true means the task is still '
    'running and waiting is NOT done — call wait_task again with the '
    'same task_id to keep waiting.',
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'timeout_seconds': {
                'type': 'integer',
                'minimum': 1,
                'maximum': MAX_WAIT_SECONDS,
                'description': (
                    'How long to wait, in seconds (default '
                    f'{DEFAULT_WAIT_SECONDS}, max {MAX_WAIT_SECONDS}; a '
                    'larger value is clamped to the max, staying under '
                    'the ~60 s tool timeout common clients enforce).'
                ),
            },
        },
        required=['task_id'],
    ),
    annotations={'readOnlyHint': True},
)
async def wait_task(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    # The dispatcher clamps `timeout_seconds` into 1..MAX_WAIT_SECONDS
    # (a larger ask lands on the max and the result says so).
    timeout = args.get('timeout_seconds') or DEFAULT_WAIT_SECONDS

    # End the request-scoped transaction before waiting. The auth check
    # left a read transaction open, and SQLite (this server's engine)
    # blocks every writer while a reader holds one — a two-minute wait
    # would freeze the whole server. Rolling back releases the
    # connection; the poll loop below uses its own short-lived
    # sessions, so nothing is held between polls either.
    await ctx.db.rollback()

    async with database.async_session() as db:
        task = await db.get(Task, task_id)
        if not task:
            raise task_not_found(task_id)
        start_status = task.status

    deadline = time.monotonic() + timeout
    status = start_status
    pending = None
    pending_image = None
    reason = 'timeout'
    client_gone = False
    # The task we already read. The loop re-reads it (the status may
    # move under us), but the FIRST read is what the result is built
    # from if the wait ends before the first poll — a client that
    # disconnected. Without it the result would carry no guidance at
    # all, which is the one result shape every other path guarantees.
    final_task = task
    # Wake on news, not on motion: a question, a finished task, a plan
    # ready for review, or a task parked on a condition. The transient
    # statuses (pending → queued → running) are progress; returning on
    # them would turn a long-poll into a busy loop.
    while True:
        # The budget is checked BEFORE the iteration's work, not after
        # it: one poll cycle costs a DB read plus two route probes, and
        # with the check last, that work ran past the deadline before
        # the loop noticed (a 1 s wait could answer at 1.6 s+). With it
        # first, the ceiling is honest — the caller re-issues the wait
        # and any news that landed inside the final interval answers
        # instantly on that next call.
        if time.monotonic() >= deadline:
            reason = 'timeout'
            break
        # A dropped client ends the wait instead of polling on: the
        # response will never be read, and the poll would otherwise
        # hold a request slot for up to the full timeout. The reason
        # stays one of the five the contract defines — the client is
        # gone, so there is nobody to tell — and the flag says why.
        if await ctx.request.is_disconnected():
            client_gone = True
            reason = 'timeout'
            break
        async with database.async_session() as db:
            task = await db.get(Task, task_id)
            if not task:
                raise task_not_found(task_id)
            status = task.status
        final_task = task
        pending = await pending_question_for(ctx, task)
        if pending:
            reason = 'question'
            break
        # An image confirm card parks the task agent mid-RUN: the
        # status stays 'running' while a decision is owed, so the wait
        # must look for the card itself (same source guidance uses).
        pending_image = await pending_image_for(ctx, task)
        if pending_image:
            reason = 'needs_operator'
            break
        if status in TERMINAL_STATUSES:
            reason = 'terminal'
            break
        if status in NEEDS_OPERATOR_STATUSES and not schedule_fired(task):
            # `planned` needs an operator — EXCEPT on a schedule-fired
            # task, whose plan is the schedule's frozen one: the queue
            # auto-executes it, so the state is pre-execution, not a
            # checkpoint. Reporting needs_operator there would steer
            # the agent into review_plan, and rejecting that plan
            # swaps in an auto-approved revision (see
            # app/agent_mcp/lifecycle.py _SCHEDULE_FIRED_MEANINGS).
            reason = 'needs_operator'
            break
        if status in WAITING_STATUSES:
            reason = 'waiting'
            break
        # Never sleep past the caller's budget: a fixed interval with
        # a fraction of it left pushed the next deadline check (and
        # its work) past the ceiling.
        remaining = deadline - time.monotonic()
        await asyncio.sleep(max(0.05, min(WAIT_POLL_SECONDS, remaining)))

    guidance = await guidance_for(ctx, final_task)
    result = {
        **guidance,
        'task_id': task_id,
        'status': status,
        'changed': status != start_status,
        'timed_out': reason == 'timeout',
        'reason': reason,
        'client_disconnected': client_gone,
        'pending_question': (
            {
                'request_id': pending.get('request_id'),
                'questions': pending.get('questions', []),
            }
            if pending
            else None
        ),
        # WHAT the needs_operator reason is about, when it is a card
        # and not a plan: kind=image_confirm carries the proposal
        # (image_request(get) has the whole card). A plan review sets
        # no pending block — reason=needs_operator with a planned
        # status already says which checkpoint it is.
        'pending': (
            {
                'kind': 'image_confirm',
                **compact_image_card(pending_image),
            }
            if pending_image
            else None
        ),
    }
    if reason == 'timeout' and not client_gone:
        # Say it in words, not just flags: an agent that stops at the
        # first timed_out wait abandons a task that only needed more
        # calls. The wait ENDED; the task did not.
        result['note'] = (
            'The task is still running and does not need you yet — this '
            'call only ran out of wait time. Call wait_task again with '
            'the same task_id to keep waiting for it.'
        )
    return result


# How long review_plan(approve) waits for the approval to take effect.
# The route launches the executor in the BACKGROUND, and the
# PLANNED → RUNNING transition happens in there — so when the route
# returns, the task is still 'planned'.
APPROVAL_SETTLE_SECONDS = 5.0
APPROVAL_POLL_SECONDS = 0.05


async def _status_after_approval(ctx: McpContext, task_id: str) -> str:
    """The task's status once the approval has taken effect.

    ``execute_plan`` hands the executor to the background, so the task
    is still 'planned' when the route returns. An agent that called
    ``wait_task`` straight afterwards would be told "a plan is ready
    for review" about the plan it had JUST approved — a wrong answer
    that sends it back to a checkpoint it already passed.

    So the approval waits (bounded) for the task to leave 'planned'
    and reports where it got to. If it does not move, the tool says
    so rather than pretending.
    """
    # Release the request session before polling: the route's work is
    # committed, and a second session on the same connection while the
    # request session still holds it is how two sessions end up
    # fighting over one connection (the wait_task poll does the same).
    await ctx.db.rollback()
    deadline = time.monotonic() + APPROVAL_SETTLE_SECONDS
    while True:
        async with database.async_session() as db:
            task = await db.get(Task, task_id)
            if not task:
                raise task_not_found(task_id)
            status = task.status
        if status != TaskStatus.PLANNED or time.monotonic() >= deadline:
            return status
        await asyncio.sleep(APPROVAL_POLL_SECONDS)


@tool(
    'get_pending_questions',
    'Get the question the agent is waiting on, if any. Pass the answers '
    'to answer_question.',
    schema(
        {'task_id': {'type': 'string', 'description': 'The task id.'}},
        required=['task_id'],
    ),
    annotations={'readOnlyHint': True},
)
async def get_pending_questions(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    if not await ctx.db.get(Task, task_id):
        raise task_not_found(task_id)
    pending = await call_route(
        conversation_route.get_pending_questions,
        task_id,
        db=ctx.db,
        _user=ctx.user,
    )
    if pending.get('pending'):
        return {
            'pending': True,
            'source': pending.get('source', 'live'),
            'request_id': pending.get('request_id'),
            'questions': pending.get('questions', []),
        }
    return {'pending': False}


@tool(
    'answer_question',
    'Answer the question the agent asked. Key each answer by the '
    "question's full text (the header or a 1-based index also work) — "
    'the server maps it onto the text the agent reads.',
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'answers': {
                'type': 'object',
                'description': (
                    'Question key -> answer. The answer is the label of '
                    'the chosen option, or free text.'
                ),
                'additionalProperties': {'type': 'string'},
            },
            'request_id': {
                'type': ['string', 'null'],
                'description': (
                    'The request id from get_pending_questions. Omit to '
                    'use the current one.'
                ),
            },
        },
        required=['task_id', 'answers'],
    ),
)
async def answer_question(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    raw_answers = args.get('answers')
    if not isinstance(raw_answers, dict) or not raw_answers:
        raise ToolError(
            'answers is required and must be a non-empty object',
            next_step={
                'tool': 'get_pending_questions',
                'args': {'task_id': task_id},
            },
        )

    task = await ctx.db.get(Task, task_id)
    if not task:
        raise task_not_found(task_id)

    live = await call_route(
        conversation_route.get_pending_questions,
        task_id,
        db=ctx.db,
        _user=ctx.user,
    )
    questions = list(live.get('questions') or [])
    request_id = args.get('request_id') or live.get('request_id')
    if not request_id:
        raise ToolError(
            'No pending question for this task — call '
            'get_pending_questions first.',
            code=ErrorCode.CONFLICT,
            next_step={
                'tool': 'get_pending_questions',
                'args': {'task_id': task_id},
            },
        )

    try:
        mapped = map_answers(raw_answers, questions)
    except UnknownQuestionKey as exc:
        raise ToolError(
            str(exc),
            next_step={
                'tool': 'get_pending_questions',
                'args': {'task_id': task_id},
            },
        ) from exc

    result = await call_route(
        conversation_route.answer_question,
        task_id,
        {'request_id': request_id, 'answers': mapped},
        request=ctx.request,
        db=ctx.db,
        _user=ctx.user,
    )
    fresh = await ctx.db.get(Task, task_id)
    return {
        **(await guidance_for(ctx, fresh) if fresh else {}),
        'ok': True,
        'request_id': request_id,
        'answers': mapped,
        'resumed': bool((result or {}).get('resumed')),
    }


@tool(
    'review_plan',
    'Approve a plan the agent produced, or reject it with feedback so '
    'the agent revises it. Only meaningful while the task is waiting '
    'for plan review. A PLAN IS A HUMAN CHECKPOINT: show the plan to '
    'your own user and approve it only with their go-ahead — unless '
    'they already told you to proceed without asking. That advance '
    'go-ahead approves the plan once it is here; it is never a reason '
    'to create a store-changing task without plan mode. Asking for the '
    'work is not that go-ahead: the plan is where the user first sees '
    'what it will change and spend.',
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'approve': {
                'type': 'boolean',
                'description': (
                    'true executes the plan; false sends it back for revision.'
                ),
            },
            'feedback': {
                'type': ['string', 'null'],
                'description': (
                    'Required when rejecting: what the agent should change.'
                ),
            },
            'profile_id': {
                'type': ['string', 'null'],
                'description': (
                    'AI profile to use. Omitted → your default profile, '
                    'as the web UI does; pass profile_id to choose '
                    'another.'
                ),
            },
        },
        required=['task_id'],
    ),
)
async def review_plan(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    approve = args.get('approve')
    if not isinstance(approve, bool):
        raise ToolError(
            'approve (true/false) is required',
            next_step={'tool': 'get_task', 'args': {'task_id': task_id}},
        )
    approved = approve

    if approved:
        result = await call_route(
            tasks_route.execute_plan, task_id, db=ctx.db, _user=ctx.user
        )
        # Return only once the task has actually left 'planned' (see
        # _status_after_approval) — an approval whose effect is still
        # pending must not look like a plan awaiting review.
        status = await _status_after_approval(ctx, task_id)
        fresh = await ctx.db.get(Task, task_id)
        approved_result = {'action': 'approve', 'status': status}
        if status == TaskStatus.PLANNED:
            approved_result['note'] = (
                'The approval was accepted but the task has not left '
                "'planned' yet — the executor is still starting it."
            )
        return {
            **(result or {}),
            **approved_result,
            # The guidance LAST: it is the task's own status read
            # fresh, and it must not be overwritten by a route's
            # older 'status' field.
            **(await guidance_for(ctx, fresh) if fresh else {}),
        }

    feedback = str(args.get('feedback') or '').strip()
    if not feedback:
        raise ToolError(
            'feedback is required when rejecting a plan',
            next_step={'tool': 'get_task', 'args': {'task_id': task_id}},
        )
    body: dict[str, Any] = {
        'content': feedback,
        'profile_id': (args.get('profile_id') or callers_default_profile(ctx)),
    }
    result = await call_route(
        conversation_route.send_task_message,
        task_id,
        body,
        request=ctx.request,
        db=ctx.db,
        _user=ctx.user,
    )
    fresh = await ctx.db.get(Task, task_id)
    return {
        **(result or {}),
        'action': 'reject',
        **(await guidance_for(ctx, fresh) if fresh else {}),
    }


@tool(
    'stop_task',
    'Stop the agent working on a task. The task ends as failed. On a '
    'task that is not running this is a no-op — the route still '
    'answers ok.',
    schema(
        {'task_id': {'type': 'string', 'description': 'The task id.'}},
        required=['task_id'],
    ),
)
async def stop_task(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    result = await call_route(
        tasks_route.stop_agent, task_id, db=ctx.db, _user=ctx.user
    )
    fresh = await ctx.db.get(Task, task_id)
    return {
        **(result or {'ok': True}),
        **(await guidance_for(ctx, fresh) if fresh else {}),
    }


_RETRY_TASK = (
    'Run a task again from scratch: the plan, the transcript and the '
    'workspace are wiped and the task starts over. An omitted '
    'profile_id uses your default profile, as the web UI does. '
    'retry_task STARTS OVER — it keeps nothing of the previous run — '
    'so use send_message instead to continue the same task.'
)

_RETRY_TASK_CONFIRM = (
    ' In this chat the call only asks the user to confirm (status '
    'needs_confirmation).'
)


def _retry_task_description(caps: Capabilities) -> str:
    return _RETRY_TASK + (_RETRY_TASK_CONFIRM if caps.retry_confirms else '')


@tool(
    'retry_task',
    _retry_task_description,
    schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'profile_id': {
                'type': ['string', 'null'],
                'description': (
                    'AI profile to use. Omitted → your default profile, '
                    'as the web UI does; pass profile_id to choose '
                    'another.'
                ),
            },
        },
        required=['task_id'],
    ),
)
async def retry_task(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    if current_via() == CHAT_BOT and ctx.request is not None:
        # It wipes the task's workspace: the person in the chat decides.
        key = ctx.request.headers.get(chat_words.HEADER, '')
        # Or the user would be promised a card for a task that is not there.
        if await ctx.db.get(Task, task_id) is None:
            raise task_not_found(task_id)
        confirm.request(key, task_id)
        return {
            'status': 'needs_confirmation',
            'note': (
                'The task has NOT been restarted. It starts only if the '
                'user confirms, on the card sent right after your reply. '
                'Tell them it is waiting for their confirmation, not that '
                'it restarted, and end your turn.'
            ),
        }
    # The UI always sends the picker's profile on retry; an omitted
    # profile_id resolves to the caller's default, exactly like the
    # picker's initial value. See callers_default_profile.
    body = RetryRequest(
        profile_id=args.get('profile_id') or callers_default_profile(ctx)
    )
    result = await call_route(
        conversation_route.retry_task, task_id, body, db=ctx.db, _user=ctx.user
    )
    fresh = await ctx.db.get(Task, task_id)
    return {
        **(result or {'ok': True}),
        **(await guidance_for(ctx, fresh) if fresh else {}),
    }


@tool(
    'delete_task',
    'Delete a task and everything under it: its messages, '
    'files and on-disk workspace. A running task must be stopped '
    'first (stop_task). This is the same delete the web UI performs, '
    'so the same rules apply.',
    schema(
        {'task_id': {'type': 'string', 'description': 'The task id.'}},
        required=['task_id'],
    ),
    annotations={'destructiveHint': True},
)
async def delete_task(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    # The ROUTE is idempotent (``{ok: true}`` for a row that is
    # already gone — the store-delete pattern), which is right for a
    # person clicking delete twice and a LIE for an agent that typo'd
    # an id: it would believe it deleted something. The tool answers
    # not_found for a task that does not exist, with the listing that
    # names the real ids.
    if not await ctx.db.get(Task, task_id):
        raise task_not_found(task_id)
    result = await call_route(
        tasks_route.delete_task, task_id, db=ctx.db, _user=ctx.user
    )
    return result or {'ok': True}
