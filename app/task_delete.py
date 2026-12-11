"""Shared task deletion logic.

Used by:
- ``DELETE /api/tasks/{id}`` (user-initiated, see app/routers/tasks.py)
- daily auto-cleanup job (see app/scheduler/task_cleanup.py)

Deletes child rows that have FKs to ``tasks.id`` (no cascade in
SQLite), unlinks any sub-tasks, removes the task workspace dir and
Claude Code's transcripts on disk, and finally drops the row.
"""

import asyncio
import logging
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend_manager import agent_manager
from app.ai.stop_gates import clear_skill_bindings, reset_attempts
from app.ai.stop_gates.ad_changes import remove_approvals
from app.models.task import Task
from app.models.task_attachment import TaskAttachment
from app.models.task_message import TaskMessage
from app.task_states import ACTIVE, TaskStatus
from app.telemetry_tasks import send_task_cancelled
from app.workspace.manager import VIBE_SELLER_DIR
from app.workspace.task_links import remove_task_workspace
from app.workspace.task_transcripts import remove_task_transcripts

logger = logging.getLogger(__name__)


def _task_workspace_dir(task_id: str) -> Path:
    """Resolve a task's on-disk workspace path safely."""
    tasks_root = (VIBE_SELLER_DIR / 'tasks').resolve()
    candidate = (tasks_root / task_id).resolve()
    if not candidate.is_relative_to(tasks_root):
        raise ValueError(
            f'Refusing to resolve task dir outside root: {task_id}'
        )
    return candidate


def clear_gate_state(task_id: str) -> None:
    """Drop a task's gate counters, frozen ad approval and skill bindings.

    Blocking (file unlink) — call off the event loop.

    The durable skill→task bindings go with the other gate state on
    every path that calls this: task deletion, and retry — which is a
    fresh start (the workspace, the declarations and the approvals all
    go; a retried run checked by the gates of a skill it never loaded
    would be reviewed against work it is not doing). A follow-up keeps
    them: it continues the same work, and the gates a loaded skill
    declared are that work's contract until a result ships.
    """
    reset_attempts(task_id)
    clear_skill_bindings(task_id)
    try:
        remove_approvals(task_id)
    except OSError:
        logger.warning(
            'Failed to remove approved changes for %s', task_id, exc_info=True
        )


async def collect_descendants(db: AsyncSession, root_task_id: str) -> list[str]:
    """Return ``root`` followed by every descendant task id (BFS).

    Order matters: callers process children before parents so the
    final ``DELETE`` on the root happens after all FK references
    are gone.

    Public because it is part of the DELETE GUARD, not an
    implementation detail of this module: the MCP guidance asks the
    same question ("is anything in this tree running?") through
    :func:`active_in_subtree`, so the guidance and the route can never
    disagree about whether a delete is allowed.
    """
    order: list[str] = [root_task_id]
    frontier: list[str] = [root_task_id]
    seen = {root_task_id}
    while frontier:
        result = await db.execute(
            select(Task.id).where(Task.parent_task_id.in_(frontier))
        )
        next_ids = [row[0] for row in result.all() if row[0] not in seen]
        if not next_ids:
            break
        order.extend(next_ids)
        seen.update(next_ids)
        frontier = next_ids
    return order


async def active_in_subtree(
    db: AsyncSession, ids: list[str]
) -> list[tuple[str, str]]:
    """The ACTIVE tasks among *ids* — ``(id, status)`` pairs.

    ONE implementation of the delete guard. The route raises while
    any of them is ACTIVE (a tree with a running task in it cannot
    be deleted), and the MCP guidance drops ``delete_task`` from its
    next-actions when there are any — so the guidance can never
    promise a delete the route refuses.
    """
    active_states = {s.value for s in ACTIVE}
    rows = (
        await db.execute(
            select(Task.id, Task.status).where(
                Task.id.in_(ids),
                Task.status.in_(active_states),
            )
        )
    ).all()
    return [(row[0], row[1]) for row in rows]


async def delete_task(
    db: AsyncSession,
    task_id: str,
    *,
    allow_active: bool = False,
) -> bool:
    """Cascade-delete a task and its full subtree.

    Children are deleted before parents so FK constraints stay
    satisfied. Returns True if at least one row was deleted, False
    if the root task was not found. Raises ValueError if any task
    in the subtree is ACTIVE and ``allow_active`` is False — the
    HTTP endpoint translates that into 409 so the user stops the
    in-flight task first.
    """
    root = await db.get(Task, task_id)
    if not root:
        return False

    ids = await collect_descendants(db, task_id)

    if not allow_active:
        active_rows = await active_in_subtree(db, ids)
        if active_rows:
            statuses = ', '.join(sorted({r[1] for r in active_rows}))
            raise ValueError(
                f'Cannot delete task tree: {len(active_rows)} task(s) '
                f'in status {{{statuses}}} — stop them first'
            )

    # Best-effort: stop any running agent for every task in the
    # subtree before we touch their rows.
    for tid in ids:
        try:
            await agent_manager.stop(tid)
        except Exception:
            logger.debug('agent_manager.stop failed for %s', tid, exc_info=True)

    # Bulk-delete dependent rows: one query per child table covers
    # the whole subtree (not one per task).
    for model in (TaskMessage, TaskAttachment):
        await db.execute(delete(model).where(model.task_id.in_(ids)))

    doomed = (
        (await db.execute(select(Task).where(Task.id.in_(ids)))).scalars().all()
    )
    for t in doomed:
        if t.status not in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            send_task_cancelled(t)

    # Delete Task rows leaves → root so each parent's children are
    # gone before its own row drops (matters when SQLite is run with
    # PRAGMA foreign_keys=ON). Delete is a synchronous user action,
    # so we don't loop to catch hypothetical concurrent inserts under
    # the subtree — if one slipped in, the FK constraint fails loudly
    # rather than silently orphaning.
    for tid in reversed(ids):
        await db.execute(delete(Task).where(Task.id == tid))
    await db.commit()

    # Remove workspace dirs off the event loop.
    for tid in ids:
        await asyncio.to_thread(clear_gate_state, tid)
        try:
            task_dir = _task_workspace_dir(tid)
        except ValueError:
            continue
        if task_dir.exists():
            # remove_task_workspace clears the shared-resource links
            # (POSIX symlinks / Windows junctions) before rmtree, so a
            # junction can never be followed into shared knowledge/stores.
            # Best-effort: the task rows are already committed above, so a
            # workspace-removal error must not bubble up as a 500.
            try:
                await asyncio.to_thread(remove_task_workspace, task_dir)
            except OSError:
                logger.warning(
                    'Failed to remove task workspace %s',
                    task_dir,
                    exc_info=True,
                )
        # Claude Code's transcripts and task list live outside the task
        # dir and would outlive the task.
        await asyncio.to_thread(
            remove_task_transcripts, tid, home=VIBE_SELLER_DIR
        )
    return True


async def list_expired_task_ids(
    db: AsyncSession,
    *,
    older_than_iso: str,
) -> list[str]:
    """Return ids of cleanup-eligible tasks.

    Eligibility (auto-cleanup is conservative — manual delete is
    not constrained by these rules):
    - status COMPLETED or FAILED
    - updated_at older than ``older_than_iso``
    - NOT ``is_plan_only`` (these are the frozen plan authors for
      Schedules; deleting one strands the schedule's plan history)
    - NOT a parent (anything else points at it via parent_task_id).
      Fanout / scheduled parents stay around so the user can still
      see the run summary; only leaves get reaped.
    """
    parent_ids_subq = (
        select(Task.parent_task_id)
        .where(Task.parent_task_id.is_not(None))
        .distinct()
        .subquery()
    )
    result = await db.execute(
        select(Task.id).where(
            Task.status.in_(('completed', 'failed')),
            Task.updated_at < older_than_iso,
            Task.is_plan_only.is_(False),
            ~Task.id.in_(select(parent_ids_subq.c.parent_task_id)),
        )
    )
    return [row[0] for row in result.all()]
