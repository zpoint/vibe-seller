"""Lifecycle guidance for the hosted MCP endpoint.

An external agent sees a bare status string (``planned``,
``waiting``, …) and must know what it means and what it may do
next — in code, not prose. This module is that table:

* :func:`task_guidance` — one ``TaskStatus`` → meaning + the tools
  that make sense right now;
* :func:`plan_guidance` — one ``PlanStatus`` (a Schedule's plan
  lifecycle) → meaning + whether the schedule can fire;
* :func:`render_instructions` — the compact rendering for
  ``initialize.instructions`` (kept under ~400 tokens);
* :func:`render_status_reference` — the generated status section of
  ``agent/skills/vibe-seller/references/status-reference.md``.

The next-actions are DERIVED from the named groups in
``app/task_states.py`` (``STOPPABLE``, ``RETRIABLE``, ``WAKEABLE``,
``ACTIVE``) and the plan gate in ``app/plan_states.py`` / the
schedule routes — the same objects the routes check — so this table
cannot drift from the state machines. The status→meaning maps are
keyed by the enums themselves: a status added without a meaning here
fails ``tests/unit/test_agent_mcp_lifecycle.py`` (exhaustive guard).

Route guards each derivation cites (verified 2026-11-04):

* ``stop_task``     — ``app/routers/tasks.py`` ``stop_agent``:
  ``status not in STOPPABLE`` → the stop is a best-effort no-op, so
  the tool is only named for STOPPABLE states.
* ``retry_task``    — ``app/routers/tasks_conversation.py``
  ``retry_task``: ``status not in RETRIABLE`` → 400.
* ``review_plan``   — ``app/routers/tasks.py`` ``execute_plan``:
  ``status != PLANNED`` → 400, and ``plan is None`` → 400. (Approve
  on a plan-only task freezes the plan onto its schedule —
  ``execute_planned_task`` → ``approve_plan`` →
  ``_commit_plan_proposal``.) NOT named for a schedule-FIRED
  task at ``planned``: its plan is the schedule's frozen one and the
  queue auto-executes it (``task_queue._dispatch``) — a review there
  would discard an already-accepted plan (see
  ``_SCHEDULE_FIRED_MEANINGS``).
* ``answer_question`` — ``app/routers/tasks_conversation.py``
  ``answer_question``: 409 unless a live session or a parked
  question matches — i.e. unless the pending-question flag is set.
* ``delete_task``   — ``app/routers/tasks.py`` ``delete_task`` →
  ``app/task_delete.py``: 409 while the subtree is ACTIVE
  (designing/running); allowed in every other status.
* ``send_message``  — ``send_task_message`` has no status guard;
  named where it is THE move (wake a WAITING task, continue a
  finished one).
* ``wait_task``     — the MCP long-poll; it returns instantly on
  planned/waiting/terminal, so it is only named for in-flight
  states where waiting means something — except a schedule-FIRED
  ``planned``, which is pre-execution (the poll keeps waiting for
  the queue to pick the frozen plan up).
* ``run_schedule``  — ``app/routers/schedules.py``
  ``trigger_schedule``: 409 for a plan-mode schedule unless
  ``plan_status == ready``.
* ``update_schedule`` — PUT is never plan-gated; its ``replan``
  variant needs a plan-mode schedule (``/replan`` 400s otherwise)
  and its ``paused=false`` (resume) variant is 409 unless the plan
  gate is open (``resume_schedule``).
"""

from pathlib import Path

from app.agent_mcp.capabilities import EXTERNAL, Capabilities
from app.models.schedule import Schedule
from app.models.task import Task
from app.plan_states import (
    PlanStatus,
    plan_approved,
    schedule_fires,
)
from app.routers.schedule_planning import schedule_needs_plan
from app.task_states import (
    ACTIVE,
    RETRIABLE,
    STOPPABLE,
    WAKEABLE,
    TaskStatus,
)

# The tool names the endpoint serves. Kept as constants so the
# table, the tests and the schedule tools cannot disagree about a
# spelling.
GET_TASK = 'get_task'
WAIT_TASK = 'wait_task'
GET_PENDING_QUESTIONS = 'get_pending_questions'
ANSWER_QUESTION = 'answer_question'
IMAGE_REQUEST = 'image_request'
REVIEW_PLAN = 'review_plan'
SEND_MESSAGE = 'send_message'
STOP_TASK = 'stop_task'
RETRY_TASK = 'retry_task'
DELETE_TASK = 'delete_task'
TASK_FILES = 'task_files'
LIST_TASKS = 'list_tasks'
LIST_STORES = 'list_stores'
LIST_SCHEDULES = 'list_schedules'
UPDATE_SCHEDULE = 'update_schedule'
RUN_SCHEDULE = 'run_schedule'
REVIEW_SCHEDULE_PLAN = 'review_schedule_plan'
# Statuses where waiting means something: the task may still move on
# its own. wait_task returns IMMEDIATELY on planned (needs_operator),
# waiting, completed and failed, so advising it there would be a
# busy-loop, not guidance. pending/queued are the launcher's
# pre-execution states (STARTABLE covers pending; queued is the task
# queue's park — app/scheduler/task_queue.py).
_IN_FLIGHT = ACTIVE | {TaskStatus.PENDING, TaskStatus.QUEUED}

# The statuses nothing more will change (list_tasks' own inline
# ``terminal`` tuple). app/task_states.py deliberately has no named
# group for these, so it is defined once here, next to its users.
_TERMINAL = {TaskStatus.COMPLETED, TaskStatus.FAILED}

# TaskStatus → what it means. Keyed BY the enum: a new TaskStatus
# member without an entry here fails the exhaustive unit test.
TASK_STATUS_MEANINGS: dict[TaskStatus, str] = {
    TaskStatus.PENDING: (
        'Created; it starts at once on its own (only a task that had to '
        'wait for a free run slot is "queued"). stop_task cancels it '
        'before it starts.'
    ),
    TaskStatus.QUEUED: (
        "Waiting for a free run slot (the store's browser session is "
        'busy); it starts by itself. stop_task cancels it before it '
        'starts.'
    ),
    TaskStatus.DESIGNING: (
        'The agent is writing a plan (read-only); it may ask a question.'
    ),
    TaskStatus.PLANNED: (
        'Plan ready — review_plan approves (executes) or rejects '
        'with feedback (revises). An unreviewed planned task holds '
        "one of the server's agent slots until it is approved, "
        'rejected or stopped — never abandon one. Sending it a '
        'message (send_message) is itself a REJECTION: the message '
        'becomes the re-plan feedback — use review_plan.'
    ),
    TaskStatus.RUNNING: (
        'The agent is executing the task; it may ask a question.'
    ),
    TaskStatus.WAITING: (
        'Parked on child tasks or a wake condition; send_message wakes it.'
    ),
    TaskStatus.COMPLETED: (
        'Done — the result is available. send_message continues it; '
        'retry_task starts over.'
    ),
    TaskStatus.FAILED: (
        'Errored or stopped. retry_task starts over from scratch; '
        'send_message continues it.'
    ),
}

# Plan-only tasks (``is_plan_only``) author a Schedule's plan and
# never execute; where that changes what the status MEANS, it
# overrides the entry above. Only the two statuses a plan-only task
# can present to an operator differ.
_PLAN_ONLY_MEANINGS: dict[TaskStatus, str] = {
    TaskStatus.PLANNED: (
        "Not a normal step: this task only writes its schedule's plan "
        'and goes from designing straight to completed, and the plan '
        "then waits for the owner's approval on the schedule. A task "
        "found here holds one of the server's agent slots — never "
        'abandon one: review_plan hands the plan over, stop_task frees '
        'the slot.'
    ),
    TaskStatus.COMPLETED: (
        "Done — it wrote its schedule's plan; nothing was executed. "
        'The plan now waits for approval on the schedule '
        '(review_schedule_plan); asking for changes there starts a '
        'new planning run.'
    ),
}

# Schedule-FIRED tasks (``schedule_id`` set and NOT ``is_plan_only``):
# the plan on the row is the schedule's FROZEN plan, pre-seeded at fire
# time (``trigger_schedule`` / the cron path), and the queue
# auto-executes it (``task_queue._dispatch`` routes on ``task.plan``).
# The one status where that changes what the operator should do is
# ``planned``: the plan was already accepted when the schedule was
# armed, so an interactive review would be wrong — and acting on it is
# worse: rejecting (or sending any message) discards the approved plan
# and re-plans with AUTO-approval (``_follow_up_auto_approve`` is true
# for every task with a ``schedule_id``).
_SCHEDULE_FIRED_MEANINGS: dict[TaskStatus, str] = {
    TaskStatus.PLANNED: (
        "Running its schedule's APPROVED plan — it starts on its own; "
        'wait_task follows it. The plan was approved on the schedule, '
        'so review_plan is not offered — rejecting or messaging the '
        'task would throw that approved plan away. Do not.'
    ),
}

# PlanStatus → what it means for the Schedule that carries it. Every
# entry must address firing in plain words: an external agent that
# reports "scheduled" for a schedule that cannot fire is the exact
# failure this table exists to prevent.
PLAN_STATUS_MEANINGS: dict[PlanStatus, str] = {
    PlanStatus.NONE: (
        'Auto schedule (no plan review) — every fire runs its prompt '
        'directly, on its cron unless paused.'
    ),
    PlanStatus.PLANNING: (
        'Plan review is on: a plan-only task is writing the plan '
        '(wait_task on plan_task_id follows it). It cannot fire until '
        'a human approves a plan; if an earlier plan was approved, '
        'that one keeps firing meanwhile.'
    ),
    PlanStatus.PENDING_APPROVAL: (
        'The plan is written and WAITS FOR APPROVAL (proposed_plan); '
        'it cannot fire until approved. Show the plan to your user, '
        'then review_schedule_plan approves it or sends it back with '
        'their requested changes. The server never approves on its '
        'own and the wait never expires.'
    ),
    PlanStatus.READY: (
        'Plan approved by a human — the schedule WILL fire it on its '
        'cron (unless it is paused). review_schedule_plan with '
        'feedback revises it; the approved plan keeps firing meanwhile.'
    ),
    PlanStatus.FAILED: (
        'The planning run failed or its agent died (plan_error says '
        'why); re-plan to try again (update_schedule replan=true). It '
        'cannot fire unless an earlier plan was approved, which keeps '
        'firing.'
    ),
}

# ``none`` on a schedule that DOES owe a plan (only reachable by
# hand-edited rows — creation forces ``planning``) means something
# different from the system-schedule ``none``.
_NEEDS_PLAN_NONE_MEANING = (
    'Plan review is on but no plan has been written yet; re-plan '
    '(update_schedule replan=true) to write one. It cannot fire.'
)

# ``planning`` on a schedule whose planning task has already ENDED
# (failed or stopped): the row lags reality until the plan reaper
# reconciles it (minutes). Telling the agent "a plan-only task is
# authoring the plan" here would point it at a planner that no longer
# exists.
_DEAD_PLANNER_MEANING = (
    'The planning task already ended (failed or stopped) before a '
    'plan froze — the schedule has not reconciled it yet. Nothing is '
    'coming: replan (update_schedule replan=true) starts a fresh '
    'planner. It cannot fire.'
)

# A status the enum does not know (only reachable by a hand-edited
# row). Reported as-is instead of raising: one bad row must not
# make a whole listing fail.
_UNKNOWN_STATUS_MEANING = (
    'Unrecognised status — read the task detail before acting on it.'
)
_UNKNOWN_PLAN_MEANING = (
    'Unrecognised plan status — the schedule will not fire until it is '
    're-planned.'
)


def _task_next_actions(
    status: TaskStatus,
    *,
    has_pending_question: bool,
    has_plan: bool,
    has_active_descendant: bool = False,
    has_pending_image: bool = False,
    schedule_fired: bool = False,
    has_files: bool = False,
) -> list[str]:
    """The tools that make sense right now, best first.

    Derived from the same groups the routes check (see the module
    docstring for the citation per tool) — never a per-status list.
    ``schedule_fired`` marks a task whose plan is its schedule's
    frozen plan (see ``_SCHEDULE_FIRED_MEANINGS``): the auto-executed
    ``planned`` state offers wait_task (it moves on its own) instead
    of review_plan (the plan is already accepted — and rejecting it
    would swap in an auto-approved revision).
    ``has_files`` resolves the one COMPLETED-task question that had
    no answer before: whether there is output to fetch. When there
    is, ``task_files`` leads — half of task-creating runs never
    fetched the files, because nothing ever pointed at them.
    """
    actions: list[str] = []
    if status is TaskStatus.COMPLETED and has_files:
        actions.append(TASK_FILES)
    if has_pending_question:
        # answer_question 409s without one; the companion read is how
        # the caller gets the exact question text to key the answer.
        actions += [GET_PENDING_QUESTIONS, ANSWER_QUESTION]
    if has_pending_image:
        # A pending image card is the OTHER operator flag: the task
        # agent's generate call is parked on a human decision
        # (app/routers/vision.py generate_task_image blocks on a
        # future until confirm/cancel). image_request(get) is the read
        # that names the card; confirm/cancel resolve it.
        actions.append(IMAGE_REQUEST)
    if status == TaskStatus.PLANNED and has_plan and not schedule_fired:
        # execute_plan: PLANNED + a plan (both guards). A schedule-
        # fired planned task is NOT this shape: its plan is the
        # schedule's frozen one and the queue executes it without a
        # review (see _SCHEDULE_FIRED_MEANINGS).
        actions.append(REVIEW_PLAN)
    if status in WAKEABLE or status in _TERMINAL:
        # send_task_message wakes a WAITING task, continues a
        # finished one. No status guard exists; named where it is
        # the move.
        actions.append(SEND_MESSAGE)
    if status in _IN_FLIGHT or (
        schedule_fired and status is TaskStatus.PLANNED
    ):
        # A schedule-fired task at `planned` is a PRE-execution state
        # (the queue has not picked it up yet), not a checkpoint —
        # wait_task blocks until it starts, exactly like pending.
        actions.append(WAIT_TASK)
    if status in STOPPABLE:
        actions.append(STOP_TASK)
    if status in RETRIABLE:
        actions.append(RETRY_TASK)
    if status not in ACTIVE and not has_active_descendant:
        # delete route: 409 while ANY task in the SUBTREE is ACTIVE.
        # The guard is a property of the tree, not of this row — a
        # parent that failed while a child still runs cannot be
        # deleted, so it must not be named here. The tool layer
        # resolves the flag (app/agent_mcp/support.py) with the
        # route's own query.
        actions.append(DELETE_TASK)
    return actions


def schedule_fired(task) -> bool:
    """Whether *task* runs its schedule's FROZEN plan (a fire).

    True for tasks with a ``schedule_id`` that are NOT plan-only
    authors and whose plan is approved: the queue executes it. (A fire
    whose plan the user asked to change awaits review like any task.)
    The one guidance consequence is at ``planned`` (see
    ``_SCHEDULE_FIRED_MEANINGS``).
    """
    return (
        bool(getattr(task, 'schedule_id', None))
        and not bool(getattr(task, 'is_plan_only', False))
        and plan_approved(task)
    )


def task_guidance(
    task: Task,
    *,
    has_pending_question: bool,
    has_active_descendant: bool = False,
    has_pending_image: bool = False,
    has_files: bool = False,
) -> dict:
    """Meaning + next actions for a task's current status.

    ``has_pending_question`` is the flag the tool layer already
    computes (live session question, or one parked on a WAITING
    task) — a pending question is a flag on an active state, not a
    status.

    ``has_pending_image`` is its sibling: the task agent proposed an
    image and its generate call is parked on a confirm card
    (``app/routers/vision.py``). Also a flag, never a status.

    ``has_active_descendant`` is the other flag: the DELETE guard is
    about the task's SUBTREE (app/task_delete.py refuses while any
    task in the tree is ACTIVE), so a parent whose child still runs
    must not be offered ``delete_task``. The tool layer resolves it
    with the route's own query.

    ``has_files`` is the COMPLETED-task flag: the task produced
    files, so ``task_files`` leads the next actions (the tool layer
    resolves it with the task-files route's own walk).

    Two task shapes re-read a status through their own lens, both
    derived from the row (no extra flags): a PLAN-ONLY task
    (``is_plan_only``) authored a schedule's plan and never executes;
    a SCHEDULE-FIRED task (``schedule_id`` set, not plan-only) runs
    the schedule's frozen plan without an interactive review.

    A status the enum does not know is reported as-is with a
    "look at it" meaning rather than raising: one hand-edited row
    must not make a whole task listing fail.
    """
    try:
        status = TaskStatus(task.status)
    except ValueError:
        return {
            'status': str(task.status),
            'status_meaning': _UNKNOWN_STATUS_MEANING,
            'next_actions': [GET_TASK],
        }
    plan_only = bool(getattr(task, 'is_plan_only', False))
    fired = schedule_fired(task)
    meaning = (
        (_PLAN_ONLY_MEANINGS.get(status) if plan_only else None)
        or (_SCHEDULE_FIRED_MEANINGS.get(status) if fired else None)
        or TASK_STATUS_MEANINGS[status]
    )
    return {
        'status': status.value,
        'status_meaning': meaning,
        'next_actions': _task_next_actions(
            status,
            has_pending_question=has_pending_question,
            has_plan=task.plan is not None,
            has_active_descendant=has_active_descendant,
            has_pending_image=has_pending_image,
            schedule_fired=fired,
            has_files=has_files,
        ),
    }


def _plan_next_actions(
    is_active: bool,
    plan_status: PlanStatus,
    needs_plan: bool,
    gate_open: bool,
    planner_terminal: bool = False,
) -> list[str]:
    """The tools that make sense for a schedule in this plan state.

    ``gate_open`` is :func:`app.plan_states.schedule_fires` for the
    schedule (the same rule ``trigger_schedule`` / ``resume_schedule``
    check): run_schedule is named only when it would be accepted.

    * ``pending_approval`` — ``review_schedule_plan`` leads: a human
      decision is the only thing that moves it.
    * ``planning`` — follow the planner (``wait_task`` /
      ``get_task``); a planner that already ended means re-plan
      (``update_schedule``) instead — waiting would wait on nothing.
    * ``failed`` / ``stale`` / a review schedule with no plan —
      ``update_schedule`` (replan).
    * gate open — ``run_schedule`` (and, when paused, resume first:
      run_schedule fires a paused schedule too).
    """
    actions: list[str] = []
    if needs_plan and plan_status == PlanStatus.PENDING_APPROVAL:
        actions.append(REVIEW_SCHEDULE_PLAN)
    elif needs_plan and plan_status == PlanStatus.PLANNING:
        if planner_terminal:
            return [UPDATE_SCHEDULE]
        actions += [WAIT_TASK, GET_TASK]
    elif needs_plan and plan_status != PlanStatus.READY:
        actions.append(UPDATE_SCHEDULE)
    if gate_open:
        if not is_active and UPDATE_SCHEDULE not in actions:
            # PAUSED: resume leads. run_schedule fires a paused
            # schedule DESPITE the pause.
            actions.append(UPDATE_SCHEDULE)
        actions.append(RUN_SCHEDULE)
    return actions


def plan_guidance(
    schedule: Schedule, *, planner_terminal: bool = False
) -> dict:
    """Meaning + fire-ability + next actions for a schedule's plan.

    ``fires`` answers "will this schedule fire as things stand?":
    the plan gate must be open AND the schedule must be active. A
    paused ready schedule reports ``fires: false`` — anything else
    and an external agent reports "scheduled" for a schedule that
    will never run.

    ``planner_terminal`` is resolved by the tool layer from the
    schedule's own planning task (``current_planning_task_id``): a
    FAILED or stopped planner under a row that still says
    ``planning`` is the reaper's reconciliation window (up to ~5
    minutes), and the guidance for it is replan — not "wait for the
    planner", which would be waiting on nothing.

    A plan status the enum does not know is treated as NOT ready
    (gate closed) rather than raising: one hand-edited row must not
    make a whole schedule listing fail.
    """
    needs_plan = schedule_needs_plan(schedule)
    raw = str(schedule.plan_status or PlanStatus.NONE)
    try:
        plan_status = PlanStatus(raw)
    except ValueError:
        return {
            'plan_status': raw,
            'plan_status_meaning': _UNKNOWN_PLAN_MEANING,
            'fires': False,
            'next_actions': [UPDATE_SCHEDULE],
        }
    if plan_status == PlanStatus.NONE and needs_plan:
        meaning = _NEEDS_PLAN_NONE_MEANING
    elif plan_status == PlanStatus.PLANNING and planner_terminal:
        meaning = _DEAD_PLANNER_MEANING
    else:
        meaning = PLAN_STATUS_MEANINGS[plan_status]
    gate_open = schedule_fires(schedule)
    return {
        'plan_status': plan_status.value,
        'plan_status_meaning': meaning,
        'review_plan': needs_plan,
        'fires': bool(schedule.is_active) and gate_open,
        'next_actions': _plan_next_actions(
            bool(schedule.is_active),
            plan_status,
            needs_plan,
            gate_open,
            planner_terminal=planner_terminal,
        ),
    }


def render_instructions(caps: Capabilities = EXTERNAL) -> str:
    """The ``initialize.instructions`` lifecycle block (< ~400 tokens).

    The full status vocabulary is named, so a client that shows the
    instructions gives the model every word even if it never reads a
    ``status_meaning`` field — but the per-status detail is NOT
    repeated here: every tool result carries ``status_meaning`` and
    ``next_actions``, so this block keeps only the rules an agent
    cannot learn from a result (the ones pinned by
    ``test_agent_mcp_lifecycle.py``). A sentence that depends on what
    the client can do (wait in a loop, open an image proposal, decide
    a schedule plan, ask what waits for a human) is composed from
    *caps*; every other rule is shared.
    """
    wait_part = (
        'Follow live tasks with wait_task (not get_task polling); '
        'every result carries status_meaning and next_actions — '
        'trust them. '
        if caps.waits
        else 'Every result carries status_meaning and next_actions — '
        'trust them. '
    )
    image_part = (
        'An image proposal parks the agent: needs_operator '
        'pending.kind=image_confirm → image_request. '
        if caps.images
        else ''
    )
    plan_part = (
        'review_plan=true adds planning → pending_approval (waits '
        'for a human, never expires; show proposed_plan, then '
        'review_schedule_plan) → ready (fires); failed/stale: '
        're-plan.'
        if caps.schedule_admin
        else 'review_plan=true adds planning → pending_approval (a '
        'human approves it on the schedule page; it never expires) '
        '→ ready (fires); failed/stale: re-plan.'
    )
    attention_part = (
        ' get_attention lists what waits for a human.' if caps.attention else ''
    )
    return (
        'Task lifecycle: pending → queued → designing → planned → '
        'running → waiting → completed/failed. '
        f'{wait_part}Non-obvious rules: answer_question is keyed by '
        'the full question text as returned; a planned task holds an '
        'agent slot until approved, rejected or stopped — never '
        'abandon one, and a message to it is itself a rejection; a '
        'schedule-fired task auto-runs its approved plan — never '
        'review or message it; retry_task starts over (the workspace '
        'is wiped), send_message continues. '
        f'{image_part}Schedules are auto by default (plan none: every '
        f'fire runs the prompt); {plan_part}{attention_part}'
    )


# ── Generated skill reference ────────────────────────────────

FLOWS_MARKER_BEGIN = '<!-- lifecycle:begin -->'
FLOWS_MARKER_END = '<!-- lifecycle:end -->'
FLOWS_PATH = Path('agent/skills/vibe-seller/references/status-reference.md')


def _plan_fires_note(schedule_active: bool, gate_open: bool) -> str:
    if not gate_open:
        return 'no (plan gate)'
    return 'yes' if schedule_active else 'no (paused)'


def render_status_reference() -> str:
    """The generated status section for ``status-reference.md``.

    Regenerate with ``python -m app.agent_mcp.lifecycle``. A unit
    test compares the file against this rendering, so the skill
    cannot drift from the table.
    """
    lines = [
        '## Status reference',
        '',
        'Generated from `app/agent_mcp/lifecycle.py` — do not edit',
        'between the `lifecycle` markers; run',
        '`python -m app.agent_mcp.lifecycle` to regenerate.',
        '',
        'What each status means, and which tools make sense in it. A',
        'pending question overrides everything: `wait_task` returns',
        '`reason=question`, then `get_pending_questions` →',
        '`answer_question` — it is a flag on an active state, not a',
        'status. A pending image proposal is the sibling flag:',
        'the agent proposed an image and its generate call is parked',
        'on a confirm card; `wait_task` returns',
        '`reason=needs_operator` with `pending.kind=image_confirm`,',
        'then `image_request` (get, then confirm or cancel).',
        '',
        'The table shows the tools for a task with nothing running',
        'under it. `delete_task` is also a property of the SUBTREE:',
        'the route refuses it while any task in the tree is running',
        '("stop them first"), so a parent with a live child is not',
        'offered it. `task_files` leads the completed row only when',
        'the task produced files — a completed task with no files',
        'does not offer it.',
        '',
        '### Task statuses',
        '',
        '| Status | Meaning | Next tools |',
        '| --- | --- | --- |',
    ]
    for status in TaskStatus:
        actions = ', '.join(
            _task_next_actions(
                status,
                has_pending_question=False,
                has_plan=True,
                # The completed row shows the with-files shape: the
                # files exist in the common case, and the note below
                # says the tool appears only then.
                has_files=status is TaskStatus.COMPLETED,
            )
        )
        lines.append(
            f'| `{status.value}` | {TASK_STATUS_MEANINGS[status]} | '
            f'`{actions}` |'
        )
    lines += [
        '',
        "A plan-only task (one authoring a schedule's plan) reads",
        'differently at the two statuses that matter:',
        '',
    ]
    for status, meaning in _PLAN_ONLY_MEANINGS.items():
        lines.append(f'- `{status.value}` — {meaning}')
    lines += [
        '',
        'A task FIRED by its schedule (schedule_id set) runs the',
        'frozen plan without a review:',
        '',
    ]
    for status, meaning in _SCHEDULE_FIRED_MEANINGS.items():
        lines.append(f'- `{status.value}` — {meaning}')
    lines += [
        '',
        '### Schedule plan statuses',
        '',
        'Shown for an active schedule; a paused one fires in no plan',
        'status.',
        '',
        '| Plan status | Meaning | Fires? | Next tools |',
        '| --- | --- | --- | --- |',
    ]
    for plan_status in PlanStatus:
        # ``none`` renders as the auto-schedule shape (no plan
        # review). The review rows show a schedule with no earlier
        # approved plan; one that has one keeps firing it.
        needs_plan = plan_status is not PlanStatus.NONE
        gate_open = (not needs_plan) or plan_status == PlanStatus.READY
        actions = ', '.join(
            _plan_next_actions(True, plan_status, needs_plan, gate_open)
        )
        fires = _plan_fires_note(True, gate_open)
        lines.append(
            f'| `{plan_status.value}` | '
            f'{PLAN_STATUS_MEANINGS[plan_status]} | {fires} | '
            f'`{actions}` |'
        )
    lines += [
        '',
        'Review rows assume no earlier approved plan; a schedule that',
        'has one keeps firing it while a revision is planned, waits',
        'for approval or fails. A paused schedule resumes',
        '(`update_schedule`) once it can fire — resuming a review',
        'schedule with no approved plan is refused.',
    ]
    return '\n'.join(lines)


def regenerate_flows_section(repo_root: Path | None = None) -> Path:
    """Rewrite the generated section of ``status-reference.md`` in place.

    Returns the path written. The content between the markers is
    replaced wholesale; everything outside them is preserved.
    """
    root = repo_root or Path(__file__).resolve().parents[2]
    path = root / FLOWS_PATH
    text = path.read_text(encoding='utf-8')
    begin = text.index(FLOWS_MARKER_BEGIN) + len(FLOWS_MARKER_BEGIN)
    end = text.index(FLOWS_MARKER_END)
    updated = (
        text[:begin] + '\n\n' + render_status_reference() + '\n\n' + text[end:]
    )
    path.write_text(updated, encoding='utf-8')
    return path


if __name__ == '__main__':  # pragma: no cover
    import sys

    written = regenerate_flows_section()
    sys.stdout.write(f'regenerated {written}\n')


__all__ = [
    'FLOWS_MARKER_BEGIN',
    'FLOWS_MARKER_END',
    'FLOWS_PATH',
    'PLAN_STATUS_MEANINGS',
    'TASK_STATUS_MEANINGS',
    'plan_guidance',
    'regenerate_flows_section',
    'render_instructions',
    'render_status_reference',
    'schedule_fired',
    'task_guidance',
]
