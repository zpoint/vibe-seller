"""A failed store-browser start, surfaced as a typed task failure.

The contract (incident 97db66d2, extended after a Ziniao 2FA refusal
reached an agent as a bare 500 and it improvised): EVERY failed store
browser start answers a typed body — the stable ``code`` plus the
message and hint — and, once the browser layer's own bounded recovery
has given up, is recorded on the task (error + category), stops the
agent and ends the task FAILED. The failure card and its
「如何解决 ↗」 docs link render, and the agent never gets a turn to
work around a browser it does not have.

A failure with no finer type (a backend outside the inject taxonomy,
e.g. most Ziniao refusals) is typed ``BROWSER_START_FAILED`` carrying
its message. Busy (503), no answer and TRANSIENT codes are the
wrapper's in-layer retries: it asks for one more run the first time
its start phase ends that way, and the second time in a row reports
it here (``X-Vibe-Start-Gave-Up: <code>``), which ends the task. The
wrapper also names each POST's remaining wait
(``X-Vibe-Start-Budget``) so the route answers before it gives up —
see :func:`start_wait_budget` and ``app/browser/wrapper_start.py``.

This module owns the task layer of that contract: the typed body
shapes, and the guard that decides which task a terminal failure may
end. The browser layer (the taxonomy) lives in
:mod:`app.browser.inject.errors`; the wrapper line the agent reads is
generated in :mod:`app.browser.wrapper`. The terminal write itself is
NOT done here — both this path and the user's Stop go through the one
external-stop writer, :func:`app.task_finalize.stop_as_failed`.
"""

import logging

from fastapi import HTTPException, Request

from app.browser.inject.errors import (
    BrowserBusy,
    BrowserStartFailed,
    CdpUnreachable,
    ClientNotRunning,
    InjectError,
    is_terminal,
)
from app.browser.launch_guards import BrowserBusyError
from app.browser.ziniao_startup import ZiniaoAccountConflictError
from app.database import async_session
from app.models.task import Task
from app.task_finalize import stop_as_failed
from app.task_states import TaskStatus, can_transition

logger = logging.getLogger(__name__)

#: Stable marker in the server log for "a terminal browser-start
#: failure ended a task". The tier-1 e2e asserts on this line.
TERMINAL_STOP_LOG_MARKER = 'terminal browser-start failure'


def error_body(exc: InjectError) -> dict:
    """The HTTP error detail for a failed browser start.

    Carries the stable ``code`` (what the wrapper's typed line and the
    docs-link mapping key on), the message and the operator hint.
    """
    return {'code': exc.code, 'message': str(exc), 'hint': exc.hint}


def typed_error_text(exc: InjectError) -> str:
    """The task-error text: the message prefixed with its stable code.

    ``UnsupportedKernel`` already prefixes its own code (its ``__str__``
    is what the UI's docs mapping matches), so it is never re-prefixed.
    """
    text = str(exc)
    prefix = f'[{exc.code}]'
    return text if text.startswith(prefix) else f'{prefix} {text}'


def category_for(exc: InjectError) -> str:
    """The task's ``error_category``: the stable code, snake-cased.

    The frontend maps this (not prose) to the docs topic —
    ``TASK_ERROR_HELP`` in ``frontend/src/lib/docsHelp.ts``.
    """
    return exc.code.lower()


def _header(request: Request | None, name: str) -> str:
    # The operator MCP calls the route with NO request at all.
    return (request.headers.get(name, '') if request else '').strip()


#: Seconds the route keeps back from the wrapper's announced wait
#: (``X-Vibe-Start-Budget``) to build and send its answer, so a busy
#: answer arrives before the wrapper's curl gives up (HTTP 000).
ANSWER_MARGIN_S = 5.0


def start_wait_budget(request: Request | None) -> float | None:
    """How long this start may WAIT (Ziniao coming up + launch lock).

    The wrapper says how long its POST will wait for the answer
    (``X-Vibe-Start-Budget``, seconds); the route waits at most that
    minus :data:`ANSWER_MARGIN_S`, so a busy store answers 503 in time
    instead of the wrapper hitting HTTP 000. None (no or a bad header:
    the UI, the operator MCP) leaves the server's own
    ``VIBE_BROWSER_LOCK_WAIT_S``. Only waits are capped: a launch that
    has begun is never cut short, and one that outlives the call goes
    on, so the wrapper's next call finds the browser up.
    """
    raw = _header(request, 'X-Vibe-Start-Budget')
    try:
        budget = float(raw)
    except ValueError:
        return None
    if budget != budget or budget <= 0:  # NaN, zero or negative
        return None
    return max(budget - ANSWER_MARGIN_S, 1.0)


def reported_gave_up(request: Request | None) -> InjectError | None:
    """The wrapper's report that its start did not come up twice in a row.

    Two start phases in a row ended with the browser still busy, a
    TRANSIENT code, or no answer at all (HTTP 000). The wrapper reports
    it through this same route (``X-Vibe-Start-Gave-Up: <last code>``),
    which answers it like a failure on a final attempt — typed, task
    ended — without starting anything. Like ``X-Vibe-Task`` it only
    ever selects this store's own live run.
    """
    code = _header(request, 'X-Vibe-Start-Gave-Up')
    if not code:
        return None
    what = 'The store browser did not start in two calls in a row'
    if code == BrowserBusy.code:
        return BrowserBusy(
            f'{what}: the store was busy with another launch (or the '
            f'client was still starting) for both.'
        )
    if code == ClientNotRunning.code:
        return ClientNotRunning(f'{what}: the browser client was not running.')
    if code == CdpUnreachable.code:
        return CdpUnreachable(f'{what}: the browser did not answer (CDP).')
    return BrowserStartFailed(
        f'{what}: the start call got no answer from the server (HTTP 000).'
    )


async def answer_start_failure(
    exc: Exception,
    *,
    store,
    request: Request | None,
    final: bool = False,
) -> HTTPException:
    """Type one failed start, end the task it served, build the answer.

    ``store`` is the :class:`~app.models.store.Store` being started.
    The wrapper names the task it serves (``X-Vibe-Task``); a UI-driven
    or operator-MCP start sends none and only gets the typed body.
    ``final`` is set for the wrapper's give-up report: busy and
    TRANSIENT failures end the task only then — before it they are the
    wrapper's own retries.
    """
    status = 500
    if isinstance(exc, BrowserBusyError):
        # In-layer: the wrapper re-POSTs on 503 while its budget lasts.
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, BrowserBusy):
        typed: InjectError = exc
        status = 503
    elif isinstance(exc, ZiniaoAccountConflictError):
        typed = BrowserStartFailed(str(exc))
        status = 409
    elif isinstance(exc, InjectError):
        typed = exc
    else:
        typed = BrowserStartFailed(f'Failed to start browser: {exc}')
    task_id = _header(request, 'X-Vibe-Task')
    if task_id and is_terminal(typed, final=final):
        await fail_task_for_start_error(task_id, typed, store.id, store.name)
    return HTTPException(status_code=status, detail=error_body(typed))


async def fail_task_for_start_error(
    task_id: str,
    exc: InjectError,
    store_id: str,
    store_name: str,
) -> bool:
    """End a task FAILED for a terminal browser-start failure.

    The task id arrives in a request HEADER the wrapper sends — which
    an agent can send too, with any value, since the wrapper's
    credentials live in its env. So the header only SELECTS a task;
    it can never make the route fail one that is not already this
    store's own live agent run: the task must exist, be RUNNING or
    DESIGNING (a QUEUED, PLANNED or WAITING task is waiting for its
    turn or a person, not for a browser — and the state machine
    would allow FAILED from those, so this is an explicit check, not
    ``can_transition`` alone), and belong to THIS store. Anything
    else is ignored — the typed error still answers.

    The selected task is then ended through the ONE external-stop
    writer (:func:`app.task_finalize.stop_as_failed`) — the same one
    the user's Stop route uses, not a second copy of its block.
    """
    error = typed_error_text(exc)
    async with async_session() as db:
        task = await db.get(Task, task_id)
        if (
            task is None
            or task.store_id != store_id
            or task.status not in (TaskStatus.RUNNING, TaskStatus.DESIGNING)
            or not can_transition(task.status, TaskStatus.FAILED)
        ):
            return False
    stopped = await stop_as_failed(task_id, error, category_for(exc))
    if stopped:
        logger.warning(
            '%s: task %s (store %s) ended FAILED — %s. '
            'The agent was stopped: this error needs the operator, '
            'not the agent.',
            TERMINAL_STOP_LOG_MARKER,
            task_id,
            store_name,
            error,
        )
    return stopped
