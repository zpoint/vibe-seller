import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import enum
import json
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app import ads_notes_contract, knowledge_contract, vision
from app.custom_mcp import load_prompt_servers, prompt_note
from app.database import async_session
from app.email.access import MailboxAccess, mailboxes_for
from app.events.bus import event_bus
from app.knowledge_contract import cleanup_scope
from app.models.schedule import Schedule
from app.models.schedule_constants import StalenessCheck
from app.models.store import Store
from app.models.task import Task
from app.plugins import registered_prompt_fragments
from app.prompts import (
    BROWSER_FAILURE_RULES_PROMPT,
    CATALOG_REORG_PROMPT,
    CATALOG_TIDY_PROMPT_L2,
    CATALOG_TIDY_PROMPT_L3,
    DESIGN_SYSTEM_PROMPT,
    DESIGN_SYSTEM_PROMPT_AUTO,
    SCHEDULED_PRETASK_PROMPT,
    VISION_SETUP_BREADCRUMB,
    WAITING_INSTRUCTION_PROMPT,
    ads_notes_retract_prompt,
    render_prompt,
)
from app.question_answers import expand_free_text_answers
from app.task_runner_context import (
    ads_store_note,
    build_all_stores_context,
    build_store_context,
    build_system_context,
    knowledge_context,
    ticktick_context,
)
from app.task_states import TaskStatus, assert_transition
from app.task_title import is_derived_from
from app.todos import parse_stored
from app.workspace.knowledge_sync import knowledge_sync

logger = logging.getLogger(__name__)


# ── Prompt assembly ──────────────────────────────────────────


class TaskHeader(enum.StrEnum):
    """Task instruction type. Determines user prompt and mode."""

    DESIGN = 'design'
    AUTO = 'auto'
    EXECUTE = 'execute'
    WOKEN = 'woken'
    CHAT = 'chat'


@dataclass(frozen=True)
class PromptBundle:
    """Result of prompt assembly."""

    prompt: str
    system_extra: str
    mode: str
    # True when ``maybe_inject_pending_answers`` put the operator's
    # answers into ``prompt``: the launch then persists no opening
    # bubble (the answer route already wrote the answer as one).
    answered: bool = False


def _format_header(
    header: TaskHeader,
    task: 'Task',
) -> tuple[str, str, str]:
    """Return ``(prompt, mode, extra_context)``.

    All prompt text is centralised here — callers must not
    hard-code prompt strings.
    """
    desc = task.description or task.title

    # A title cut from the description's opening adds nothing; send
    # the description alone (app/task_title.py).
    if is_derived_from(task.title, task.description):
        instruction = task.description
    else:
        instruction = task.title
        if task.description:
            instruction += f'\n\nDetails: {task.description}'

    if header == TaskHeader.DESIGN:
        prompt = 'Design an execution plan for this task: ' + instruction
        return prompt, 'plan_then_execute', ''

    if header == TaskHeader.AUTO:
        return instruction, 'auto', ''

    if header == TaskHeader.EXECUTE:
        mode = 'auto' if not task.plan_mode else 'execute'
        extra = ''
        if task.plan:
            extra = 'Execute the following plan:\n\n' + task.plan
        return desc, mode, extra

    if header == TaskHeader.WOKEN:
        mode = 'auto' if not task.plan_mode else 'execute'
        extra = ''
        if task.plan:
            extra = 'Continue executing the task. Plan:\n\n' + task.plan
        return desc, mode, extra

    if header == TaskHeader.CHAT:
        mode = 'plan_then_execute' if task.plan_mode else 'auto'
        return desc, mode, ''

    return desc, 'auto', ''


async def build_system_extra(
    task: 'Task',
    store: 'Store | None',
    *,
    header: TaskHeader = TaskHeader.AUTO,
    store_emails: list[MailboxAccess] | None = None,
    extra_context: str = '',
    schedule: 'Schedule | None' = None,
) -> PromptBundle:
    """Single entry point for ALL task prompt assembly.

    Returns a :class:`PromptBundle` with user prompt,
    system_extra, and mode.  Every caller should use this
    instead of assembling prompts inline.

    ``schedule`` is an optional pre-loaded Schedule row for
    tasks with ``task.schedule_id`` set.  Passing it avoids an
    extra DB round-trip when the caller already has it loaded
    (e.g. ``auto_run_task`` which needs it for the staleness
    gate too).  When omitted, the Schedule is loaded inline.
    """
    prompt, mode, header_extra = _format_header(header, task)

    # Base prompt — only use the plan-mode template for actual
    # plan-then-execute runs. Execute/woken runs for planned
    # tasks must not inherit plan-only sections (ExitPlanMode).
    base = (
        DESIGN_SYSTEM_PROMPT
        if mode == 'plan_then_execute'
        else DESIGN_SYSTEM_PROMPT_AUTO
    )

    # Fill workspace guidance slot. Catalog-sync tasks need
    # the L2/L3 restriction prompt; this is driven by the
    # schedule's staleness_check flag.
    if schedule is None and task.schedule_id:
        async with async_session() as db:
            schedule = await db.get(Schedule, task.schedule_id)
    is_catalog = bool(
        schedule and schedule.staleness_check == StalenessCheck.CATALOG
    )
    if is_catalog:
        scope = cleanup_scope(task.store_id)
        async with async_session() as db:
            reorg = await knowledge_contract.needs_cleanup(db, scope)
            ads_owed = await ads_notes_contract.owed(db, scope)
            if await ads_notes_contract.tidy_task_id(db, scope) == task.id:
                # The plain-tidy half of a retraction pair
                # (app/ads_notes_contract.py): the pass that queued this
                # run owned the retraction, so this run gets main's
                # guidance — byte for byte, debt or no debt.
                ads_owed = False
        if task.store_id is None:
            guidance = CATALOG_TIDY_PROMPT_L2
            recheck = await asyncio.to_thread(
                knowledge_sync.corrections_to_recheck
            )
            if recheck:
                guidance += '\n\nCorrections to re-check: ' + ', '.join(
                    f'`{p}`' for p in recheck
                )
        else:
            guidance = CATALOG_TIDY_PROMPT_L3
            if store is not None:
                guidance = guidance.replace('<slug>', store.slug)
        # Once per scope after an upgrade that changed where knowledge
        # goes (app/knowledge_contract.py).
        if reorg:
            guidance += CATALOG_REORG_PROMPT
        elif ads_owed:
            # The ads skill moved and this scope owes the constrained
            # retraction pass (app/ads_notes_contract.py) — this run is
            # the pass: its guidance replaces the tidy's, because the
            # pass guarantees that everything it does not retract stays
            # byte-identical, and a run told to tidy at the same time
            # could not keep that promise. The scope's normal tidy
            # follows the same night as its own run, queued by the
            # pass's pipeline once this run has ended.
            entries = await asyncio.to_thread(
                ads_notes_contract.retractions_text
            )
            if entries:
                tier = (
                    'knowledge/ (knowledge/project/ is shipped read-only)'
                    if task.store_id is None
                    else f'stores/{store.slug}/'
                )
                guidance = ads_notes_retract_prompt(tier, entries)
    else:
        guidance = ''
    base = base.replace('{workspace_guidance}', guidance)

    # Always same order. A catalog run only reads and writes knowledge
    # files: it gets no browser, mailbox, integration or waiting
    # sections, and no language hint — no user wrote it or waits on its
    # reply, and the files it rewrites keep the language they are in.
    parts: list[str] = [base]
    if not is_catalog:
        parts.append(WAITING_INSTRUCTION_PROMPT)
        parts.append(BROWSER_FAILURE_RULES_PROMPT)

    if store and is_catalog:
        parts.append(
            f"You are tidying the knowledge of store '{store.name}' "
            f'(folder `stores/{store.slug}/`).'
        )
    elif store:
        emails = store_emails
        if emails is None:
            async with async_session() as db:
                emails = await mailboxes_for(db, store.id)
        parts.append(
            build_store_context(
                store,
                mailboxes=emails,
                task_platform=task.platform,
                task_country=task.country,
            )
        )
    elif not is_catalog:
        async with async_session() as db:
            ctx = await build_all_stores_context(db)
        if ctx:
            parts.append(ctx)

    parts.append(await asyncio.to_thread(knowledge_context))
    if not is_catalog:
        parts.append(ticktick_context())
        parts.append(prompt_note(await load_prompt_servers()) or '')
    parts.append(await build_system_context(task))

    # Image-gen breadcrumb — same gate the MCP server uses to hide the
    # tool, so a configured task pays zero extra tokens.
    if not is_catalog and not vision.get_kie_api_key() and not vision.is_fake():
        parts.append(VISION_SETUP_BREADCRUMB)

    # Scheduled-task block: tell the agent it's scheduled and
    # point it at the cross-run state tools. Catalog sync jobs
    # are scheduled but have no cursor to resume, so skip.
    # Plan-only tasks (is_plan_only=True) are creation-time planners,
    # not scheduled runs — they get their own block instead.
    if task.schedule_id and not is_catalog and not task.is_plan_only:
        parts.append(SCHEDULED_PRETASK_PROMPT)

    # Plan-only authoring block: tells the agent it is writing a
    # reusable plan that will run N times across M stores, so the
    # plan must not reference a specific store or per-store path.
    if task.is_plan_only:
        # A store-bound schedule (store_id set → always phase_mode
        # 'single') targets ONE specific store; every fire runs the
        # plan directly as that single store's agent. It must NOT be
        # authored as a multi-store / orchestrator plan. A store-less
        # schedule runs across many stores (fanout, or the all-stores
        # 'single' task), so it keeps the abstract framing.
        store_bound = schedule is not None and schedule.store_id is not None
        if store_bound:
            scope_intro = (
                'You are authoring a reusable plan for a schedule bound'
                ' to a SINGLE specific store. Every fire runs this plan'
                " directly as that one store's own browser agent."
            )
            scope_abstraction = (
                '- Write the plan as the concrete, top-to-bottom steps'
                ' ONE store-bound agent performs in this store, using'
                " the store's L3 catalog / notes to find concrete"
                ' paths. Per-store context is injected at fire time.\n'
            )
        else:
            scope_intro = (
                'You are authoring a reusable plan for a schedule that'
                ' will run many times, potentially across many stores.'
            )
            scope_abstraction = (
                '- Describe the procedure abstractly: what to do for'
                ' each (store, platform, site), using the per-store'
                ' L3 catalog to discover concrete paths.\n'
                '- Do NOT reference a specific store slug, store name,'
                ' or hard-coded file path from any one store.\n'
            )
        plan_only_block = (
            scope_intro + '\n\nRequirements for this plan:\n'
            '- **You MUST call ExitPlanMode with your plan text.**'
            ' Not calling ExitPlanMode — even if the task seems'
            ' trivial, or you think "nothing to plan" — is a'
            ' failure. The plan cannot reach the schedule'
            " owner's review without it, and the schedule never"
            ' fires until a human intervenes. There is'
            ' always something to write: even a one-paragraph plan'
            ' is better than no plan.\n'
            + scope_abstraction
            + '- Do NOT execute the task now — after ExitPlanMode the'
            ' session terminates and the plan goes to the schedule'
            ' owner for approval; nothing runs until they approve it.'
            ' Once approved, each fire re-injects per-store'
            ' context and runs the plan against that store.\n'
            '- **Ask clarifying questions early with AskUserQuestion.**'
            ' The user is present right now; this is the one chance'
            ' to lock in their intent before the plan is frozen.'
            ' If ANYTHING is ambiguous (scope, thresholds, target'
            ' platforms, output channels, failure handling, cadence),'
            ' ask before calling ExitPlanMode. A plan that fires the'
            ' wrong thing N times is worse than one extra question.'
            ' Planned-run fires do NOT prompt the user — if the plan'
            ' itself demands runtime input, fire-time agents must'
            ' park in WAITING.\n'
            '- Write the plan in the language the user wrote the'
            ' task in: it is what they review and approve.'
        )
        # Store-bound schedule: the fire is ONE store-bound task that
        # runs the plan directly. Forbid orchestrator/sub-task spawning
        # so the plan doesn't enumerate stores or fan out — that is the
        # all-stores ('fanout') schedule's job, not this one's.
        if store_bound:
            plan_only_block += (
                '\n- This schedule is SINGLE-STORE: the fire runs this'
                ' plan directly as one store-bound agent. Do NOT'
                ' enumerate stores, do NOT call `vibe_seller_create_task`,'
                ' do NOT design an orchestrator or parent/child'
                ' sub-tasks, and do NOT reference or touch any other'
                ' store. The plan is the direct steps for this one store.'
            )
        # Fanout schedules (phase_mode='fanout') already spawn one
        # per-store child Task at fire time. If the plan tells the
        # agent to call `vibe_seller_create_task` from within it,
        # each store's child will recursively create more children.
        # Forbid orchestrator-style spawning explicitly. The rule is
        # enforced on the ACTION — POST /api/tasks refuses a sub-task
        # whose parent is a fanout-schedule task
        # (``_validate_parent_task`` in app/routers/tasks.py) — NOT on
        # the plan's wording: nothing scans this text, so a plan that
        # repeats these very words (as every compliant plan does, since
        # it is quoting the instruction back) is accepted.
        elif schedule is not None and schedule.phase_mode == 'fanout':
            plan_only_block += (
                '\n- This schedule is FANOUT mode: the scheduler'
                ' already creates one per-store Task per fire and'
                ' runs this plan once per store. Do NOT call'
                ' `vibe_seller_create_task`, do NOT design an'
                ' orchestrator step, and do NOT reference'
                ' parent_task_id or sub-task spawning. The plan'
                ' should describe what ONE store-bound agent does'
                ' — fanout handles the rest.'
                '\n- FINALIZE ability: by default each store finishes'
                ' independently and nothing runs afterward. If — and'
                ' only if — this task needs ONE cross-store step AFTER'
                ' every store finishes (combine all stores into a'
                ' single PR / report / notification, or retry the'
                ' failed stores), you MUST actually CALL the'
                ' `vibe_seller_register_finalize` tool DURING this'
                ' planning session, passing a natural-language'
                ' description of that final step. This is the ONE'
                ' planning-time side effect that is expected — writing'
                ' the finalize step IS part of authoring the plan, so'
                ' it does not count as "executing the task". Make the'
                ' tool call (typically right before ExitPlanMode).'
                ' **Merely describing the finalize in your plan text'
                ' does NOT register it — only the tool call does;'
                ' a plan that talks about a finalize step without'
                ' calling the tool is a FAILED plan.** The framework'
                ' then runs ONE finalize task once all per-store'
                ' children are terminal, handed a batch_results.json'
                " with every store's status + result + output"
                ' location. Keep per-store work in the plan; put the'
                ' cross-store combine ONLY in register_finalize —'
                ' never as a per-store step (that would run the'
                ' combine N times). If the work is fully independent'
                ' per store, do not call it.'
            )
        parts.append(plan_only_block)
        feedback = schedule.plan_feedback if schedule is not None else None
        if feedback and feedback.strip():
            # A revision round: the owner read the last proposal and
            # asked for changes. Both travel verbatim.
            parts.append(
                'The schedule owner reviewed your previous plan and asked'
                ' for changes. Revise the plan to address every point,'
                ' then call ExitPlanMode with the complete revised plan.'
                '\n\n### Previous plan\n\n'
                + (schedule.proposed_plan or schedule.plan or '(none)')
                + '\n\n### Requested changes\n\n'
                + feedback.strip()
            )

    # Task-derived context (plan text) + caller context
    if header_extra:
        parts.append(header_extra)
    if extra_context:
        parts.append(extra_context)
    # After the plan, so it is the last word: a fanout plan is shared.
    if store:
        parts.append(await ads_store_note(store))

    # Plugin extension seam: fragments registered for the 'system_extra'
    # slot are appended to the end of the assembled system prompt.

    parts.extend(registered_prompt_fragments('system_extra'))

    result = '\n\n'.join(p.strip() for p in parts if p and p.strip())
    if store:
        result = render_prompt(result, store_slug=store.slug)
    return PromptBundle(prompt=prompt, system_extra=result, mode=mode)


# ── Shared helpers ──────────────────────────────────────────


def has_incomplete_todos(task: Task) -> bool:
    """Return True if the task has any non-completed todo items."""
    if not task.todos:
        return False
    todos = parse_stored(task.todos)
    if todos is None:
        logger.warning(
            'Failed to parse todos for task %s, treating as incomplete',
            task.id,
        )
        return True
    return any(t['status'] != 'completed' for t in todos)


async def mark_waiting_for_input(task: Task, db: AsyncSession, task_id: str):
    """Transition a RUNNING task to WAITING when todos are
    incomplete — agent exited mid-task needing user input."""
    now = datetime.now(UTC).isoformat()
    task.wait_condition = json.dumps({
        'reason': (
            'Agent exited with incomplete steps — waiting for user input'
        ),
        'check_strategy': 'manual',
        'waiting_since': now,
        'last_checked_at': now,
        'max_wait_days': 30,
    })
    assert_transition(task.status, TaskStatus.WAITING)
    task.status = TaskStatus.WAITING
    task.updated_at = now
    await db.commit()
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': TaskStatus.WAITING},
    )


# The resumed agent was stopped while it waited: its process, browser
# daemon and background commands are gone even though --resume brings
# its conversation back.
RESUME_AFTER_STOP_NOTE = (
    'You were stopped while waiting for this answer, so your browser '
    'session and any background commands from before are gone. Do not '
    'start the task over: re-open the page you were on, check its '
    'current state, and carry on from the step where you asked.'
)


def format_answered_questions_prefix(
    questions: list[dict], answers: dict
) -> str:
    """Render a user-turn prefix that tells the resumed agent what
    the operator answered.

    ``questions`` is the AskUserQuestion payload we stored at park
    time; ``answers`` is the ``{question_text: answer_label}`` map
    the SDK delivers (same shape as the live control_response).
    Falls back to raw JSON when the shape doesn't match.
    """
    try:
        # Expand the UI free-text sentinel onto the asked questions so
        # 'Type freely instead' answers aren't dropped on resume (#211).
        answers = expand_free_text_answers(answers, questions)
        lines = ['The operator answered your earlier AskUserQuestion:']
        q_texts = []
        for q in questions:
            q_text = q.get('question', '') if isinstance(q, dict) else str(q)
            q_texts.append(q_text)
            a_text = answers.get(q_text, '')
            lines.append(f'- {q_text} → {a_text}')
        # Surface any answers not keyed to a listed question (e.g. free
        # text submitted when the question list couldn't be recovered).
        for key, value in answers.items():
            if key not in q_texts and value:
                lines.append(f'- {value}')
        lines.append(RESUME_AFTER_STOP_NOTE)
        lines.append('Please continue the task using those answers.')
        return '\n'.join(lines)
    except Exception:
        return (
            'The operator answered your earlier AskUserQuestion '
            f'(answers={json.dumps(answers, ensure_ascii=False)}). '
            'Please continue the task.'
        )


async def maybe_inject_pending_answers(
    task_id: str, bundle: 'PromptBundle'
) -> 'PromptBundle':
    """Prepend operator-supplied answers to the user turn if the
    task is resuming from a WAITING-with-pending-question park.

    Clears ``wait_condition`` after reading so a future re-queue
    doesn't re-inject stale answers. Returns the bundle unchanged
    when there are no answers to inject.
    """
    async with async_session() as db:
        task = await db.get(Task, task_id)
        if not task or not task.wait_condition:
            return bundle
        try:
            cond = json.loads(task.wait_condition)
        except (json.JSONDecodeError, TypeError):
            return bundle
        answers = cond.get('answers')
        pq = cond.get('pending_question') or {}
        if not answers or not pq:
            return bundle
        prefix = format_answered_questions_prefix(
            pq.get('questions', []), answers
        )
        task.wait_condition = None
        task.updated_at = datetime.now(UTC).isoformat()
        await db.commit()
    logger.info(
        'Task %s resuming after answer to %s',
        task_id[:8],
        pq.get('request_id'),
    )
    # The original prompt stays: a fresh session (a rejected --resume
    # falls back to one with this same prompt) must still know the
    # task, the question and the answer.
    return PromptBundle(
        prompt=(
            f'{prefix}\n\n--- Original task, already in progress '
            f'(for reference) ---\n{bundle.prompt}'
        ),
        system_extra=bundle.system_extra,
        mode=bundle.mode,
        answered=True,
    )


async def park_waiting_for_text_only_response(
    task: Task, db: AsyncSession, task_id: str
):
    """Park a task in WAITING when the agent exited with text-only
    output (no tool_use blocks). Common shape: agent wrote a question
    in prose instead of calling AskUserQuestion. Operator answers via
    the UI; the task resumes through `claude --resume` with answers
    injected as the next user turn. Schema matches
    ``mark_waiting_for_input`` so consumers see consistent fields.
    """
    now = datetime.now(UTC).isoformat()
    task.wait_condition = json.dumps({
        'reason': (
            'Agent exited with text-only output (no tool use) — '
            'likely asked a question in prose; awaiting operator '
            'input'
        ),
        'check_strategy': 'manual',
        'waiting_since': now,
        'last_checked_at': now,
        'max_wait_days': 30,
    })
    assert_transition(task.status, TaskStatus.WAITING)
    task.status = TaskStatus.WAITING
    task.updated_at = now
    await db.commit()
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': TaskStatus.WAITING},
    )


async def park_waiting_for_pending_question(
    task: Task,
    db: AsyncSession,
    task_id: str,
    pending: dict,
    *,
    reason: str = 'Agent asked a question; awaiting operator input',
    extra: dict | None = None,
):
    """Park a task in WAITING with an outstanding AskUserQuestion.

    `pending` maps ``request_id -> {'request_id', 'questions': [...]}``
    (the hook's `_pending_questions` snapshot). We keep only the
    first request since the SDK only has one pending per turn.

    The operator answers via the same ``/questions/answer`` endpoint
    used for live sessions; on dead session the router persists the
    answers into ``wait_condition.answers`` and re-queues the task,
    which resumes via ``claude --resume <session_id>``.
    """
    req_id = next(iter(pending))
    questions = pending[req_id].get('questions', [])
    now = datetime.now(UTC).isoformat()
    task.wait_condition = json.dumps({
        'reason': reason,
        'check_strategy': 'manual',
        'waiting_since': now,
        'last_checked_at': now,
        'max_wait_days': 7,
        'pending_question': {
            'request_id': req_id,
            'questions': questions,
        },
        **(extra or {}),
    })
    assert_transition(task.status, TaskStatus.WAITING)
    task.status = TaskStatus.WAITING
    task.updated_at = now
    await db.commit()
    await event_bus.emit(
        'task_update',
        {'task_id': task_id, 'status': TaskStatus.WAITING},
    )


def coalesce_history(messages) -> list[dict]:
    """Build alternating user/assistant history from TaskMessages.

    Filters to user/assistant roles only, then merges consecutive
    same-role messages (which can happen when the agent sends
    multiple assistant turns). The Claude API requires strictly
    alternating roles.
    """
    result: list[dict] = []
    for m in messages:
        if m.role not in ('user', 'assistant'):
            continue
        if result and result[-1]['role'] == m.role:
            result[-1]['content'] += '\n\n' + m.content
        else:
            result.append({'role': m.role, 'content': m.content})
    return result


def format_trigger_context(
    strategy: str,
    woken_by: str,
    trigger_data,
) -> str:
    """Format trigger data into context for the agent."""
    if woken_by == 'user':
        msg = 'The user has manually woken this task.'
        if trigger_data:
            msg += f'\nUser message: {trigger_data}'
        return msg

    if strategy == 'email' and isinstance(trigger_data, dict):
        emails = trigger_data.get('emails', [])
        if emails:
            lines = ['New email(s) matching your wait keywords:']
            for e in emails:
                lines.append(
                    f'- From: {e.get("sender", "?")}, '
                    f'Subject: {e.get("subject", "?")}\n'
                    f'  Body: {e.get("body", "")[:500]}'
                )
            return '\n'.join(lines)

    if trigger_data:
        return f'Trigger data: {json.dumps(trigger_data, indent=2)}'

    return 'The wait condition has been resolved.'
