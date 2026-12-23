"""The ``create_task`` tool and the ``upload_file`` staging tool,
split out of ``tools_tasks.py`` when attachments pushed that module
past the repo's 800-line limit. The contract is documented in
``tools.py``; what is special to these tools — the attachment flow,
base64 or presigned — is documented inline below.
"""

from app import attachment_uploads
from app.agent_mcp.files import (
    as_upload_file,
    consume_upload_files,
    decode_upload,
)
from app.agent_mcp.registry import schema, tool
from app.agent_mcp.support import (
    GUIDE_TROUBLESHOOTING,
    ErrorCode,
    McpContext,
    ToolError,
    call_route,
    guidance_for,
    require,
)
from app.models.task import Task
from app.routers import attachments as attachments_route, tasks as tasks_route
from app.schemas.task import TaskCreate


@tool(
    'upload_file',
    'Stage a file for a task or a message WITHOUT passing its bytes '
    'through the model. Returns a short-lived SIGNED put_url your '
    'shell can upload to with no token, plus an upload_id you then '
    'pass in create_task or send_message as attachment_uploads. '
    'PREFERRED over base64 attachments whenever you have a shell: a '
    'model hand-copying base64 corrupts files. size must be the '
    "file's exact byte size — it is part of the signature, and a PUT "
    'whose body does not match it is refused. One PUT per URL; it '
    'expires (~15 min) and a fresh upload_file call mints another.',
    schema(
        {
            'filename': {
                'type': 'string',
                'description': 'The name the task will see.',
            },
            'mime_type': {
                'type': 'string',
                'description': "The file's type, e.g. application/pdf.",
            },
            'size': {
                'type': 'integer',
                'minimum': 1,
                'description': (
                    'The exact file size in bytes (part of the '
                    'signature). Run `wc -c <file>` if unsure.'
                ),
            },
        },
        required=['filename', 'mime_type', 'size'],
    ),
)
async def upload_file(ctx: McpContext, args: dict) -> dict:
    filename = require(args, 'filename')
    mime_type = require(args, 'mime_type')
    try:
        record = attachment_uploads.create_upload(
            ctx.user.id,
            filename,
            mime_type,
            args.get('size'),
            str(ctx.request.base_url),
        )
    except attachment_uploads.UploadError as exc:
        raise ToolError(exc.message, guide=GUIDE_TROUBLESHOOTING) from exc
    return {
        'upload_id': record['upload_id'],
        'put_url': record['put_url'],
        'filename': record['filename'],
        'mime_type': record['mime_type'],
        'size': record['size'],
        'expires_at': record['expires_at'],
        'curl': (
            f"curl -fsS -X PUT --data-binary @<file> '{record['put_url']}'"
        ),
        'note': (
            'PUT the file to put_url from your shell (no token '
            'needed), then pass the upload_id in attachment_uploads '
            'on create_task or send_message. The URL expires at '
            'expires_at and takes exactly one PUT of exactly size '
            'bytes; call upload_file again for a fresh one.'
        ),
    }


@tool(
    'create_task',
    'Store work (reports, ads, listings, orders) is done by creating '
    'a Vibe Seller task, not by scripting it yourself. '
    'Start a job (下载报表 download a report, 查广告 check ads, 调价 '
    'change a price, any store work). The work loop is: create_task '
    '→ wait_task (call it in a loop — it returns the moment the task '
    'needs you or finishes) → task_files (the files the run '
    'produced). The task runs the same way it would '
    'if a person created it in the UI: the description is the '
    'instruction to the agent (and when only a title is given, the '
    'title is the instruction), and the agent may ask questions, '
    'produce a plan, or both. Omit profile_id to use the account '
    "owner's default AI profile.\n\n"
    "TO PLAN OR NOT: omit plan_mode to use the owner's default "
    '(as the web UI does) — pass plan_mode: false to run straight '
    'through (pending → running → completed, stopping only if the '
    'agent asks a question), and plan_mode: true to plan first and '
    'wait for review_plan. '
    'Plan first for anything that changes a store (ads, prices, '
    'listings, money); run directly for read-only or reporting work. '
    'A go-ahead the user gives before the plan exists (e.g. "the '
    'plan is fine, go ahead") approves that plan when it arrives — '
    'it never turns planning off.',
    schema(
        {
            'description': {
                'type': ['string', 'null'],
                'description': (
                    'What the agent should do — the task instruction. '
                    'Write it as if to a colleague: no mechanics, no '
                    'tool names. Either this or title is required; '
                    'when omitted, the title is used as the '
                    'instruction.'
                ),
            },
            'title': {
                'type': ['string', 'null'],
                'description': (
                    'A short label for the task list. Either this or '
                    'description is required: with no description the '
                    'title doubles as the instruction, and with no '
                    'title one is derived from the description.'
                ),
            },
            'store_id': {
                'type': ['string', 'null'],
                'description': (
                    'The store to act on. Omit for a store-less task.'
                ),
            },
            'plan_mode': {
                'type': ['boolean', 'null'],
                'description': (
                    'true to plan first and wait for review_plan; false '
                    "to run straight through. Omit to use the owner's "
                    'default, as the web UI does. Work that changes a '
                    'store is true even when the user already said '
                    'go ahead — their go-ahead approves the plan.'
                ),
            },
            'profile_id': {
                'type': ['string', 'null'],
                'description': (
                    'AI profile to run under. Omit to use the account '
                    "owner's default profile."
                ),
            },
            'platform': {
                'type': ['string', 'null'],
                'description': (
                    'The marketplace this task targets on its store, '
                    'e.g. amazon or noon (optional — narrows a store '
                    'that sells on several; the store lists its '
                    'platforms).'
                ),
            },
            'country': {
                'type': ['string', 'null'],
                'description': (
                    'The marketplace country code this task targets, '
                    'e.g. SA or AE (optional; the store lists its '
                    'countries).'
                ),
            },
            'attachments': {
                'type': 'array',
                'description': (
                    'Files for the agent to work on (a product image, '
                    'a PDF): {filename, mime_type, content_base64, '
                    'sha256?}, each up to 10 MB. They land in the task '
                    'workspace BEFORE the agent starts, exactly like '
                    'an upload in the web UI create dialog. Allowed '
                    'types: png, jpeg, gif, webp, pdf. PREFER '
                    'upload_file + attachment_uploads when you have a '
                    'shell — hand-copied base64 corrupts files; when '
                    'you do send base64, include the sha256 so a '
                    'truncated copy is refused instead of stored.'
                ),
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
                'description': (
                    'Files staged with upload_file, by upload_id — '
                    'the shell-friendly, corruption-proof alternative '
                    'to attachments (preferred whenever you have a '
                    'shell). They land in the task workspace the same '
                    'way base64 attachments do.'
                ),
            },
        },
    ),
)
async def create_task(ctx: McpContext, args: dict) -> dict:
    # A task needs SOME human intent text — but clients legitimately
    # send it as a title only (a request like "check last week's ads"
    # is a complete task on its own). description falls back to the
    # title; the title falls back to a description-derived label.
    raw_description = args.get('description')
    raw_title = args.get('title')
    description = (
        raw_description.strip() if isinstance(raw_description, str) else ''
    )
    title = raw_title.strip() if isinstance(raw_title, str) else ''
    if not description and not title:
        raise ToolError(
            'create_task needs a task instruction: pass description '
            '(what the agent should do) or title, at least one '
            'non-blank',
            guide=GUIDE_TROUBLESHOOTING,
        )
    description = description or title
    raw_attachments = args.get('attachments') or []
    if not isinstance(raw_attachments, list):
        raise ToolError(
            'attachments must be an array', guide=GUIDE_TROUBLESHOOTING
        )
    # Mirror the UI's create-with-files flow (frontend
    # submitCreateTask.ts): the task is created DEFERRED, the files
    # land in its workspace, and only then does it start — so the
    # agent's first prompt already sees them. Both channels produce
    # the same (filename, mime_type, bytes) tuples: base64 decoded
    # here, presigned uploads consumed from staging.
    uploads = [decode_upload(item) for item in raw_attachments]
    uploads.extend(
        consume_upload_files(ctx, args.get('attachment_uploads') or [])
    )
    data = TaskCreate(
        # Blank → derived from the description, then AI-upgraded
        # (app/task_title.py), the same as the UI's create dialog.
        title=title or None,
        description=description,
        store_id=args.get('store_id') or None,
        plan_mode=args.get('plan_mode'),
        profile_id=args.get('profile_id') or None,
        platform=args.get('platform') or None,
        country=args.get('country') or None,
        defer_start=bool(uploads),
    )
    task = await call_route(
        tasks_route.create_task, data, db=ctx.db, current_user=ctx.user
    )
    attached = []
    try:
        for filename, mime_type, payload in uploads:
            record = await call_route(
                attachments_route.upload_attachment,
                task.id,
                as_upload_file(filename, mime_type, payload),
                db=ctx.db,
                _user=ctx.user,
            )
            attached.append({
                'id': record['id'],
                'file_name': record['file_name'],
                'file_size': record['file_size'],
            })
        if uploads:
            # The resume half of the deferred create: the same route the
            # UI's "upload then start" chain ends on.
            await call_route(
                tasks_route.start_task, task.id, db=ctx.db, _user=ctx.user
            )
    except Exception as exc:
        # A deferred task whose upload or start failed stays PENDING
        # forever — no agent is attached, no error column is set, no
        # SSE event fires (the UI routes this through onStartError for
        # exactly that reason; an agent has no screen). Delete what was
        # just created and report, so the caller can retry instead of
        # following a task that will never run.
        try:
            await call_route(
                tasks_route.delete_task,
                task.id,
                db=ctx.db,
                _user=ctx.user,
            )
        except Exception:
            raise ToolError(
                f'Attachments upload/start failed ({exc}) and cleaning '
                f'up the created task {task.id} failed too — it is '
                'PENDING and will never start; stop/delete it before '
                'retrying.',
                code=ErrorCode.CONFLICT,
                next_step={'tool': 'stop_task', 'args': {'task_id': task.id}},
            ) from exc
        raise ToolError(
            f'Attachments upload/start failed ({exc}) — the task was '
            'deleted again; nothing half-created was left behind. '
            'Retry the create.',
            guide=GUIDE_TROUBLESHOOTING,
        ) from exc
    fresh = await ctx.db.get(Task, task.id)
    return {
        **await guidance_for(ctx, fresh or task),
        'task_id': task.id,
        'status': (fresh or task).status,
        'store_id': task.store_id,
        'plan_mode': task.plan_mode,
        'ai_profile_id': task.ai_profile_id,
        'attachments': attached,
    }
