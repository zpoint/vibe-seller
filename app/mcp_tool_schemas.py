"""MCP tool JSON-Schema definitions for the vibe_seller MCP server.

Split out of ``app/mcp_server.py`` to keep each module under the
800-line limit. The server imports ``TOOLS`` from here and adds
the matching dispatch branches in ``handle_tool_call``.
"""

from app import vision
from app.mcp_ad_tool_schemas import _ALWAYS_LOADED, AD_TOOLS
from app.mcp_email_tool_schemas import EMAIL_TOOLS
from app.mcp_report_tool_schemas import REPORT_TOOLS
from app.mcp_schedule_tool_schemas import SCHEDULE_DRAFT_TOOLS
from app.mcp_tool_contract import close_schemas
from app.mcp_workspace_tool_schemas import WORKSPACE_EDIT_TOOLS
from app.turn_files import FILES_ARG_SCHEMA, FILES_TOOL_NOTE

# Agent-facing image-model enum + a CONCISE guidance line, both derived
# from the single source of truth in ``app/vision.py`` so the tool schema
# never drifts from the catalog the confirm card offers. The enum lists
# every model+tier variant (the user picks the exact one on the confirm
# card); the guidance only names the providers + the default so it costs
# few tokens per task rather than one line per ~20 variants. Read at
# import: the in-task MCP server is a fresh process per task, so each
# task sees the catalog as the vision_catalog sync last left it.
_IMAGE_MODEL_IDS = vision.model_ids()
_IMAGE_MODEL_DEFAULT = vision.default_model()
_IMAGE_MODEL_PROVIDERS = ', '.join(
    dict.fromkeys(m['provider'] for m in vision.catalog_public())
)
_IMAGE_MODEL_GUIDE = (
    f'Providers: {_IMAGE_MODEL_PROVIDERS}. Each model offers resolution/'
    f'quality tiers (1K/2K/4K etc.) as separate ids with their own price. '
    f'Default {_IMAGE_MODEL_DEFAULT}'
)

# The tools that END a task stay in the prompt (``_ALWAYS_LOADED``,
# defined beside the ad tools that must be LOADED at its start), never
# deferred behind Claude Code's tool search. Observed in CI, twice: a
# model that had loaded only ``vibe_seller_write_workspace_file`` said
# "now record the result" and called THAT, again and again (empty,
# then identical rewrites), until the loop breaker stopped a session
# whose work was done. A tool the model must reach at a fixed point of
# every task cannot be one it has to remember to search for first.

TOOLS = close_schemas([
    *AD_TOOLS,
    *REPORT_TOOLS,
    *WORKSPACE_EDIT_TOOLS,
    {
        'name': 'vibe_seller_ads_call',
        **_ALWAYS_LOADED,
        'description': (
            'Call the bound Amazon Ads service. Use this for every '
            'advertising read or write on an API-authorized store: '
            'performance roll-ups, drill-downs, historical bids and '
            'states, negatives, suggestions, the category pool, and '
            'applying approved changes. The amazon-ads-api skill '
            'documents the paths and parameters; a task with no store '
            'may read that skill to plan, but the calls belong to each '
            "store's own task — this tool refuses them there. Name the "
            'store the way a person would; never pass an API key or a '
            'store_key — both are supplied server-side.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': (
                        'Service path, e.g. /facts/rollup or /suggestions'
                    ),
                },
                'method': {
                    'type': 'string',
                    'description': 'GET (default) or POST',
                },
                'params': {
                    'type': 'object',
                    'description': (
                        'Query parameters for the service path; the '
                        'store and marketplace are chosen by this '
                        "tool's own fields of that name, so params "
                        'carries only what the path itself takes.'
                    ),
                },
                'body': {
                    'type': 'object',
                    'description': 'JSON body, for POST',
                },
                'store': {
                    'type': 'string',
                    'description': (
                        'Store name or id. Resolved to the service key '
                        'server-side.'
                    ),
                },
                'marketplace': {
                    'type': 'string',
                    'description': (
                        'Marketplace code (SA, AE, US…). Required when '
                        'the store is authorized on more than one — '
                        'guessing is how one market is reported as '
                        'another.'
                    ),
                },
            },
            'required': ['path'],
        },
    },
    {
        'name': 'vibe_seller_list_stores',
        'description': 'List all stores in Vibe Seller',
        'inputSchema': {'type': 'object', 'properties': {}, 'required': []},
    },
    {
        'name': 'vibe_seller_list_tasks',
        'description': (
            'List tasks, optionally filtered by store_id or parent_task_id'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'store_id': {
                    'type': 'string',
                    'description': 'Store ID to filter by (optional)',
                },
                'parent_task_id': {
                    'type': 'string',
                    'description': (
                        'Parent task ID — returns only sub-tasks '
                        'of this parent (optional)'
                    ),
                },
            },
            'required': [],
        },
    },
    {
        'name': 'vibe_seller_create_task',
        'description': 'Create a new task in Vibe Seller',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'title': {'type': 'string', 'description': 'Task title'},
                'store_id': {
                    'type': 'string',
                    'description': 'Store ID (optional)',
                },
                'parent_task_id': {
                    'type': 'string',
                    'description': (
                        'Parent task ID — set this when creating '
                        'sub-tasks from an orchestrator task'
                    ),
                },
                'description': {
                    'type': 'string',
                    'description': 'Task description (optional)',
                },
            },
            'required': ['title'],
        },
    },
    *SCHEDULE_DRAFT_TOOLS,
    *EMAIL_TOOLS,
    {
        'name': 'vibe_seller_set_task_error',
        **_ALWAYS_LOADED,
        'description': (
            'Record an unrecoverable error for the current task '
            '(e.g. browser cannot start, required service down). '
            'The error message is shown to the user in a red '
            'banner. Does NOT transition task status — after you '
            'call this, end your session; the infrastructure '
            'detects the error on cleanup and transitions the '
            'task to FAILED. This preserves post-task knowledge '
            'commit and metadata sync even on failure.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'error': {
                    'type': 'string',
                    'description': ('Error message explaining the failure'),
                },
            },
            'required': ['error'],
        },
    },
    {
        'name': 'vibe_seller_get_schedule_state',
        'description': (
            'Scheduled tasks only. Read a value that a previous run '
            'of the same schedule persisted under `key` — use it to '
            'resume from where the last run left off (e.g. last '
            'processed email timestamp). Returns an object with '
            '`value` (string or null) plus metadata (`key`, '
            '`updated_at`, `updated_by_task_id`). On null, the '
            'response ALSO includes `other_known_keys` — a list of '
            'keys that ARE populated on this schedule. **If your '
            'target cursor appears in `other_known_keys` under a '
            'different name, you hallucinated the key — retry GET '
            'with the listed name instead of treating this as a '
            'first-run.** An empty `other_known_keys` list means no '
            'prior run has written any cursor yet (truly first run). '
            'Scope is resolved server-side from the current task — '
            'you never pass a schedule_id, and for fanout schedules '
            'the cursor is automatically scoped to YOUR store, so '
            'sibling tasks for other stores have their own cursors '
            "and won't clobber yours."
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'key': {
                    'type': 'string',
                    'description': (
                        'Namespaced key, e.g. "email_watermark" or '
                        '"last_order_id". Stable across runs.'
                    ),
                },
            },
            'required': ['key'],
        },
    },
    {
        'name': 'vibe_seller_set_schedule_state',
        'description': (
            'Scheduled tasks only. Persist a value under `key` for '
            'the next run of the same schedule to read. Upsert — '
            'overwrites any previous value. Use when you consumed a '
            'cursor-like resource (emails, orders, messages) and '
            'want the next run to resume cleanly.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'key': {
                    'type': 'string',
                    'description': (
                        'Same key you read with get_schedule_state.'
                    ),
                },
                'value': {
                    'type': 'string',
                    'description': (
                        'Required non-empty string — the cursor to '
                        'persist for the next run. Format depends on '
                        'the key; see the canonical-keys table in the '
                        'task system prompt (Scheduled task — cross-run '
                        'state). For example, `email_watermark` must be '
                        'a unix epoch seconds integer string (not ISO), '
                        'and for a store with linked email accounts it '
                        'must be the `next_watermark` from '
                        'vibe_seller_get_new_emails, written verbatim — '
                        'the server rejects a hand-derived value or one '
                        'below the floor that tool established. Null '
                        'and empty are rejected the same way — if you '
                        'have nothing to persist, do not call this tool.'
                    ),
                    'minLength': 1,
                },
            },
            'required': ['key', 'value'],
        },
    },
    {
        'name': 'vibe_seller_register_finalize',
        'description': (
            'PLAN PHASE, all-stores fanout schedules only. Register a '
            'parent FINALIZE step. A fanout schedule runs this plan '
            'once per store in parallel; normally each store finishes '
            'on its own and nothing happens after. Call this tool if — '
            'and only if — the task needs a SINGLE cross-store step '
            'AFTER every store finishes: e.g. combine all stores into '
            'ONE pull request / report / notification, or retry the '
            'stores that failed. Pass a natural-language `description` '
            'of what that final step should do; at run time ONE extra '
            'task runs it, handed a batch_results.json listing every '
            "store's status + result + output location. If the task is "
            'fully independent per store (no combine, no cross-store '
            'summary), do NOT call this. You never pass a schedule_id — '
            'it is resolved from the current planning task.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'description': {
                    'type': 'string',
                    'description': (
                        'Natural-language instruction for the finalize '
                        'step, e.g. "After all stores finish, bundle '
                        'every store and open ONE PR + send ONE WeCom — '
                        'never one per store." Required, non-empty.'
                    ),
                    'minLength': 1,
                },
            },
            'required': ['description'],
        },
    },
    {
        'name': 'vibe_seller_list_chat_bots',
        'description': (
            'List configured chat bots (group robots). Supported '
            'platforms: WeCom / WeChat Work (企业微信), DingTalk '
            '(钉钉), Feishu / Lark (飞书) and Slack. Returns an array '
            'of {id, name, platform, can_send_file, max_message} — '
            'use the id with vibe_seller_send_chat_message. Webhook '
            'URLs and signing secrets are never returned (they embed '
            'secrets). Formerly vibe_seller_list_wecom_bots.'
        ),
        'inputSchema': {'type': 'object', 'properties': {}, 'required': []},
    },
    {
        'name': 'vibe_seller_send_chat_message',
        'description': (
            'Post a message to a group via its configured chat bot '
            'webhook. Use msgtype="markdown" for reports with '
            'headings/lists. The markdown dialect differs per '
            'platform:\n'
            '- WeCom (企业微信): a reduced subset — headings, '
            '**bold**, lists, links, inline code, blockquotes; no '
            'tables or images. Limit 2048 bytes for text, '
            '4096 for markdown.\n'
            '- DingTalk (钉钉): headings, **bold**, lists, links, '
            'quotes. A title is derived from the first line. Limit '
            '20000 bytes per message.\n'
            '- Feishu / Lark (飞书): standard markdown (headings, '
            '**bold**, lists, links, code). Limit 20000 bytes per '
            'message.\n'
            '- Slack: standard markdown. Limit 12000 characters for '
            'markdown, 40000 for plain text.\n'
            'Split longer content across multiple calls. Formerly '
            'vibe_seller_send_wecom_message.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'bot_id': {
                    'type': 'string',
                    'description': ('Bot ID from vibe_seller_list_chat_bots.'),
                },
                'content': {
                    'type': 'string',
                    'description': 'Message body (non-empty).',
                    'minLength': 1,
                },
                'msgtype': {
                    'type': 'string',
                    'enum': ['text', 'markdown'],
                    'description': "'text' (default) or 'markdown'.",
                },
            },
            'required': ['bot_id', 'content'],
        },
    },
    {
        'name': 'vibe_seller_send_chat_file',
        'description': (
            'Send a local file (PDF, image, xlsx, …) to a group via '
            'its configured bot — e.g. a payment receipt '
            '(comprovante) or a report. Only WeCom (企业微信) group '
            'bots support files; the other platforms have no file '
            'endpoint. Pass the bot_id and an absolute path on this '
            'host (task captures under /tmp, browser downloads under '
            '$VIBE_STORE_DOWNLOADS). Limit: 20 MB. The webhook '
            'secret stays on the server. Formerly '
            'vibe_seller_send_wecom_file.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'bot_id': {
                    'type': 'string',
                    'description': ('Bot ID from vibe_seller_list_chat_bots.'),
                },
                'path': {
                    'type': 'string',
                    'description': ('Absolute path to the file on this host.'),
                    'minLength': 1,
                },
            },
            'required': ['bot_id', 'path'],
        },
    },
    {
        'name': 'vibe_seller_set_task_result',
        **_ALWAYS_LOADED,
        'description': (
            'Record the **final task result** shown to the user '
            'in the GUI. The result field renders as markdown.\n'
            '\n'
            'Record it as soon as the evidence answers '
            "the user's question — the answer, what it rests on, "
            'how confident you are, and the one check that would '
            'settle anything still open (and who can do it). A wider '
            'scope than the question asked for (other SKUs, '
            'marketplaces, windows or history) is a new question: '
            'record the answer first; if a wider check is obviously '
            'worth it, add one plain line at the end of the result '
            'offering it for the user to take up in a follow-up — '
            'finish the task without starting it. If you check further '
            'and something changes the answer, call this again with '
            'the updated result: the user reads the latest one, and '
            'further checks are refinements rather than blockers. '
            'When the user asks how to fix something, the answer is '
            'the fix path (where to go and what to change): record '
            'it; opening the form to check it belongs to making the '
            'change, a separate request.\n'
            '\n'
            'Pass exactly ONE of `result` / `result_file`:\n'
            '\n'
            '1. **Direct content** — `result` is the text itself. '
            'Use when the deliverable is short (roughly < 10 KB): '
            'a one-line confirmation, a short summary, a JSON '
            'payload, a metric row. `result` is ALWAYS read as '
            'text — a short answer like `report.md` or `/2025-Q3` '
            'is a valid result, not a path.\n'
            '\n'
            '2. **Declared file** — `result_file` is a path to a '
            'file you already wrote in your task workspace (e.g. '
            '`"./NOON_AE_ADS_AUDIT_2026-04-30.md"`). The backend '
            'reads that file and uses its contents as the '
            'GUI-visible result. **Use this for long-form '
            'deliverables (full reports, audits, plans).** Compose '
            'those with the built-in `Write` tool first — `Write` '
            'streams content as you compose it, which is much '
            'faster than packing a 25KB payload into one MCP tool '
            'call (some providers stall on large monolithic tool '
            'inputs). A `result_file` that names no file in your '
            'workspace is an error; writing the report is the '
            'step you skipped.\n'
            '\n'
            '(Passing a real workspace path as `result` still '
            'works, for calls written before `result_file` '
            'existed — declare `result_file` instead.)\n'
            '\n'
            'Does NOT mark the task completed — completion is '
            'automatic when your agent session ends and the '
            'post-task cleanup runs. If you never call this, '
            'your last assistant message is saved as the '
            'result.\n'
            '\n'
            'Declares you have a deliverable. If it is PARTIAL, '
            'still call this — pass the partial output and list '
            'what is missing in `incomplete`. That is the right '
            'way to end an unfinished-but-useful run.\n'
            '\n' + FILES_TOOL_NOTE + '\n\n'
            'Reserve `vibe_seller_set_task_error` for having '
            '**no usable deliverable at all** (browser never '
            'started, site unreachable). It means unrecoverable '
            'failure — do not use it to explain caveats about '
            'work you did produce.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'result': {
                    'type': 'string',
                    'description': (
                        'The result TEXT to record. Alternative to '
                        '`result_file` — send one of the two. Always '
                        'treated as text, never as a path.'
                    ),
                },
                'result_file': {
                    'type': 'string',
                    'description': (
                        'Path to a file INSIDE the task workspace '
                        'holding the deliverable (e.g. '
                        '"./AD_AUDIT_2026-06-10.md"). The backend '
                        'reads it and records its contents as the '
                        'result. Alternative to `result` — send one '
                        'of the two.'
                    ),
                },
                'incomplete': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': (
                        'Optional. One short line per thing you could '
                        'NOT finish. Use this — not '
                        'vibe_seller_set_task_error — when you have a '
                        'usable deliverable but it is partial. The '
                        'items are shown to the user as caveats on the '
                        'result. This does NOT skip any review: your '
                        'result is checked exactly as it would be '
                        'otherwise.'
                    ),
                },
                'files': FILES_ARG_SCHEMA,
            },
            # Exactly one of the two deliverable fields is enforced by the
            # handler (app/routers/task_submission.py), not here: the API
            # rejects a top-level anyOf and the tool silently disappears.
        },
    },
    {
        'name': 'vibe_seller_list_skills',
        'description': (
            'List the skills available in this workspace so you can '
            'decide whether to EXTEND an existing one or CREATE a new '
            'one. Call this FIRST when the user asks to "save this '
            'workflow as a skill" / "保存为技能". Returns an array of '
            '{slug, name, description, source, updatable}. `source` is '
            "'builtin' (maintainer-shipped, READ-ONLY — never edit; "
            "reference it instead), 'imported' (installed from a URL), "
            "or 'custom' (user-authored here). `updatable` is true only "
            'for skills you may overwrite with vibe_seller_save_skill '
            '(custom + imported; a skill a connected service delivers '
            'also lists as built-in and is never updatable). Match on '
            'the `description` — that is '
            'the skill selection signal — not just the slug.'
        ),
        'inputSchema': {'type': 'object', 'properties': {}, 'required': []},
    },
    {
        'name': 'vibe_seller_save_skill',
        'description': (
            'Create or extend a USER-space skill in the shared '
            'workspace so it persists after this task and auto-loads '
            'for future tasks. Writing via the built-in Write tool does '
            "NOT persist — the task's .claude/ copy is discarded — so "
            'this MCP tool is the ONLY way to save a skill.\n'
            '\n'
            'Pass `slug` (lowercase letters/digits/hyphens), the full '
            '`skill_md` (SKILL.md content: YAML frontmatter with `name` '
            'and a trigger-packed third-person `description`, then a '
            'concise heuristic body), and optional `files` (a map of '
            'relative-path → content for bundled references/scripts). '
            'This tool authors TEXT — to install an EXISTING skill '
            'directory (a local path or a URL, with binary files and '
            'executable bits intact) use `vibe_seller_import_skill`; '
            'never retype its files here. '
            'If `slug` already names a custom/imported skill this '
            'OVERWRITES it (extend by passing the merged full content — '
            'read the current SKILL.md first). '
            'HARD RULE: managed (read-only) slugs — maintainer-shipped '
            'built-ins, and skills a connected service delivers — are '
            'rejected. If the closest match is one of '
            'them, choose a NEW slug and create a user-space skill that '
            'may reference it.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'slug': {
                    'type': 'string',
                    'description': (
                        'Skill directory slug — lowercase letters, '
                        'digits, hyphens (e.g. "revenue-report").'
                    ),
                },
                'skill_md': {
                    'type': 'string',
                    'description': (
                        'Full SKILL.md content (frontmatter + body).'
                    ),
                    'minLength': 1,
                },
                'files': {
                    'type': 'object',
                    'description': (
                        'Optional bundled files: {relative_path: '
                        'content}. Paths are relative to the skill '
                        'directory; no absolute paths or "..".'
                    ),
                    'additionalProperties': {'type': 'string'},
                },
            },
            'required': ['slug', 'skill_md'],
        },
    },
    {
        'name': 'vibe_seller_import_skill',
        'description': (
            'Install an EXISTING skill — a whole directory or a URL — '
            'into the shared workspace as a user-space skill, so later '
            'tasks auto-load it. Use this whenever the user points at '
            'a skill they already have: "把我电脑上 <path> 这个 skill 装到 '
            'Vibe Seller", "install the skill at ~/.codex/skills/foo", '
            '"从这个链接安装这个技能 <url>". NEVER retype skill files '
            'with save_skill or Write for this — this tool copies the '
            'tree BYTE-FOR-BYTE (binary files, scripts, executable '
            'bits included) and the bytes never pass through you.\n'
            '\n'
            'Pass exactly one source: `path` — a skill directory on '
            'this machine (it must contain SKILL.md at its root); or '
            '`url` — a GitHub tree/blob URL of a skill folder or a '
            'direct archive URL (.tar.gz / .zip / .skill), which the '
            'SERVER fetches. Pass the url EXACTLY as given (scheme, '
            'host, port, path verbatim — never rewrite it into a raw '
            'or API URL; the server resolves all supported forms). '
            'Optional `slug` overrides the slug '
            "derived from SKILL.md's frontmatter name. `origin_url` "
            '(path imports: defaults to the path; URL imports: '
            'defaults to the URL) records provenance so the skill '
            'lists as imported. A directory inside your own task '
            'workspace is a skill written in this task: it installs '
            "as the user's own (custom) skill, with no origin.\n"
            '\n'
            "Guards are the server's: managed (read-only) slugs — "
            'built-ins, and skills a connected service delivers — are '
            'refused; an EXISTING user skill is refused '
            'unless overwrite=true — ASK THE USER FIRST, it deletes '
            'their current copy, then re-call with overwrite=true; '
            'symlinks out of the directory, non-file entries, oversize '
            'trees and too many files are refused naming what was '
            'found; URL fetches go to public http(s) addresses only.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': (
                        'Skill DIRECTORY on this machine — absolute '
                        '(~/x works) or relative to the task '
                        'workspace. Must hold SKILL.md at its root. '
                        'Mutually exclusive with url.'
                    ),
                },
                'url': {
                    'type': 'string',
                    'description': (
                        'Skill URL: GitHub tree/blob of the skill '
                        'folder (recommended) or a direct archive '
                        'URL (.tar.gz/.zip/.skill). Pass EXACTLY the '
                        'URL the user gave — scheme, host, port and '
                        'path verbatim; do NOT rewrite it into a raw '
                        'or API URL (the server resolves all '
                        'supported forms itself, a rewritten '
                        'origin fails). The server fetches it — '
                        'public http(s) only. Mutually exclusive '
                        'with path.'
                    ),
                },
                'slug': {
                    'type': 'string',
                    'description': (
                        'Optional: install under this slug instead '
                        'of the one derived from SKILL.md frontmatter '
                        'name. Lowercase letters, digits, hyphens.'
                    ),
                },
                'overwrite': {
                    'type': 'boolean',
                    'description': (
                        'Replace an existing USER skill at this slug. '
                        'Refused without it — confirm with your user '
                        'FIRST (it deletes their current copy), then '
                        're-call with overwrite=true.'
                    ),
                },
                'origin_url': {
                    'type': 'string',
                    'description': (
                        'Provenance recorded in the skills lockfile '
                        '(defaults: the path, or the url). Ignored for '
                        'a directory inside your task workspace.'
                    ),
                },
            },
            'required': [],
        },
    },
    {
        'name': 'vibe_seller_generate_image',
        'description': (
            'Generate an image from a text prompt plus optional '
            'reference images, using the configured vision model. '
            'General-purpose: product photos, marketplace listing '
            'images, infographics, banners, illustrations, or an image '
            'the user just wants for fun — any platform, any purpose. '
            'For platform-specific image work (e.g. Amazon listing '
            'images), load the matching skill first if one exists; it '
            "carries that platform's requirements and workflows. "
            "Contract: (1) Write the `prompt` in the USER's language. "
            '(2) When the image must depict a REAL product or person, '
            'pass photos of it as `reference_images` and instruct the '
            'model to replicate them faithfully — never describe its '
            'appearance (material/texture/shape) in words, and state '
            "each reference image's role by position in the prompt "
            '("image 1 is the style reference; images 2-3 are the '
            'product"). (3) This call PAUSES for the user to review and '
            'edit the prompt/model before anything is generated — that '
            'is expected; wait for the result. The model on the card is '
            "the USER's choice — if a call fails, RETRY THE SAME MODEL. A "
            '504 "still running" means the job is alive on the provider '
            'and a retry with that same model resumes it at no extra '
            'cost; switching models abandons a paid image, produces a '
            'different one, and overrides what the user picked. (4) It '
            'fails immediately '
            'if no vision key is configured — tell the user to set it '
            'in Settings → AI → Vision. On success it returns the saved '
            'workspace `path`; view the file to self-audit against the '
            'references and the requested text, and regenerate with a '
            'corrected prompt if anything differs. If you CANNOT actually '
            'see the image (the Read comes back as something you cannot '
            'look at), say so and let the USER judge — it is displayed '
            'inline in the task. Never substitute a pixel-measurement '
            'script for looking, and never act on what such a script '
            'measured. (5) Every image THIS tool is asked to produce is '
            'produced by the MODEL through this tool, and '
            "`generated_images/` is this tool's directory: each file's "
            "recorded prompt+model is what the user's inline card "
            'claims, so nothing local may write into it or overwrite a '
            'file there (a PreToolUse guard blocks it). A change to a '
            'GENERATED image — "just remove the background", "only crop '
            'it", "make it pure white" — is fixed the way (6) describes, '
            'not by post-processing it. Local image processing is '
            "otherwise ordinary work: resize a user's photo to a "
            "platform's minimum, webp→jpg, crop a screenshot, edit a "
            'copy of a generated file you wrote OUT to work on — just '
            'deliver those as your own files, never under '
            '`generated_images/`. (6) REVISING an image you '
            'already generated — for ANY change, whether the USER asked '
            'for it (lighter/darker, bigger/smaller, recolour, remove or '
            'add an element, change composition) or YOUR OWN audit found '
            'it (background not pure white, product touching the edges or '
            'filling too much of the frame, misspelt on-image text): call this tool again and '
            'ALWAYS include the PREVIOUS generated image (its workspace '
            '`path`, e.g. generated_images/…) as a reference_image, with a '
            'prompt describing ONLY the change — so the model EDITS that '
            'result and preserves what the user already liked, instead of '
            'regenerating from scratch and drifting. If the user also '
            'supplies NEW photo(s) for the change (e.g. "this image is good, '
            'add the dog from this photo into the middle"), pass BOTH the '
            'previous generated image AND the new photo(s) as '
            "reference_images, and state each image's role by position in "
            'the prompt (e.g. "image 1 is the current design to keep; image '
            '2 is the dog — place it in the center").'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'prompt': {
                    'type': 'string',
                    'description': (
                        "Image prompt in the user's language. Describe "
                        'composition, background, style, and any '
                        'on-image text (spelled exactly). If reference '
                        'images are passed, assign each a role by '
                        'position and do NOT describe the referenced '
                        "subject's appearance in words."
                    ),
                    'minLength': 1,
                },
                'reference_images': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': (
                        'Reference image URLs and/or workspace-relative '
                        'file paths, in the order the prompt refers to '
                        "them. Up to 14. The referenced subject's true "
                        'appearance is taken from these. When the user '
                        'provides MULTIPLE photos of the SAME product '
                        '(different angles/views/details), pass them ALL '
                        'as references for ONE generation — they are views '
                        'of a single subject, not separate products. Do '
                        'NOT generate one image per photo. Only make '
                        'separate calls if the user clearly asked for '
                        'several DISTINCT products/images; if unsure which '
                        'they meant, ask before generating.'
                    ),
                },
                'model': {
                    'type': 'string',
                    'enum': _IMAGE_MODEL_IDS,
                    'description': (
                        'Image model + tier to use. The user can override '
                        'this on the confirm card, so pick a sensible '
                        'default and let them adjust. The default is the '
                        'safest for on-image TEXT (infographics, banners) '
                        'and high quality; cheaper lanes and higher '
                        'resolutions are available. ' + _IMAGE_MODEL_GUIDE + '.'
                    ),
                },
                'output_name': {
                    'type': 'string',
                    'description': (
                        'Output file name, e.g. "banner.png". Saved '
                        'under the task workspace and shown inline to '
                        'the user.'
                    ),
                },
                'kind': {
                    'type': 'string',
                    'description': (
                        'Optional short label shown on the confirm card '
                        '(e.g. "main", "infographic", "banner", "fun").'
                    ),
                },
            },
            'required': ['prompt'],
        },
    },
])
