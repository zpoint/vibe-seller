"""Declare what an ad task phase is for, before doing the work.

Backs the ``vibe_seller_declare_ad_task`` MCP tool. Split out of
``app/routers/tasks.py`` so that file stays under the repo's
800-line-per-file cap.

Why it is a server endpoint and not a file the agent writes:

* **Append-only.** A phase's declaration is never updated, so what it
  committed to stays on record next to what it produced.
* **One round.** A same-turn re-declaration that widens or lightens what
  the phase owes, and ``execute`` without a user reply to a declared
  ``audit`` or ``change``, are answered once (409) naming what that
  normally needs; the same call again is recorded as declared. The
  decision is the agent's; the user sees an unconfirmed execution marked
  as such.

* **``change`` is the kind for a change the user named** ("lower
  widget-006 to 1.00"). They decided the value, so the phase owes no
  coverage and no store-rule judgement on that row — but it is still put
  in front of them and only their reply opens ``execute``, which freezes
  the approval and holds execution to it. Inferring "this one is direct"
  from the report's prose is what the declaration replaces: the kind is
  said, never guessed.
"""

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import (
    ads_auth_notice,
    ads_plan_tasks,
    ads_routing,
    user_language,
)
from app.ai import ad_declaration
from app.ai.claude_backend_manager import agent_manager
from app.ai.claude_backend_utils import get_next_seq
from app.ai.stop_gates import AD_SKILLS, record_attempt
from app.ai.stop_gates.ad_changes import (
    approved_summary,
    declined_earlier,
    find_approved,
    freeze_approved_changes,
    unfrozen_changes,
)
from app.ai.stop_gates.ad_tables import CHANGE_COLUMNS, read_table
from app.auth import get_current_user
from app.config import VIBE_SELLER_DIR
from app.database import get_db
from app.events.bus import event_bus
from app.models.ad_declaration import (
    AD_TASK_KINDS,
    KIND_CHANGE,
    KIND_CREATE,
    KIND_EXECUTE,
    AdTaskDeclaration,
)
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.telemetry_harness import send_ad_task_declared

router = APIRouter(prefix='/api/tasks', tags=['tasks'])


class DeclareAdTaskRequest(BaseModel):
    kind: str
    # Free-shaped on the wire, normalised server-side. See
    # ``ad_declaration.normalise_scope`` for the canonical form and the
    # rule that absent combos mean the whole store.
    scope: dict | None = None


async def _user_turns(db: AsyncSession, task_id: str) -> int:
    """How many user messages this task has had (not an answer the
    agent's service credential gave)."""
    return (
        await db.scalar(
            select(func.count())
            .select_from(TaskMessage)
            .where(
                TaskMessage.task_id == task_id,
                TaskMessage.role == 'user',
                func.coalesce(TaskMessage.actor, '') != 'service',
            )
        )
    ) or 0


async def _not_named_since_last_execute(
    db: AsyncSession, task: Task, rows: list[dict]
) -> list[dict]:
    """The *rows* whose target or campaign id no user message names
    since this task's last ``execute`` declaration.

    None when the user has not written since: re-declaring in the same
    turn corrects a freeze (a row frozen as hold by mistake), it does not
    follow a decision of theirs.
    """
    since = await db.scalar(
        select(func.max(AdTaskDeclaration.created_at)).where(
            AdTaskDeclaration.task_id == task.id,
            AdTaskDeclaration.kind == KIND_EXECUTE,
        )
    )
    if not rows or not since:
        return []
    said = ' '.join(
        (
            await db.scalars(
                select(TaskMessage.content).where(
                    TaskMessage.task_id == task.id,
                    TaskMessage.role == 'user',
                    TaskMessage.created_at > since,
                    func.coalesce(TaskMessage.actor, '') != 'service',
                )
            )
        ).all()
    ).lower()
    if not said:
        return []
    return [
        r
        for r in rows
        if not any(
            v and v.lower() in said
            for v in (r.get('target'), r.get('campaign_id'))
        )
    ]


async def _replied_since(
    db: AsyncSession, task_id: str, user_turn: int, created_at: str
) -> bool:
    """Whether a person replied after a declaration (its ``user_turn``
    and ``created_at``): a user message, or an answer given on a
    question card — never an agent credential's message (actor
    ``service``)."""
    if await _user_turns(db, task_id) > user_turn:
        return True
    answered = await db.scalar(
        select(TaskMessage.id)
        .where(
            TaskMessage.task_id == task_id,
            TaskMessage.role == 'answer',
            TaskMessage.created_at > created_at,
            func.coalesce(TaskMessage.actor, '') != 'service',
        )
        .limit(1)
    )
    return answered is not None


async def _user_replied_to_a_proposal(db: AsyncSession, task: Task) -> bool:
    """Whether the user has answered the changes they were shown.

    Execution may start only after a phase that PROPOSES a list — an
    ``audit``, or a ``change`` the user named — (this task's, or the
    parent's for an execution task spawned from it) and a reply from the
    user that came after the proposal: a user message, or an answer the
    user gave on a question card after the proposal was declared (the
    persisted ``answer`` message the answer route records for a
    person's credential). Without it a phase could apply changes nobody
    saw: an agent acting on its own audit in the same turn, or an
    orchestrator's child executing a plan the user was never asked
    about. Whether the reply means yes is still the agent's reading of
    it; that the user saw the list and answered is enforced.

    A ``change`` counts exactly as an ``audit`` does here: naming the
    value themselves does not skip the confirmation, it only changes what
    the phase had to compute before showing it.
    """
    for owner_id in (task.id, task.parent_task_id):
        if not owner_id:
            continue
        shown = (
            await db.execute(
                select(
                    AdTaskDeclaration.user_turn,
                    AdTaskDeclaration.created_at,
                )
                .where(
                    AdTaskDeclaration.task_id == owner_id,
                    AdTaskDeclaration.kind.in_(ad_declaration.PROPOSAL_KINDS),
                )
                .order_by(AdTaskDeclaration.seq.desc())
                .limit(1)
            )
        ).first()
        if shown is None:
            continue
        if await _replied_since(
            db, owner_id, shown.user_turn, shown.created_at
        ):
            return True
    return False


async def _latest(db: AsyncSession, task_id: str) -> AdTaskDeclaration | None:
    return await db.scalar(
        select(AdTaskDeclaration)
        .where(AdTaskDeclaration.task_id == task_id)
        .order_by(AdTaskDeclaration.seq.desc())
        .limit(1)
    )


def _as_dict(row: AdTaskDeclaration) -> dict:
    try:
        scope = json.loads(row.scope)
    except (ValueError, TypeError):
        scope = {}
    return {
        'seq': row.seq,
        'kind': row.kind,
        'scope': scope if isinstance(scope, dict) else {},
        'user_turn': row.user_turn,
        'created_at': row.created_at,
    }


@router.post('/{task_id}/ad-declaration')
async def declare_ad_task(
    task_id: str,
    body: DeclareAdTaskRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: Annotated[User, Depends(get_current_user)],
):
    """Record what this phase is for. Append-only; see the module doc."""
    kind = (body.kind or '').strip().lower()
    scope = ad_declaration.normalise_scope(body.scope)
    try:
        outcome, out = await _declare(task_id, body, db)
    except HTTPException as exc:
        if exc.status_code in (400, 409):
            send_ad_task_declared(task_id, kind, scope, 'refused')
        raise
    approved = out.get('approved')
    send_ad_task_declared(
        task_id,
        kind,
        scope,
        outcome,
        approved_count=None if approved is None else len(approved),
    )
    # Ad work has started: a store whose API authorization is ending says
    # so on the task, once (app/ads_auth_notice.py).
    task = await db.get(Task, task_id)
    if task is not None and task.store_id:
        await ads_auth_notice.maybe(
            db, task_id, await db.get(Store, task.store_id)
        )
    return out


async def _declare(
    task_id: str, body: DeclareAdTaskRequest, db: AsyncSession
) -> tuple[str, dict]:
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail='Task not found')

    kind = (body.kind or '').strip().lower()
    if kind not in AD_TASK_KINDS:
        raise HTTPException(
            status_code=400,
            detail=(
                f'kind must be one of {sorted(AD_TASK_KINDS)}. A change '
                'the USER named ("lower widget-006 to 1.00") is '
                'kind="change"; bids you are judging yourself, however '
                'few, are kind="audit" with those campaigns in scope.'
            ),
        )

    # A scope entry NAMES what is in scope; exclusion/negation text in
    # an entry would put "what is not" into the list of what is (CI
    # 201k). Refused at the tool boundary — the agent just re-declares
    # with the clean anchor.
    try:
        ad_declaration.validate_scope(body.scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    scope = ad_declaration.normalise_scope(body.scope)
    turns = await _user_turns(db, task_id)
    prev = await _latest(db, task_id)

    # Every check here is one round: the agent is told once what the
    # declaration means for this phase, and a second identical call is
    # recorded as declared. What it owes is then judged from what it
    # declared; the decision stays the agent's.
    if kind == KIND_EXECUTE:
        # Execution needs a user reply to proposals they were shown —
        # or, for a task started to apply an execution plan, the
        # person's approval of that plan on the workspace page.
        plan_ids = await ads_plan_tasks.launched_plans(db, task_id)
        confirmed = bool(plan_ids) or await _user_replied_to_a_proposal(
            db, task
        )
        # Such a task is held to the plan as the service words it; with
        # no answer there is nothing to hold it to, so it waits.
        plan_lines = await _plan_approval(db, task, plan_ids)
        if not confirmed and record_attempt(task_id, 'declare:execute') == 1:
            # A task whose latest declaration is a create is not missing
            # a change list — it is on the wrong path entirely: a
            # creation is applied on the user's go-ahead, not through
            # execute (observed: an agent declared create, was shown
            # this refusal steering it to kind="change", and re-asked
            # the user for a second yes). The refusal names the path
            # the phase is actually on; everything else keeps the
            # change/audit wording.
            latest = await _latest(db, task_id)
            if latest and latest.kind == KIND_CREATE:
                # State the fact the agent needs and the next step: a
                # model read the bare path note as "execute is not for
                # creates, so POST now" and posted the create before the
                # user had said yes (a6, e2e-test).
                if await _replied_since(
                    db, task_id, latest.user_turn, latest.created_at
                ):
                    next_step = (
                        'The user has replied since your create draft; '
                        'if that reply is the go-ahead, apply the '
                        'create with the ads tool directly.'
                    )
                else:
                    next_step = (
                        'The user has not replied since your create '
                        'draft — do not send the create to the ads '
                        'service yet. Show them the exact change (the '
                        'campaign and its values) and end your turn; '
                        'apply the create only after they reply in a '
                        'new message.'
                    )
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "A create is applied on the user's go-ahead "
                        "after they've seen the draft — execute and "
                        'its frozen approval are for the changes in '
                        f'CHANGES.tsv. {next_step}'
                    ),
                )
            raise HTTPException(
                status_code=409,
                detail=(
                    'No reply has come after a change or audit '
                    'declaration showing what will change — no user '
                    'message and no answered question card — so no '
                    'change is approved yet. Declare kind="change" (a '
                    'value they named) or kind="audit" (one you are '
                    'judging), list the changes in CHANGES.tsv, and end '
                    'your turn showing them to the user; declare '
                    '"execute" once they reply.'
                ),
            )
        new = await asyncio.to_thread(unfrozen_changes, task_id)
        # A change the user declined at an earlier approval (it froze as
        # `hold`) and has not named since (observed: "only lower widget
        # red, leave everything else"; the agent re-offered the declined
        # raise, read "go ahead and apply it" as that raise, and ran it).
        declined = await asyncio.to_thread(declined_earlier, task_id, new)
        unnamed = await _not_named_since_last_execute(db, task, declined)
        if unnamed:
            confirmed = False
        if unnamed and record_attempt(task_id, 'declare:declined') == 1:
            raise HTTPException(
                status_code=409,
                detail=(
                    'The user declined '
                    + ', '.join(f'"{r["target"]}"' for r in unnamed[:5])
                    + ' at the last approval and has not named it since. '
                    'Ask whether they now want it, naming it, and end '
                    'your turn; change nothing until they say.'
                ),
            )
    elif prev is not None and turns <= prev.user_turn:
        # Same turn. Narrowing, or correcting investigate → audit, is
        # always fine (``ad_declaration.supersedes``); a wider or lighter
        # re-declaration is asked about once.
        try:
            prev_scope = json.loads(prev.scope)
        except (ValueError, TypeError):
            prev_scope = {}
        if (
            not ad_declaration.supersedes(prev.kind, prev_scope, kind, scope)
            and record_attempt(task_id, 'declare:in_turn') == 1
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    f'This task already declared kind="{prev.kind}" for '
                    'the current turn. Narrowing it, or correcting '
                    '"investigate" to "audit", is always fine; a wider '
                    'scope or a kind that owes less is normally a new '
                    'request from the USER. If you are sure, declare '
                    'again and it is recorded as you declare it.'
                ),
            )

    row = AdTaskDeclaration(
        task_id=task_id,
        seq=(prev.seq + 1) if prev else 1,
        kind=kind,
        scope=json.dumps(scope, ensure_ascii=False),
        user_turn=turns,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    # Mirror for the stop gates, which run synchronously without a DB
    # session. The row above is the authority; this is a copy. It is a
    # JSON write plus ensure_targets_file, so it goes off the loop like
    # the reads on either side of it.
    await asyncio.to_thread(
        ad_declaration.write_declaration_file, task_id, kind, scope
    )
    routed_away = ads_routing.excluded(task_id) or frozenset(
        await _routed_away(db, task)
    )
    note = await _skill_note(task_id, kind, routed_away)

    # Execution starts here: freeze the approval it will be checked
    # against (a re-declaration re-freezes; earlier freezes are kept).
    if kind == KIND_EXECUTE:
        out = await _with_approval(
            db, task_id, row, confirmed=confirmed, plan_lines=plan_lines
        )
    else:
        out = _as_dict(row)
    if note:
        out['load_skill'] = note
    return 'accepted', out


async def _routed_away(db: AsyncSession, task: Task) -> set[str]:
    """The ad skill dirs this task's workspace leaves out, read on *db*.

    The launch records the same answer in ``ads_routing.excluded``; a
    server that restarted since reads the store's binding here.
    """
    if not task.store_id:
        any_bound = await db.scalar(
            select(Store.id).where(Store.ads_authorized.is_(True)).limit(1)
        )
        return ads_routing.storeless_exclusions(any_bound is not None)
    store = await db.get(Store, task.store_id)
    if store is None:
        return ads_routing.skills_to_exclude([False])
    return ads_routing.skills_to_exclude([bool(store.ads_authorized)])


async def _skill_note(
    task_id: str, kind: str, routed_away: frozenset[str]
) -> str | None:
    """Name the ad skill — and only the half of its contract this kind
    owes — when the phase declared without one loaded.

    The declaration is the moment the server knows this is ad work. The
    skill holds the data contract the checks read (CAMPAIGNS.tsv,
    CHANGES.tsv, how a user's standard is written in notes.md); an agent
    that declared and then browsed with only the browser skill wrote the
    user's standard as a sentence and no CHANGES.tsv at all.

    The skill named is one this task's workspace holds: a store on the
    ads service carries the service's `amazon-ads-api` skill and the
    browser `amazon-ads` skill is routed away from it, so the note names
    `amazon-ads-api` there and never the skill the routing refuses.
    `qianniu-ads` counts as an ad skill loaded above — a 千牛 store with
    its skill loaded must not be nagged to load another platform's — but
    it documents no TSVs and declares no gates, so pointing it at
    CAMPAIGNS.tsv would send the agent to satisfy a contract its own
    skill cannot meet.

    A `change` is told about `CHANGES.tsv` and nothing else: naming the
    audit's files to a phase the user already decided is how a one-row
    instruction turns back into the enumeration that timed out.
    """
    loaded, _workspace = await asyncio.to_thread(
        agent_manager.loaded_skills_and_workspace, task_id
    )
    if (AD_SKILLS | {ads_routing.API_SKILL}) & set(loaded or ()):
        return None
    if ads_routing.API_SKILL in routed_away:
        which = f'{ads_routing.BROWSER_SKILL} or noon-ads'
    elif ads_routing.BROWSER_SKILL in routed_away:
        which = ads_routing.API_SKILL
    else:
        which = (
            f'{ads_routing.API_SKILL} (a store on the ads service), '
            f'{ads_routing.BROWSER_SKILL} or noon-ads (a store without it)'
        )
    lead = (
        f"Load the ad skill for this store's platform now ({which}) and "
        'follow its data contract: '
    )
    if kind == KIND_CHANGE:
        return lead + (
            'CHANGES.tsv with exactly the rows the user named — the one '
            'file this kind owes — and its columns. No CAMPAIGNS.tsv and '
            'no per-campaign drill: nobody is judging these values.'
        )
    return lead + (
        'CAMPAIGNS.tsv, CHANGES.tsv, EXECUTION_LOG.tsv, and a standard the '
        'user states written as a `key: value` line in the store notes.'
    )


#: Said once when the ads service does not answer a launched plan's
#: lines; the declaration after it is recorded with this caveat.
PLAN_APPROVAL_UNAVAILABLE = (
    "The ads service did not answer with the approved plan's lines "
    '(plan.approval.lines), so there is nothing to show what this '
    'execution is held to. Nothing was declared: declare execute again '
    'to proceed without them.'
)
PLAN_APPROVAL_CAVEAT = (
    'The approval wording could not be read from the ads service; '
    'each step is still checked by the service against the approved plan.'
)


async def _plan_approval(
    db: AsyncSession, task: Task, plan_ids: list[str]
) -> list[str] | None:
    """The approval lines of the plans *task* was started to apply, in
    its owner's language; None when it applies none, [] when the
    service did not answer them a second time (one round: refused once,
    then recorded with a caveat and no client-written lines).

    Raises:
        HTTPException: 503 the first time the service does not answer.
    """
    if not plan_ids:
        return None
    lang = await user_language.of_user(db, task.created_by)
    try:
        return await ads_plan_tasks.approval_lines(db, plan_ids, lang)
    except ads_plan_tasks.ApprovalUnavailable:
        if record_attempt(task.id, 'declare:execute:approval') == 1:
            raise HTTPException(
                status_code=503, detail=PLAN_APPROVAL_UNAVAILABLE
            ) from None
        return []


#: First line of the message ``_with_approval`` writes, keyed by
#: whether the user confirmed the changes. The server has no per-user
#: language, so the row carries this machine-readable marker and the
#: frontend words the heading in the UI's language
#: (frontend/src/lib/adApply.ts); the English sentence below the marker
#: stays for the agent, whose rebuilt history
#: (``task_runner.coalesce_history``) keeps assistant rows verbatim.
AD_APPLY_MARK = {
    True: '<!--vibe:ad-apply confirmed-->',
    False: '<!--vibe:ad-apply unconfirmed-->',
}


def _approval_read_error(task_id: str) -> str | None:
    """Why the CHANGES.tsv an execute freeze copies cannot be read.

    Names the file as CHANGES.tsv (the frozen copy is named after the
    task) so the agent sees which file to fix and what is wrong with it;
    an absent file is reported as such.
    """
    path = VIBE_SELLER_DIR / 'tasks' / task_id / 'CHANGES.tsv'
    if not path.exists():
        path = find_approved(task_id)
    if path is None:
        return "CHANGES.tsv was not found in this task's workspace"
    table = read_table(path, CHANGE_COLUMNS)
    if table is None or not table.error:
        return None
    return 'CHANGES.tsv: ' + table.error.split(': ', 1)[-1]


async def _with_approval(
    db: AsyncSession,
    task_id: str,
    row: AdTaskDeclaration,
    *,
    confirmed: bool,
    plan_lines: list[str] | None = None,
) -> dict:
    """Freeze CHANGES.tsv as the approval; show the agent and the user
    what froze — the user sees it in the conversation before any change,
    so a list that is not what they approved is caught while it can
    still be stopped.

    A task started to apply an execution plan is held to that plan: the
    approval it shows is the plan's lines, as the service words them."""
    await asyncio.to_thread(freeze_approved_changes, task_id)
    caveat = None
    if plan_lines is not None:
        approved = plan_lines
        if not plan_lines:
            caveat = PLAN_APPROVAL_CAVEAT
    else:
        approved = await asyncio.to_thread(approved_summary, task_id)
    read_error = (
        None
        if plan_lines is not None
        else await asyncio.to_thread(_approval_read_error, task_id)
    )
    head = (
        'Applying the approved ad changes:'
        if confirmed
        else 'Applying ad changes the user has NOT confirmed:'
    )
    text = (
        AD_APPLY_MARK[confirmed]
        + '\n'
        + head
        + '\n'
        + (
            f'- ({caveat})'
            if caveat
            else ('\n'.join(f'- {a}' for a in approved) or '- (none)')
        )
    )
    if read_error:
        text += f'\nChanges were not frozen: {read_error}'
    db.add(
        TaskMessage(
            task_id=task_id,
            role='assistant',
            content=text,
            seq=await get_next_seq(db, task_id),
        )
    )
    await db.commit()
    await event_bus.emit(
        'task_message',
        {'task_id': task_id, 'role': 'assistant', 'content': text},
    )
    out = {
        **_as_dict(row),
        'approved': approved,
        **({'caveat': caveat} if caveat else {}),
        'note': (
            'Execution is checked against exactly these changes (holds '
            'left out). If they are not what the user approved, fix '
            'CHANGES.tsv and declare execute again before changing '
            'anything.'
        ),
    }
    if read_error:
        out['changes_error'] = read_error
        out['note'] = (
            f'{read_error}. Nothing was frozen — fix CHANGES.tsv and '
            'declare execute again before changing anything.'
        )
    return out
