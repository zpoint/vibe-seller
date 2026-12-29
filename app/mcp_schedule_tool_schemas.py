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
            'Turn the work in this conversation into a schedule the user '
            "saves. Call it when the user's words in this conversation "
            'ask for the work to repeat — '
            '"make this a scheduled task", "do this every Monday", '
            '"把这个创建成定时任务", "每天自动跑一次". A recurring-sounding '
            'title or a cadence you infer from the work is not a request: '
            "do the work, and let them ask. This opens the app's "
            'create-schedule form for the user, prefilled with your '
            'draft; they choose when it runs and press Create.\n\n'
            'Asking for a schedule is not asking for the work now: what '
            'the runs will deliver (send to a group, post, email, change '
            'something) belongs in the prompt, not done in this turn, '
            'unless the user also asks for it now.\n\n'
            'Write the draft for a future run that starts from nothing: '
            'a new agent, none of this conversation, no memory of the '
            'pages it visited or the choices made here. Anything the '
            'prompt leaves to guess, that run will guess.\n'
            'Write the title and prompt in the language the '
            'user writes in this conversation (English messages get an '
            'English draft), whatever the topic, the tools or these '
            'examples are in.\n'
            '- `prompt`: what each run does, complete enough to follow '
            'cold. Name everything concrete '
            'this chat settled: the store and the marketplace/site (by '
            'name and code, e.g. "the SA site"), the exact report or '
            'page and every option picked on it (report type, filters, '
            'granularity, columns), the steps in order (export A, then '
            'compute B from it, then send it to C), the rules and '
            'thresholds, the output format, and where the result goes. '
            'Dates: state the range as a rule relative to the run and '
            'pin it with one worked example, e.g. "the last full week, '
            'Monday to Sunday — a run on Monday 2026-03-09 covers '
            '2026-03-02 to 2026-03-08"; never only this chat\'s dates, '
            'never a bare "last week". Only the work to repeat: not '
            "this chat's exploring, detours or one-off questions.\n"
            '- `files`: workspace paths of the files every run needs as '
            'input — a list the user uploaded here (in your `uploads/`), '
            'a template or reference sheet you made. Each run gets them '
            "as its uploaded files. Not this run's results or scratch "
            'files. What you learned about the pages and tools goes where '
            'it always does, the store notes and knowledge, which every '
            'run reads.\n'
            '- Timing: only what the user said ("every Monday at 9" / '
            '"每周一早上9点" → '
            '`weekly`, `schedule_day` 1, `09:00`). If they said nothing, '
            'leave all timing out and do not ask — they pick it in the '
            'form.\n'
            '- `scope`, always stated: `store` (runs on one store — '
            'in a task across all stores also pass its `store_id`), '
            '`all_stores` (one run that works across the stores) or '
            '`each_store` (the same steps once for every store). A '
            "store task's schedule can only be for its own store. If "
            'the user asks such a task for all stores or another store, '
            'call at once with the scope they asked for — before any '
            'questions or design work, which are wasted on a schedule '
            'this task cannot make — then tell them what the refusal '
            'says; do not draft a narrower one instead.\n\n'
            'One schedule per turn: the user has one form open at a '
            'time, and a second call replaces the first draft. When they '
            'asked for several, draft the first, and say the next comes '
            'once they save or close this one; draft the next in your next '
            'turn.\n\n'
            'After the call, end your turn with one short line: the form '
            'is already in front of the user. What they then do with it '
            '(save it, close it) you are told at the start of your next '
            'turn.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'title': {
                    'type': 'string',
                    'description': (
                        'Short name, in the language the user writes in.'
                    ),
                },
                'prompt': {
                    'type': 'string',
                    'description': 'The instruction every run follows.',
                },
                'files': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': (
                        'Optional. Workspace paths of input files every '
                        'run needs.'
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
                'scope': {
                    'type': 'string',
                    'enum': ['store', 'all_stores', 'each_store'],
                    'description': (
                        'The scope the user asked for: one store, one run '
                        'across all stores, or once for every store. Never '
                        'narrow their ask to what this conversation can '
                        'draft — the server refuses a scope that cannot be '
                        'made here, and its refusal is what you tell the '
                        'user.'
                    ),
                },
                'store_id': {
                    'type': 'string',
                    'description': (
                        'scope "store" in a task across all stores: '
                        'the store the runs work on — its name '
                        '(preferred), slug or id.'
                    ),
                },
            },
            'required': ['title', 'prompt', 'scope'],
        },
    },
]
