"""Which ads skill a task gets.

A store bound to an ads service works its ads over an API by default;
an unbound one drives the seller console in a browser. The routing
sets that DEFAULT — it is not a ban. A bound store still uses the
browser for ad work the API cannot do, and for everything in its task
that is not advertising; what the notes below add is the reason the API
comes first (faster, exact, no console pages to break), so an agent
hears a default it can explain rather than a wall. Shipping both
skills into one task would leave the choice of path to the agent
mid-run, so the default is fixed here, from the store's binding state,
before the agent sees anything.

Both skills are copied only when a task genuinely spans both kinds of
store. That is a real case (an all-stores run mid-migration) and the
honest answer there is "both", but it is also a reason to prefer
store-scoped sub-tasks: with both present, the union of their exit gates
applies, and the browser skill's gates ask an API-path result to prove it
read a page it never opened.

A task with no store (a fanout planner, an all-stores orchestrator) gets
"both" on purpose whenever any store is bound: it writes instructions
for bound stores and unbound ones alike, so it may READ either skill
(:func:`storeless_exclusions`) — while the calls themselves stay with
each store's own task, refused at call level in every mode
(:func:`is_storeless` feeds the guard in ``app.ai.tool_call_guards``).
With no store bound there is nothing API-shaped to write, and the API
skill stays out as before.
"""

from __future__ import annotations

from collections.abc import Iterable
import logging
import re

from sqlalchemy import or_, select

from app import ads_served
from app.ai.shell_patterns import COMMAND_PREFIX
from app.database import async_session
from app.models.store import Store
from app.models.task import Task
from app.workspace.managed_skills import ADS_SKILL

logger = logging.getLogger(__name__)

#: The browser skill, for stores with no ads service binding.
BROWSER_SKILL = 'amazon-ads'
#: The API skill, pulled from the bound service.
API_SKILL = ADS_SKILL


#: task id -> skills routed away from it, recorded as its workspace is
#: prepared. Keyed by task so a retried session keeps the routing.
_excluded: dict[str, frozenset[str]] = {}
#: Tasks with no store: planners and orchestrators. Their ads CALLS are
#: refused at call level in every mode (``tool_call_guards``); what they
#: may read is decided by :func:`storeless_exclusions`.
_storeless: set[str] = set()


def remember(
    task_id: str, skills: Iterable[str], *, has_store: bool = True
) -> None:
    _excluded[task_id] = frozenset(skills)
    if has_store:
        _storeless.discard(task_id)
    else:
        _storeless.add(task_id)


def is_storeless(task_id: str | None) -> bool:
    """Whether *task_id* is a no-store task (planner or orchestrator).

    The call-level ads guards key off this: such a task writes WHAT every
    store should get, and the data itself belongs to each store's own
    task.
    """
    return (task_id or '') in _storeless


def excluded(task_id: str | None) -> frozenset[str]:
    """Skills routed away from *task_id* (empty for an unknown task)."""
    return _excluded.get(task_id or '', frozenset())


def refusal_for(task_id: str, tool: str, tool_input: dict) -> str | None:
    """Why this tool call may not load a skill routed away from the task.

    Reached by name through the Skill tool, by reading any file in the
    skill's folder, or — in Bash — by printing a file from it or
    running a script in it. None when the call is not such a load:
    ``ls``-ing or ``grep``-ing the folder names the skill without
    taking its instructions, and refusing that read the routing as
    arbitrary (the substring rule once refused even `ls`).
    """
    barred = _excluded.get(task_id, frozenset())
    if tool == 'Skill':
        names = [tool_input.get('skill', '')]
    elif tool == 'Read':
        names = _SKILL_DIR.findall(str(tool_input.get('file_path', '')))
    elif tool == 'Bash':
        # The load by another tool. Observed in CI: a planner refused
        # the Read went straight to `cat`, so the routing only cost it
        # time and taught it that a refusal can be walked around. The
        # act is printing the skill's files (`cat …/SKILL.md`, `sed`
        # excerpts) or executing its scripts (`python …/scripts/x.py`)
        # — a reader/interpreter in command position naming a path
        # inside the skill dir. A search (`grep`) or a listing prints
        # no procedure and runs nothing.
        names = _SKILL_ACT.findall(str(tool_input.get('command', '')))
    else:
        return None
    name = next((n for n in names if n in barred), None)
    if name is None:
        return None
    return refusal(name, storeless=task_id in _storeless)


_SKILL_DIR = re.compile(r'(?:^|/)skills/([^/]+)/')

# A shell reader printing a file, or an interpreter/runner executing
# one, from inside a skill dir — command position, path in the same
# invocation (args stop at ``;``/``|``/``&``/newline so a following
# unrelated command cannot dirty the match). Mirrors the read/listing
# split of ``skill_gate_utils.skill_name_from_read`` (a lookup is not a
# read), widened to any file of the skill and to execution.
_SKILL_ACT = re.compile(
    COMMAND_PREFIX
    + r'(?:cat|head|tail|less|more|sed|bat|nl|awk|cp|python\d*|bash|sh|zsh'
    r'|node|source)\b' + r'[^;&|\n]*?(?:^|[\s/~"\'])skills/([A-Za-z0-9_.-]+)/'
)


def refusal(skill: str, *, storeless: bool = False) -> str:
    """Why a task may not load *skill*, and what to load instead.

    Leaving a skill out of the task's workspace is not enough on its own:
    the agent can still find the shared copy by name. So a load of an
    excluded skill is refused at the moment it is attempted, with the
    store's actual path named.

    A task with no store (a schedule's planner, an all-stores
    orchestrator) is not "an unbound store": it writes instructions for
    every store, bound ones included. Telling it "this task's store is
    not authorized — use the browser skill" contradicted what it is told
    about the stores and sent a CI planner into the browser audit skill
    and then into testing the API by hand. It gets the design instead.
    """
    if storeless:
        return (
            f"`{skill}` is loaded by a store's own task, not here. This "
            'task has no store: it writes WHAT every store should get '
            '(e.g. ad spend and ad sales for the last 30 days). Each '
            "store's task is told whether it is authorized with the ads "
            'service and loads the matching skill itself — the API path '
            'or the console path. You do not need either ad skill, and '
            'should not call `vibe_seller_ads_call`, to write that.'
        )
    if skill == API_SKILL:
        return (
            f'`{API_SKILL}` is for stores authorized with the ads service, '
            f"and this task's store is not. Use the `{BROWSER_SKILL}` "
            'skill: its advertising is worked in the seller console.'
        )
    return (
        f'`{skill}` is the console manual for stores without the ads '
        f"service; this store's ad work goes through `{API_SKILL}` and "
        '`vibe_seller_ads_call`. When the console itself is needed, use '
        '`browser-harness`.'
    )


def skills_to_exclude(authorized_flags: Iterable[bool]) -> set[str]:
    """Skill directories to leave out of a STORE task's workspace.

    Args:
        authorized_flags: one flag per Amazon store the task covers —
            True when that store is bound to an ads service.

    Returns:
        Skill directory names to omit. An empty input (a task that
        covers no store) falls back to the API skill staying out — the
        no-store decision itself lives in :func:`storeless_exclusions`.
    """
    flags = list(authorized_flags)

    if not flags:
        return {API_SKILL}

    if all(flags):
        return {BROWSER_SKILL}
    if not any(flags):
        return {API_SKILL}

    # Mixed. Both are needed and neither can be dropped without leaving
    # some store in the task unable to work.
    return set()


def storeless_exclusions(any_bound: bool) -> set[str]:
    """Skill directories to leave out of a NO-STORE task's workspace.

    A planner or an orchestrator writes for every store, bound ones
    included: with any store bound it may read BOTH skills, so it can
    write the API path for the bound stores and the console path for
    the rest without reconstructing either from indirect sources
    (observed: a release-run planner, refused the skill, spent ten
    minutes rebuilding the contract from mechanics docs and git
    objects). What it may not do is CALL — that is refused at call
    level in every mode, so handing it the definitions does not hand it
    the data. With no store bound there is no API path to write for,
    and the API skill stays out as before.
    """
    return set() if any_bound else {API_SKILL}


# ── The launch-time question ────────────────────────────────────────
#
# Everything above is a decision on facts; this is where the facts are
# read. It lives with the decisions it feeds so the routing contract
# has one home, and it is what a task's workspace preparation calls
# (app/ai/claude_backend_manager.py — kept out of there by the module
# line limit, and out of the pure functions above by its database use).


async def task_exclusions(task_id: str, no_store: bool) -> set[str]:
    """Skill dirs to leave out of *task_id*'s workspace, from the DB.

    A store task is routed by its store's binding; a task with no store
    (or one whose row cannot be read) by whether ANY store is bound.
    When nothing can be read, the task gets the browser skill only —
    the path every store had before an ads service existed, and for a
    no-store task the safe direction: the API skill stays out.
    """
    try:
        async with async_session() as db:
            if no_store:
                return storeless_exclusions(await _any_store_bound(db))
            task = await db.get(Task, task_id)
            if task is None or not task.store_id:
                return storeless_exclusions(await _any_store_bound(db))
            store = await db.get(Store, task.store_id)
            if store is None:
                return skills_to_exclude([False])
            out = skills_to_exclude([bool(store.ads_authorized)])
            if API_SKILL in ads_served.skills(store):
                # The service names the skill(s) the store's task loads
                # (its own agent's mode and noon too).
                out.discard(API_SKILL)
            return out
    except Exception:
        logger.exception('ads skill routing failed for task %s', task_id)
        return skills_to_exclude([False])


async def _any_store_bound(db) -> bool:
    """Whether any store is authorized with the ads service.

    The no-store routing's one question: is there an API path to write
    instructions for? An unreadable answer reads as "no" — the safe
    direction is the API skill staying out.
    """
    found = await db.execute(
        select(Store.id)
        .where(
            or_(Store.ads_authorized.is_(True), Store.ads_skills.is_not(None))
        )
        .limit(1)
    )
    return found.first() is not None


# ── What a task is told ─────────────────────────────────────────────
#
# Routing the skills decides which instructions a store task CAN load;
# these say which path it is ON. Without them the agents that write the
# instructions — a schedule's planner, an all-stores orchestrator — do
# not know which stores are bound, and write one path for all: a plan
# that says "open the ad console" is handed verbatim to every store of a
# fanout, the API ones included, and "try the API first" costs every
# console store a refused call.


def label(authorized: bool) -> str:
    """How a store's ads path reads in the all-stores list."""
    return 'ads: API' if authorized else 'ads: not authorized'


#: For a task with no store: a planner or an orchestrator.
#:
#: Only the API side names a skill. A store that is not bound may sell on
#: noon, or on nothing anyone has recorded: naming the Amazon browser skill
#: for it told every such store "this is Amazon ad work", and an agent that
#: loads that skill runs its full audit procedure on a request that never
#: asked for one.
ORCHESTRATOR_NOTE = (
    'Ads API: stores marked `ads: API` are authorized with the ads service '
    '— their ad data and changes go through the `vibe_seller_ads_call` tool '
    f'(the `{API_SKILL}` skill), usually the best path even when a request '
    'names the ad console: the same result, faster and exact. Everything '
    'in a request that is not advertising uses the tools it always did, '
    'and a request that spans both is split rather than sent down one '
    'path. The API refuses every other store; those work advertising the '
    "way they always have. Each store's own task is told whether it is "
    'authorized, so a plan or sub-task for ad work says WHAT to get (e.g. '
    'spend and ad sales for the last 30 days) and leaves HOW to the store. '
    f'To write that accurately you may READ the `{API_SKILL}` skill (the '
    'API paths and parameters) — but never call `vibe_seller_ads_call` '
    'from this task: with no store of its own it is refused, and the '
    "data belongs to each store's task."
)


def store_note(authorized: bool) -> str:
    """The note a store task gets about the ads API.

    An unbound store hears a fact, not a procedure: which skill fits its
    advertising is its own task's call, as it was before any store was
    bound.
    """
    if authorized:
        return (
            'Ads API: this store is authorized with the ads service, so '
            f'its Amazon ad work goes through the `{API_SKILL}` skill and '
            'the `vibe_seller_ads_call` tool — usually the best path: '
            'faster and exact, with no console pages to depend on. A task '
            'or plan that mentions the ad console usually wants the '
            'result, not the clicks: "open the console and show / export '
            '/ change X" asks for X, and the API gets it. A request to '
            'check or verify it on the console is a request for the '
            'figure: answer from the API first — it reads the same data '
            'the console shows — give the figure, say where it came '
            'from, and offer to open the console; the offer answers '
            'that request, and the page opens when the user still wants '
            'it after seeing the offer. The console itself is the point '
            'when the user asks to see the page — to look at it, or '
            'because they still want it after being told the API did '
            'it. Other work in '
            'the task uses whatever tool suits it. Any ad change is '
            'shown exactly as it will land first and made only after the '
            "user's explicit yes, even when the request already spelled "
            'it all out: a change spends money or changes what runs, and '
            'the user confirms the exact thing. The user should be able '
            'to tell how you got each result. For advertising, every '
            "write applied through the ads service is in the service's "
            "change history; the store's `CHANGE_LOG.tsv` holds only "
            'the rows earlier tasks synced.'
        )
    return (
        'Ads API: this store is not authorized with the ads service, so '
        '`vibe_seller_ads_call` refuses it — do not call it for this store, '
        'even where the task or its plan mentions the API.'
    )
