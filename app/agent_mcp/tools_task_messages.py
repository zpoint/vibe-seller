"""``send_message`` — a follow-up message to a task, with files.

Split out of ``tools_tasks.py`` when presigned uploads pushed that
module past the repo's 800-line limit; the contract it follows is
documented in ``tools.py``.
"""

from typing import Any

from app.agent_mcp.capabilities import Capabilities
from app.agent_mcp.files import (
    as_upload_file,
    consume_upload_files,
    decode_upload,
)
from app.agent_mcp.registry import capability_schema, schema, tool
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    McpContext,
    ToolError,
    call_route,
    callers_default_profile,
    guidance_for,
    require,
)
from app.models.task import Task
from app.routers import (
    tasks_conversation as conversation_route,
    tasks_files as tasks_files_route,
)

_SEND_MESSAGE = (
    'Send a follow-up message to a task. It reaches the running agent '
    'as its next turn; on a finished task it resumes the work, and on '
    'a waiting task it wakes it. send_message CONTINUES the same task '
    '— it keeps the plan, the transcript and the progress — so use it '
    'for a mid-way or transient error and for follow-ups; use '
    'retry_task when the approach or the inputs were wrong. Use '
    'send_message for the SAME request — an answer, a correction, '
    'more detail or a continuation; a new ask or deliverable (another '
    'period, a report or file, a separate check) is a new create_task, '
    'even while another task on that store is running. '
    'WARNING: on a task parked at `planned` the message is a plan '
    'REJECTION — the text becomes the re-plan feedback (the route '
    'treats any incoming message as the reject verdict). Use '
    'review_plan there, never a clarification.'
)

_SEND_MESSAGE_ATTACHMENTS = (
    ' attachments: files the agent should work on next (same shape and '
    'limits as create_task) — they reach the agent with this message, '
    'as an upload in the chat bar does.'
)

_SEND_MESSAGE_STAGED = (
    ' Files the user sent are listed in a notice with upload_id: pass '
    'those ids in attachment_uploads.'
)

_ATTACHMENTS_ARG = (
    'Files to attach to this message: {filename, mime_type, '
    'content_base64, sha256?}, each up to 10 MB (png, jpeg, gif, '
    'webp, pdf). They become visible to the agent when the message is '
    'delivered.'
)

_ATTACHMENTS_SHELL = (
    ' PREFER upload_file + attachment_uploads when you have a shell '
    '— hand-copied base64 corrupts files; when you do send base64, '
    'include the sha256 so a truncated copy is refused instead of '
    'stored.'
)

_SEND_UPLOADS_ARG = (
    'Files staged with upload_file, by upload_id — the shell-friendly '
    'alternative to attachments. They reach the agent with the '
    'message the same way base64 attachments do.'
)

_SEND_UPLOADS_CHAT = (
    'Files the user sent are listed in a notice with upload_id: pass '
    'those ids here. They reach the agent with this message.'
)


def _send_message_description(caps: Capabilities) -> str:
    return _SEND_MESSAGE + (
        _SEND_MESSAGE_STAGED
        if caps.staged_uploads
        else _SEND_MESSAGE_ATTACHMENTS
    )


@capability_schema
def _send_message_schema(caps: Capabilities) -> dict:
    attachments = _ATTACHMENTS_ARG + _ATTACHMENTS_SHELL
    uploads = _SEND_UPLOADS_CHAT if caps.staged_uploads else _SEND_UPLOADS_ARG
    built = schema(
        {
            'task_id': {'type': 'string', 'description': 'The task id.'},
            'message': {
                'type': 'string',
                'description': 'The message.',
            },
            'profile_id': {
                'type': ['string', 'null'],
                'description': (
                    'AI profile to use. Omitted → your default profile, '
                    'as the web UI does; pass profile_id to choose '
                    'another.'
                ),
            },
            'attachments': {
                'type': 'array',
                'description': attachments,
                'items': {
                    'type': 'object',
                    'properties': {
                        'filename': {'type': 'string'},
                        'mime_type': {'type': 'string'},
                        'content_base64': {'type': 'string'},
                        'sha256': {
                            'type': 'string',
                            'description': (
                                "Optional: the file's SHA-256 hex — "
                                'a mismatch is refused.'
                            ),
                        },
                    },
                    'required': [
                        'filename',
                        'mime_type',
                        'content_base64',
                    ],
                    'additionalProperties': False,
                },
            },
            'attachment_uploads': {
                'type': 'array',
                'items': {'type': 'string'},
                'description': uploads,
            },
        },
        required=['task_id'],
    )
    if caps.staged_uploads:
        # A chat has no bytes to encode: its files are already staged.
        del built['properties']['attachments']
    return built


@tool('send_message', _send_message_description, _send_message_schema)
async def send_message(ctx: McpContext, args: dict) -> dict:
    task_id = require(args, 'task_id')
    # The send bar sends text only, attachments only, or both — the
    # route accepts an empty content when attachment_ids is present.
    content = args.get('message')
    if not isinstance(content, str):
        content = ''
    content = content.strip()
    raw_attachments = args.get('attachments') or []
    if not isinstance(raw_attachments, list):
        raise ToolError(
            'attachments must be an array', guide=GUIDE_TROUBLESHOOTING
        )
    raw_upload_ids = args.get('attachment_uploads') or []
    if not content and not raw_attachments and not raw_upload_ids:
        raise ToolError('message is required', guide=GUIDE_TROUBLESHOOTING)
    uploads = [decode_upload(item) for item in raw_attachments]
    uploads.extend(consume_upload_files(ctx, raw_upload_ids))

    # Mirror the UI's chat flow (useChatUploads + sendChatMessage):
    # files are STAGED outside the agent's cwd first, and the message
    # carries their staged ids — the server promotes them into the
    # workspace at delivery, the one moment the agent sees them.
    staged_ids = []
    for filename, mime_type, payload in uploads:
        staged = await call_route(
            tasks_files_route.stage_task_file,
            task_id,
            as_upload_file(filename, mime_type, payload),
            _user=ctx.user,
        )
        staged_ids.append(staged.id)

    body: dict[str, Any] = {
        'content': content,
        'profile_id': (args.get('profile_id') or callers_default_profile(ctx)),
    }
    if staged_ids:
        body['attachment_ids'] = staged_ids
    result = await call_route(
        conversation_route.send_task_message,
        task_id,
        body,
        request=ctx.request,
        db=ctx.db,
        _user=ctx.user,
    )
    fresh = await ctx.db.get(Task, task_id)
    return {
        **(result or {'ok': True}),
        **(await guidance_for(ctx, fresh) if fresh else {}),
    }
