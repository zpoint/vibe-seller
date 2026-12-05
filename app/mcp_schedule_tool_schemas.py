"""MCP tool schema for drafting a schedule from the conversation.

Split out of ``app/mcp_tool_schemas.py`` to keep each module under the
repo's 800-line cap; ``TOOLS`` splices ``SCHEDULE_DRAFT_TOOLS`` in.

Always loaded: the call is triggered by the user's wording ("make this
a scheduled task"), and a deferred tool the model must first think to
search for is one it will sometimes miss — it then improvises (a
reminder, a promise, nothing) and the user's schedule never appears.
"""

from app.mcp_ad_tool_schemas import _ALWAYS_LOADED

_TIMING_TYPES = ['minutes', 'hours', 'days', 'weekly', 'monthly']

SCHEDULE_DRAFT_TOOLS = [
    {
        'name': 'vibe_seller_draft_schedule',
        **_ALWAYS_LOADED,
        'description': (
            'Turn the work in this conversation into a schedule the USER '
            'saves. Call it when the user wants this work to repeat — '
            '"make this a scheduled task", "do this every Monday", '
            '"把这个创建成定时任务", "每天自动跑一次". You never create a '
            "schedule yourself: this opens the app's create-schedule form "
            'for the user, prefilled with your draft; they choose when it '
            'runs and press Create.\n\n'
            'Asking for a schedule is not asking for the work now: what '
            'the runs will deliver (send to a group, post, email, change '
            'something) belongs in the prompt, not done in this turn, '
            'unless the user also asks for it now.\n\n'
            'Write the draft for a future run that sees NONE of this '
            'conversation:\n'
            "- `prompt`: what each run does, in the user's language — the "
            'outcome, the steps in order (export A, then compute B from '
            'it, then send it to C), the rules the user settled on, and '
            'where the result goes. Dates relative to the run ("yesterday", '
            '"the last full week"), never this run\'s dates. Only the work '
            "to repeat: not this chat's exploring, detours or one-off "
            'questions.\n'
            '- `context` (markdown, like a README): what this conversation '
            'learned that lets the next run succeed on its first try — how '
            'to reach the page and which controls to use, export settings, '
            'column meanings, formulas, thresholds, recipients or chat '
            'groups, problems hit and how they were solved. Facts, not '
            "this run's data or results.\n"
            '- Timing: only what the user said ("每周一早上9点" → '
            '`weekly`, `schedule_day` 1, `09:00`). If they said nothing, '
            'leave all timing out and do not ask — they pick it in the '
            'form.\n'
            "- Store: a store task's schedule is for its own store. In a "
            'task across all stores, pass `store_id` when all the work was '
            'on one store, `per_store: true` when every store should '
            'repeat the same steps on its own, and neither for one run '
            'that works across stores.\n\n'
            'After the call, end your turn with one short line: the form '
            'is already in front of the user.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'title': {
                    'type': 'string',
                    'description': "Short name, in the user's language.",
                },
                'prompt': {
                    'type': 'string',
                    'description': 'The instruction every run follows.',
                },
                'context': {
                    'type': 'string',
                    'description': (
                        'Markdown README of what this conversation '
                        'learned (optional).'
                    ),
                },
                'schedule_type': {
                    'type': 'string',
                    'enum': _TIMING_TYPES,
                    'description': 'Only when the user said how often.',
                },
                'interval_value': {
                    'type': 'integer',
                    'description': (
                        'Every N units of schedule_type (default 1).'
                    ),
                },
                'schedule_time': {
                    'type': 'string',
                    'description': 'HH:MM, only when the user said it.',
                },
                'schedule_day': {
                    'type': 'integer',
                    'description': (
                        'weekly: 1=Monday … 7=Sunday; monthly: 1-31. '
                        'Required with those two types.'
                    ),
                },
                'timezone': {
                    'type': 'string',
                    'description': ('IANA zone, only when the user named one.'),
                },
                'store_id': {
                    'type': 'string',
                    'description': (
                        'Task across all stores only: the one store all '
                        'the work was on.'
                    ),
                },
                'per_store': {
                    'type': 'boolean',
                    'description': (
                        'Task across all stores only: run the steps '
                        'once for every store.'
                    ),
                },
            },
            'required': ['title', 'prompt'],
        },
    },
]
