"""A run nobody is watching never waits on a human.

A scheduled run fires on its own, at night, with no one at the screen:
a question it asks can only be answered hours later, if at all. Before
this rule an unattended email-triage run asked whether to update a
shared skill, waited 31 hours holding an agent slot, and the scheduled
syncs behind it missed two days. ``VIBE_QUESTION_ANSWER_TIMEOUT_S``
bounds every question; this decides that a scheduled run's question is
not asked at all — the hook declines it at once, and the agent decides
for itself and lists what it would have asked in its result.

A sub-task of a scheduled run has no ``schedule_id`` of its own, but
nobody is watching it either: ``Task.parent_unattended`` carries the
fact, set when the sub-task is created.

The plan-authoring run of a schedule (``is_plan_only``) is exempt: the
user has just created the schedule and is reviewing its plan, so a
question there has someone to answer it.
"""

import json
import logging
from typing import Literal

from app.ai.claude_backend_utils import parse_wait_condition
from app.database import async_session
from app.models.task import Task
from app.task_outcome import TaskOutcome, apply_outcome, resolve_outcome

logger = logging.getLogger(__name__)

QuestionPolicy = Literal['ask', 'decline']

# Prefix of the caveat `note_dropped_wait` appends. Matched by prefix,
# never by whole text, so the once-guard survives wording tweaks.
DROPPED_WAIT_MARK = 'wait-condition 未生效 / wait not applied:'

UNATTENDED_QUESTION_DENY = (
    'Nobody is watching this run: it was started by a schedule, so a '
    'question cannot be answered. Do not ask again. Decide yourself — '
    'take the option you would recommend; when unsure take the safest one '
    '(the one that changes nothing, spends nothing and can be undone); if '
    'no option is safe without a person, skip that step. Finish the rest '
    'of the task. In your final result, add an "Open questions" section '
    'listing each question you would have asked, the option you took, and '
    'why. Do not end the run waiting for a reply either (no wait-condition '
    'for a person): finish it with that result.'
)


def policy_for(task: Task | None) -> QuestionPolicy:
    """``decline`` for a scheduled fire and its sub-tasks, else ``ask``."""
    if task is None or task.is_plan_only:
        return 'ask'
    if task.schedule_id or task.parent_unattended:
        return 'decline'
    return 'ask'


async def question_policy(task_id: str) -> QuestionPolicy:
    """The policy for *task_id*'s row. Any read failure asks — the
    answer timeout still bounds that wait."""
    try:
        async with async_session() as db:
            return policy_for(await db.get(Task, task_id))
    except Exception:
        return 'ask'


def may_wait_on_a_person(task: Task | None) -> bool:
    """Whether *task* may end in WAITING for a person's reply.

    AskUserQuestion is one way to wait on a person; the others park
    the finished run in WAITING with ``check_strategy: manual`` — the
    agent signalling a wait-condition, incomplete todos, a prose
    question. Observed: a scheduled run whose question was declined
    then signalled ``wait-condition`` "waiting for your choice" and
    parked anyway. A scheduled fire completes with its result instead;
    its open questions are in that result.
    """
    return policy_for(task) == 'ask'


def waits_on_a_person(condition: dict | None) -> bool:
    """A wait only a person's reply ends (not an email or an event)."""
    return bool(condition) and (
        condition.get('check_strategy', 'manual') == 'manual'
    )


def agent_wait_condition(task: Task | None, text: str) -> dict | None:
    """The wait-condition the agent signalled in *text*, if it may wait.

    A scheduled fire's wait for a person is dropped — the run completes
    — while its waits on outside events (email, a case reply) stand.
    """
    condition = parse_wait_condition(text or '')
    if waits_on_a_person(condition) and not may_wait_on_a_person(task):
        logger.info(
            'Task %s: scheduled run signalled a wait for a person — '
            'completing instead (nobody to reply)',
            task.id[:8],
        )
        return None
    return condition


def wait_signal_in(text: str) -> bool:
    """Whether any line of *text* opens a wait-condition block.

    Matches the two accepted shapes' opening lines — a bare
    ``wait-condition`` line or a fenced one — so a result that merely
    mentions a wait in prose does not count. Public: the submission
    gate reads it to tell "a wait was meant" from "a wait was
    mentioned" before spending its round.
    """
    for line in (text or '').splitlines():
        stripped = line.strip()
        if stripped == 'wait-condition' or stripped.startswith(
            '```wait-condition'
        ):
            return True
    return False


def _gaps(task) -> tuple[str, ...]:
    """The caveat list already on *task*'s row, if any."""
    raw = getattr(task, 'review_gaps', None)
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(g) for g in parsed if str(g).strip())


def note_dropped_wait(task, text: str) -> TaskOutcome | None:
    """One visible caveat when a wait signal could not be parsed.

    The agent ended its result with a wait-condition marker the parser
    could not read — a broken fence, a missing ``reason``. Before this,
    the run just completed and the wait was dropped with nobody told:
    not the agent, not the user, not an external client following the
    task. Appends ONE caveat to the row (idempotent — finalizers run
    more than once) and returns the re-resolved outcome so the caller's
    terminal verdict delivers it; None when nothing was added.

    A wait the waiting policy itself drops (a scheduled run completing
    instead of waiting on a person) never reaches the caveat: its block
    parses, and that drop is that policy's own, already logged.
    """
    if not text or parse_wait_condition(text) is not None:
        return None
    if not wait_signal_in(text):
        return None
    gaps = _gaps(task)
    if any(gap.startswith(DROPPED_WAIT_MARK) for gap in gaps):
        return None
    logger.warning(
        'Task %s: the result carries a wait-condition the parser could '
        'not read — the wait is dropped, a caveat is attached',
        getattr(task, 'id', '?'),
    )
    caveat = (
        f'{DROPPED_WAIT_MARK} '
        '等待没有生效：结果里的等待设置无法识别，任务已按完成处理。'
        '如果还需要等待，给任务发条消息，让它重新设置。 / The wait '
        "wasn't set up: the wait setting in the result couldn't be "
        'read, so the task finished. To keep waiting, message the '
        'task to set it up again.'
    )
    task.review_gaps = json.dumps([*gaps, caveat], ensure_ascii=False)
    outcome = resolve_outcome(task)
    apply_outcome(task, outcome)
    return outcome
