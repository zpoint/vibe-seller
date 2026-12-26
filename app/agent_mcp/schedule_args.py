"""Arguments shared by the schedule tools: files and edit fields.

Split from ``tools_schedules.py`` (size limit): the attachment
schema and staging, and which ``update_schedule`` fields are edits.
"""

import asyncio

from app.agent_mcp.capabilities import Capabilities
from app.agent_mcp.files import consume_upload_files, decode_uploads
from app.agent_mcp.support import McpContext
from app.schedule_attachments import stage_bytes

# Fields update_schedule forwards to the PUT route, mapped from the
# tool's arguments. ``paused`` and ``replan`` are NOT here — they map
# to the /pause, /resume and /replan routes (and ScheduleUpdate
# rejects unknown fields outright).
_EDIT_FIELDS = (
    'title',
    'description',
    'schedule_type',
    'schedule_time',
    'schedule_day',
    'interval_value',
    'timezone',
    'ai_profile_id',
    'fanout_serial',
    'finalize_description',
    'plan_version',
)
# For these, an explicit null is a real edit (clear the finalize
# step, unpin the profile, turn fanout_serial off); for the rest a
# null can only mean "leave alone" and is dropped.
# The files every fire gets, the two ways a file reaches /api/mcp —
# the same arguments create_task takes.
_SCHEDULE_ATTACHMENTS_SHELL = (
    ' PREFER upload_file + attachment_uploads when you have a shell.'
)

_SCHEDULE_UPLOADS_ARG = (
    'Files staged with upload_file, by upload_id — the same files '
    'as attachments, without base64.'
)

_SCHEDULE_UPLOADS_CHAT = (
    'Files the user sent are listed in a notice with upload_id: pass '
    'those ids here. Every run gets them as its uploaded files.'
)


def _file_args(caps: Capabilities) -> dict:
    uploads = (
        _SCHEDULE_UPLOADS_CHAT if caps.staged_uploads else _SCHEDULE_UPLOADS_ARG
    )
    args = {
        'attachments': {
            'type': 'array',
            'description': (
                'Files every run gets as its uploaded files (a SKU '
                'list, a template): {filename, mime_type, '
                'content_base64, sha256?}, each up to 10 MB — exactly '
                'like an upload in the web UI schedule form.'
            )
            + _SCHEDULE_ATTACHMENTS_SHELL,
            'items': {
                'type': 'object',
                'properties': {
                    'filename': {'type': 'string'},
                    'mime_type': {'type': 'string'},
                    'content_base64': {'type': 'string'},
                    'sha256': {'type': 'string'},
                },
                'required': ['filename', 'mime_type', 'content_base64'],
                'additionalProperties': False,
            },
        },
        'attachment_uploads': {
            'type': 'array',
            'items': {'type': 'string'},
            'description': uploads,
        },
    }
    if caps.staged_uploads:
        del args['attachments']  # a chat has no bytes to encode
    return args


async def _staged_files(ctx: McpContext, args: dict) -> list[str]:
    """Stage the call's files as the schedule form does; their ids."""
    uploads = decode_uploads(args.get('attachments') or [])
    uploads.extend(
        consume_upload_files(ctx, args.get('attachment_uploads') or [])
    )
    return [
        (await asyncio.to_thread(stage_bytes, name, data, mime)).id
        for name, mime, data in uploads
    ]


_PRESENCE_FIELDS = frozenset({
    'description',
    'schedule_day',
    'timezone',
    'ai_profile_id',
    'finalize_description',
    'fanout_serial',
})


def _edit_fields(args: dict) -> dict:
    """The PUT body fields actually present in the tool arguments."""
    fields: dict = {}
    for key in _EDIT_FIELDS:
        if key in _PRESENCE_FIELDS:
            if key in args:
                fields[key] = args[key]
        elif args.get(key) is not None:
            fields[key] = args[key]
    return fields
