"""The wait-condition read check — one refusal, then the caveat path.

A result that ends in a wait-condition the parser cannot read used to
finish silently: the wait was dropped, nobody told (the finalize-side
caveat, ``note_dropped_wait``, came later). This gate spends the one
round the framework gives every check ON THE AGENT: the submission is
refused once with what is wrong and the shape that reads, so a model
that merely mistyped the fence can fix it in place; whatever is still
unreadable on the next submission passes through to the existing
caveat — never a second refusal.

Scope: the submission door (``set_task_result``). A run that ends on
its streamed final reply without a submission never passes here — that
door keeps the finalize caveat alone.
"""

from __future__ import annotations

from app.ai.claude_backend_utils import parse_wait_condition
from app.ai.question_policy import wait_signal_in
from app.ai.stop_gates import GateDeny, attempt_count

GATE = 'wait_condition'

#: What the agent is told, once. Positive, with the reason and the
#: working shape — never a tool name.
REASON = (
    "Your result ends with a wait-condition the server can't read, so "
    'the task would finish instead of waiting. If you mean to wait, '
    'rewrite it as the fenced block from the waiting instruction '
    '(```wait-condition … ``` with at least `reason:`). If you don’t '
    'mean to wait, remove it and finish.'
)


def check(result_text=None, task_id=None, rules=None) -> GateDeny | None:
    """Refuse an unreadable wait-condition once; silent after its round.

    None (no denial) when the block parses, when no wait signal is
    present, and when this gate already had its round on the task —
    the second unreadable submission passes to ``note_dropped_wait``,
    which attaches the user-facing caveat at finalize.
    """
    if not result_text or not task_id:
        return None
    if parse_wait_condition(result_text) is not None:
        return None
    if not wait_signal_in(result_text):
        return None
    if attempt_count(task_id, GATE) >= 1:
        # The round is spent: the next unreadable submission ships to
        # the finalize caveat (``note_dropped_wait``), never back here.
        return None
    return GateDeny(gate=GATE, reason=REASON)
