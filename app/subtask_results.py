"""What a parent's agent is told once its sub-tasks have all ended.

The parent of a per-store split is woken when its last sub-task ends,
and its own agent writes the answer from their results (see
``app.task_children.wake_if_children_done``). Each sub-task gets its own
Markdown section, so two results never run together, and a long one is
cut at a word boundary with a pointer to the sub-task (which holds the
full text) — never mid-word, losing the answer.
"""

from collections.abc import Iterable
import hashlib
import json
from typing import TYPE_CHECKING

from app.task_states import TaskStatus

if TYPE_CHECKING:
    from app.models.task import Task

# Per sub-task. A store report runs to a few thousand characters; the
# rest stays one click away in its sub-task.
MAX_CHILD_CHARS = 6000


def children_fingerprint(rows: Iterable[tuple]) -> str:
    """SHA-256 of sub-task outcomes, in a stable order.

    *rows* yields ``(id, status, title, result, error, created_at)``:
    the facts ``child_sections`` renders for each sub-task, plus the
    ids. Two calls give the same value exactly when the agent was
    handed the same outcomes.
    """
    entries = sorted(
        (
            (
                str(created_at or ''),
                str(child_id),
                [str(child_id), str(status), title, result, error],
            )
            for child_id, status, title, result, error, created_at in rows
        ),
        key=lambda entry: (entry[0], entry[1]),
    )
    payload = json.dumps([entry[2] for entry in entries], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def children_snapshot(kids: Iterable['Task']) -> str:
    """Fingerprint of the sub-task outcomes a parent's agent is handed."""
    return children_fingerprint(
        (k.id, k.status, k.title, k.result, k.error, k.created_at) for k in kids
    )


CHILDREN_DONE_INSTRUCTION = (
    'Every sub-task you delegated has ended; their outcomes are below. '
    "Write the final answer to the user's request now: combine these "
    'results with your own earlier findings, say which sub-tasks '
    'failed and what is missing because of it, and record the answer '
    "with vibe_seller_set_task_result. Do not redo a sub-task's work "
    'yourself; a failed one can be retried by the user.'
)


def _clip(text: str) -> str:
    text = text.strip()
    if len(text) <= MAX_CHILD_CHARS:
        return text
    cut = text[:MAX_CHILD_CHARS]
    space = cut.rfind(' ')
    if space > MAX_CHILD_CHARS // 2:
        cut = cut[:space]
    return cut.rstrip() + ' … (full result in the subtask)'


def child_sections(children: list['Task']) -> str:
    """One Markdown section per sub-task: outcome, title, result."""
    sections: list[str] = []
    for k in children:
        icon = '✓' if k.status == TaskStatus.COMPLETED else '✗'
        title = k.title or k.id[:8]
        detail = _clip(k.result or k.error or '')
        sections.append(f'### {icon} {title}\n\n{detail}'.rstrip())
    return '\n\n'.join(sections)


def children_done_context(children: list['Task']) -> str:
    """The wake context of a parent whose sub-tasks have all ended."""
    return f'{CHILDREN_DONE_INSTRUCTION}\n\n{child_sections(children)}'
