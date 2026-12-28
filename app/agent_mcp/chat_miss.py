"""What a chat tool's id-shaped miss answers with.

A chat agent copies a task id out of a notice by hand, and the turn
that words a report has only the read tools — ``list_tasks`` is not a
move it can make. When a chat's task lookup misses, the error names the
tasks this chat follows and, when a mistyped id clearly starts like one,
makes the same read call with that id the next step. External agents
keep the plain not-found with its listing step.
"""

from app.agent_mcp.support import ErrorCode, ToolError
from app.chat_channels import context as chat_context
from app.telemetry_via import CHAT_BOT, current_via

#: Tools whose whole call is the task id: with the id corrected, the
#: same call is the next step.
_TASK_READ_TOOLS = frozenset({
    'get_task',
    'task_files',
    'get_pending_questions',
})
#: Most tasks one chat error lists.
_CHAT_LISTED = 8


async def explain_miss(
    error: ToolError, tool: str, arguments: dict
) -> ToolError:
    """*error*, plus this chat's own tasks when a chat tool missed a task
    id (and the corrected call as ``next_step`` for a near miss)."""
    if current_via() != CHAT_BOT or error.code is not ErrorCode.NOT_FOUND:
        return error
    wanted = arguments.get('task_id')
    if not isinstance(wanted, str) or not wanted:
        return error
    tasks = await chat_context.chat_tasks()
    if not tasks:
        return error
    nearest = chat_context.nearest_task(wanted, tasks)
    listed = '; '.join(
        f'"{title}" (task_id {task_id})'
        for task_id, title in tasks[:_CHAT_LISTED]
    )
    parts = [f'{error.message}.']
    if nearest:
        title = next(t for i, t in tasks if i == nearest)
        parts.append(f' Did you mean task_id {nearest} ("{title}")?')
    parts.append(f' Tasks of this chat: {listed}.')
    next_step = error.next_step
    if nearest and tool in _TASK_READ_TOOLS:
        next_step = {'tool': tool, 'args': {'task_id': nearest}}
    return ToolError(
        ''.join(parts),
        code=error.code,
        next_step=next_step,
        retry_after_s=error.retry_after_s,
        guide=error.guide,
    )
