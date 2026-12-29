"""MCP tool schemas for the task's mailboxes.

Split out of ``app/mcp_tool_schemas.py`` to keep each module under the
repo's 800-line cap. ``TOOLS`` splices ``EMAIL_TOOLS`` in at the same
position, so the agent-facing tool list and its order are unchanged.
"""

EMAIL_TOOLS = [
    {
        'name': 'vibe_seller_email_info',
        'description': (
            'Look up the mailboxes this task may use, before reading or '
            "sending mail (a store task gets its store's only): what "
            'each can do — can_read / can_send, and when it cannot, why '
            'and what the user changes in Settings → Email — plus each '
            "one's SQLite DB path, attachments folder, schema and sample "
            'sqlite3 queries. Query that DB for questions about the '
            'mail it holds; mail syncs into it every 5 minutes. In a '
            'scheduled store task, a sweep of the mail new since the '
            'last run goes through vibe_seller_get_new_emails, which '
            'applies the cursor. With no '
            'mailbox it says so: then this task cannot read or send mail.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'store_id': {
                    'type': 'string',
                    'description': (
                        'Optional. A task with no store may name one '
                        '(its name, preferred; slug or id also '
                        'accepted) to see only its mailboxes; a store '
                        'task always gets its own.'
                    ),
                },
            },
            'required': [],
        },
    },
    {
        'name': 'vibe_seller_get_new_emails',
        'description': (
            'For a scheduled store task: fetch the emails that arrived since '
            "this schedule's last run, in one call. The server applies "
            "the schedule's `email_watermark` cursor to this task's "
            'mailboxes and returns {count, first_run, watermark_used, '
            'next_watermark, accounts:[{email, new_emails:[{message_id, '
            'subject, sender, date, epoch, body_text}]}]}. Use it for '
            'every "new since last run" sweep: the cursor keeps mail an '
            'earlier run already handled out of this one, which a '
            'hand-written sqlite3 query over the mailbox DB does not. '
            'After reporting the returned mail, save the cursor '
            'verbatim with vibe_seller_set_schedule_state('
            "'email_watermark', next_watermark). The first run (no "
            'cursor yet) returns the last 24 hours. For questions about '
            'older mail, query the DB that vibe_seller_email_info '
            'describes.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'lookback_hours': {
                    'type': 'integer',
                    'description': (
                        'First-run window when no cursor exists yet '
                        '(default 24). Ignored once a cursor is set.'
                    ),
                },
            },
            'required': [],
        },
    },
    {
        'name': 'vibe_seller_send_email',
        'description': (
            "Send email from one of this task's mailboxes (by address; "
            "a store task: its store's only). A mailbox that cannot send "
            '(sending turned off, no outgoing server) is refused with why '
            '— nothing sent; draft it for the user. Returns {ok: true, '
            'message_id: ...} on success.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'account_email': {
                    'type': 'string',
                    'description': (
                        'The sending mailbox, by address (from '
                        'vibe_seller_email_info)'
                    ),
                },
                'to': {
                    'type': 'string',
                    'description': 'One recipient email address',
                },
                'subject': {
                    'type': 'string',
                    'description': 'Email subject',
                },
                'body': {
                    'type': 'string',
                    'description': 'Email body (plain text)',
                },
                'body_html': {
                    'type': 'string',
                    'description': 'Email body (HTML, optional)',
                },
            },
            'required': ['account_email', 'to', 'subject', 'body'],
        },
    },
    {
        'name': 'vibe_seller_sync_email_now',
        'description': (
            "Pull one of this task's mailboxes' new mail now instead of "
            'waiting for the 5-minute sync — use it when you expect a '
            'message that has just arrived (a verification code, a '
            'reply). Waits until the sync is done and returns {ok, '
            'account_email, new_emails, last_polled_at}; one sync per '
            'mailbox per 30 seconds. The new mail is then in the '
            'mailbox DB that vibe_seller_email_info describes.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'account_email': {
                    'type': 'string',
                    'description': (
                        'The mailbox to sync, by address (from '
                        'vibe_seller_email_info)'
                    ),
                },
            },
            'required': ['account_email'],
        },
    },
]
