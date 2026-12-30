"""MCP tool schemas for advertising work.

Split out of ``app/mcp_tool_schemas.py`` to keep that module under
the repo's 800-line cap. ``TOOLS`` splices ``AD_TOOLS`` in, so the
agent-facing tool list is unchanged.

**Why the audit/investigate discriminator is written out here.** It used
to live only in the ad skills' kind table. But a skill loads
conditionally — a store that isn't Amazon or noon, a console on some
other host, a task that never trips the skill's triggers — while THIS
description is in context every time the tool is, which is every time
the decision is made. A contract stated only where the agent might not
be reading it is a contract that gets guessed at: observed in CI, "review
the keyword bids on <campaign>" was declared ``investigate`` twice in one
run, which is the kind that owes no coverage — so its bid
recommendations faced no audit obligation at all. The
skills still carry the longer version with worked examples; the line
itself belongs at the call site.

**Why the ``change``/``audit`` line is written out here for the same
reason.** A change the user named themselves used to be declared
``audit``, the kind that owes a marketplace enumerated and drilled. On
CI (PR #232) that one-row instruction burned 108k output tokens against
the 27k the same task used when it finished, and then hit the 1200 s
turn limit: the agent was computing an audit, and arguing with itself
over whether ``acos_no_lower`` would refuse the number the user had
written. Who decided the value is exactly the fact only the agent can
state and exactly the fact that changes what the phase owes, so the
declaration says it and the description has to teach it.
"""

# Per-tool ``_meta`` key read by the CLI: the tool's schema stays in
# the prompt, never deferred behind tool search. The tools that must
# be reached at a FIXED point of every task carry it — the ending
# tools (mcp_tool_schemas) and, here, the ad flow's required-first
# declaration and its sanctioned data tool. Observed in CI: a model
# ToolSearch-loaded ``vibe_seller_declare_ad_task`` five times and
# still never called it — the deferred dance broke the declaration
# flow for the e2e profile's model.
_ALWAYS_LOADED = {'_meta': {'anthropic/alwaysLoad': True}}

AD_TOOLS = [
    {
        'name': 'vibe_seller_declare_ad_task',
        **_ALWAYS_LOADED,
        'description': (
            'Record what this phase of advertising work is for — its '
            '`kind` and `scope` — before you open a browser or read ad '
            'data. The result check holds the phase to this '
            'declaration, so it decides what the result owes: an audit '
            'owes coverage of its marketplaces, while a narrow request '
            'stays narrow and a change the user named stays one row. Ad '
            'data with no declaration is refused at submit.\n\n'
            'Declare once per user turn, before browsing. Within that '
            'turn a second call is for three things: to narrow (same '
            'kind, same combos, plus a `campaigns` list you '
            'could only learn by enumerating the account); to correct '
            'kind="investigate" to kind="audit" when the work turned out '
            'to produce decisions (same combos or fewer, same campaigns '
            'or fewer); or to declare kind="execute" again (same scope or '
            'narrower) to re-freeze the approval from CHANGES.tsv, which '
            'works only until the first change is logged. A later call '
            'keeps the declared marketplaces and campaign list or a '
            'subset of them, and a kind that owes at least as much as '
            'the one declared. '
            'If the user later sends another message that changes what '
            'you are doing (e.g. "now audit the ads for the listing you '
            'just created"), declare again for that new phase — the '
            'scope may name campaigns you created earlier.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'kind': {
                    'type': 'string',
                    'enum': [
                        'audit',
                        'change',
                        'create',
                        'execute',
                        'investigate',
                    ],
                    'description': (
                        'audit = judge existing ads and recommend changes '
                        '(the only kind that owes marketplace '
                        'coverage). '
                        'change = the user named the change — the row '
                        'and the value, in their message ("lower '
                        'widget-006 to 1.00"). Write those rows in '
                        'CHANGES.tsv and end your turn showing them. You '
                        'owe nothing else for it: no CAMPAIGNS.tsv, no '
                        'per-campaign drill, no search-term '
                        'reconciliation, and no store-rule argument with '
                        'their number — their instruction beats a '
                        'default. It is still confirmed: their reply is '
                        'what opens `execute`. '
                        'create = build new campaigns. execute '
                        '= apply changes the user already approved — '
                        'accepted only after an audit or change phase '
                        'whose list the user has answered. '
                        'investigate = answer a question, change nothing. '
                        '\n\nNumbers or changes is the line between '
                        'investigate and audit, and it decides more than '
                        'any other field here. If what they want back is '
                        'a figure — what did we spend, what is our ROAS, '
                        'how did last month go — that is `investigate`, '
                        'however many marketplaces it spans: you are '
                        'reading, not proposing. If they want to know '
                        'what to change, asked you to review/check '
                        'something, or asked "is this right?", that is '
                        '`audit`, and it is the kind whose data the '
                        'result check holds to its declared '
                        'marketplaces. '
                        '"Review the bids on <campaign>" is an audit. '
                        'When you cannot tell, ask yourself whether your '
                        'answer will contain a recommendation; if it '
                        'will, declare `audit`. '
                        '\n\nWhose judgement is the line between change '
                        'and audit. They said the row and the number → '
                        '`change`. They said which rows to look at and '
                        'left the value to you ("lower the bids that '
                        'waste money", "is 1.20 the right bid?") → '
                        '`audit` scoped to those campaigns, because '
                        'judging needs the data. "I know it converts '
                        'well, do it anyway" is still `change` — the '
                        'insistence is the user deciding, not you. There '
                        'is no "edit" kind.'
                    ),
                },
                'scope': {
                    'type': 'object',
                    'description': (
                        'What the user actually asked about. Omit '
                        '`combos` only when they asked about the whole '
                        'store — an absent combo list means every '
                        'marketplace, and you will be held to all of '
                        'them.'
                    ),
                    'properties': {
                        'combos': {
                            'type': 'array',
                            'description': (
                                'Marketplaces in scope, e.g. '
                                '[{"platform":"amazon","country":"AE"}].'
                            ),
                            'items': {
                                'type': 'object',
                                'properties': {
                                    'platform': {
                                        'type': 'string',
                                        'description': (
                                            'The marketplace platform, '
                                            'e.g. amazon or noon.'
                                        ),
                                    },
                                    'country': {
                                        'type': 'string',
                                        'description': (
                                            'Two-letter marketplace '
                                            'code, e.g. SA, AE, US.'
                                        ),
                                    },
                                },
                                'required': ['platform', 'country'],
                            },
                        },
                        'campaigns': {
                            'type': 'array',
                            'items': {'type': 'string'},
                            'description': (
                                'Campaign ids in scope. Omit to mean '
                                'every campaign in the combos above. '
                                'If the user named a product rather '
                                'than a campaign, resolve it to ids '
                                'first and list them here. Ids only — '
                                'never exclusion text ("not X" is '
                                'refused); what is out of scope is '
                                'implied by omission.'
                            ),
                        },
                        'products': {
                            'type': 'array',
                            'items': {'type': 'string'},
                            'description': (
                                'The SKUs/products the user named, for '
                                'the human reading the report. Each '
                                'entry names one thing in scope — '
                                'exclusions are implied by omission, '
                                'never written ("not X", "except X", '
                                '"X out of scope" is refused). Does '
                                'not narrow anything by itself.'
                            ),
                        },
                    },
                },
            },
            'required': ['kind'],
        },
    },
    {
        'name': 'vibe_seller_sync_ad_tables',
        **_ALWAYS_LOADED,
        'description': (
            "For advertising work: push this run's ad tables into the "
            "store's tables: the task-dir TARGETS.tsv / SEARCH_TERMS.tsv "
            'replace the rows of the campaigns they cover, and '
            'EXECUTION_LOG.tsv rows are appended to the store CHANGE_LOG '
            '(with the bid/state they set applied to the store '
            'TARGETS.tsv). Takes no arguments. Call it after you have '
            "written this run's TARGETS.tsv / SEARCH_TERMS.tsv (after "
            'each campaign is fine, so progress survives compaction), and '
            'again after each change you record in EXECUTION_LOG.tsv — '
            'the cooldown check reads the change from the store tables, '
            'so it must see the change at once. If a file you wrote '
            'cannot be used, the result says why; fix it in the task '
            'dir and call this again. The store tables under '
            'store-data/<slug>/ads/ are written only through this tool.'
        ),
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]

#: The ads service's own tools: the pass-through every call takes, and
#: the upload of a store's exported reports. Each is one sentence here;
#: how and when to use them is the service's skill (``amazon-ads-api``),
#: and the service explains every refusal.
ADS_SERVICE_TOOLS = [
    {
        'name': 'vibe_seller_ads_call',
        **_ALWAYS_LOADED,
        'description': (
            'Call the ads service for a store authorized with the Amazon '
            'Ads API: read its synced figures and change its ads. The '
            'served ads skill documents its paths.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {'type': 'string'},
                'method': {'type': 'string'},
                'params': {'type': 'object'},
                'body': {'type': 'object'},
                'store': {'type': 'string'},
                'marketplace': {'type': 'string'},
                'platform': {'type': 'string'},
            },
            'required': ['path'],
        },
    },
    {
        'name': 'vibe_seller_ads_workspace_call',
        **_ALWAYS_LOADED,
        'description': (
            "Call the ads workspace for this store's advertising: review "
            'proposals, approved plans, the store rules and uploaded '
            'reports. The served ads skill documents its paths.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {'type': 'string'},
                'method': {'type': 'string'},
                'params': {'type': 'object'},
                'body': {'type': 'object'},
                'store': {'type': 'string'},
                'marketplace': {'type': 'string'},
                'platform': {'type': 'string'},
            },
            'required': ['path'],
        },
    },
    {
        'name': 'vibe_seller_ads_upload',
        'description': (
            "Upload this store's ad report files (exported or built from a connected tool) to the ads service, for a store whose figures the service does not sync itself. The served ads skill says which files."
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'files': {'type': 'array', 'items': {'type': 'string'}},
                'fields': {'type': 'object'},
            },
            'required': ['files'],
        },
    },
]
