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
from app.mcp_skill_tool_schemas import SKILL_TOOLS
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
        'description': (
            'List the stores on this install: each with its `id`, '
            '`name`, `slug` (its folder under stores/), browser and the '
            'platforms and marketplace countries it sells on. Use it in '
            'a task with no store to choose which stores to delegate '
            'to: `vibe_seller_create_task` takes the store `name` (or '
            'its `slug` or `id`) as `store_id`. Takes no arguments.'
        ),
        'inputSchema': {'type': 'object', 'properties': {}, 'required': []},
    },
    {
        'name': 'vibe_seller_list_tasks',
        'description': (
            "Read other tasks' outcomes: each task with its `id`, "
            '`title`, `status`, `result`, `error` and timestamps, newest '
            "first. Pass your own task's id as `parent_task_id` to read "
            "your sub-tasks' results (for example when the user asks "
            'about them in a later turn), or a `store_id` for one '
            "store's recent work. With no filter it lists every task."
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'store_id': {
                    'type': 'string',
                    'description': (
                        "Optional. Only this store's tasks: its `name` "
                        'from vibe_seller_list_stores (preferred), or its '
                        'slug or id.'
                    ),
                },
                'parent_task_id': {
                    'type': 'string',
                    'description': (
                        'Optional. Only the sub-tasks of this task — '
                        'usually your own task id.'
                    ),
                },
            },
            'required': [],
        },
    },
    {
        'name': 'vibe_seller_create_task',
        'description': (
            "Delegate store work to a sub-task that runs in that store's "
            'own logged-in browser. Use it from a task with no store '
            "when the work needs a store's seller center or other "
            'store pages: one sub-task per store, which handles every '
            'marketplace of that store. The new task is always your '
            'sub-task, and its result comes back to you. Pass the '
            'store as `store_id` — its `name` from '
            'vibe_seller_list_stores is preferred (its `slug` or `id` '
            'works too) — a short `title`, and the full brief in '
            "`description` — the sub-task's agent starts with none of "
            'this conversation, so write what to do, for which '
            'marketplaces and dates, and what to report back. A '
            'sub-task always has a store, and only a top-level task '
            'creates sub-tasks; a call outside that shape is refused '
            'with the reason. Returns the new task (its `id`, and '
            '`store` — the name of the store it was created on, so you '
            'can check it against the store you named) and `next`, '
            'which says what to do once every sub-task is created.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'title': {
                    'type': 'string',
                    'description': (
                        'Short label shown in the task list, e.g. '
                        '"acme — download the March settlement report".'
                    ),
                },
                'store_id': {
                    'type': 'string',
                    'description': (
                        'The store the sub-task works in: its `name` '
                        'from vibe_seller_list_stores (preferred), or '
                        'its slug or id.'
                    ),
                },
                'description': {
                    'type': 'string',
                    'description': (
                        "The brief the sub-task's agent follows, written "
                        'for a colleague who has not seen this '
                        'conversation: the goal, the marketplaces and '
                        'date range, any rules the user gave, and what '
                        'the result should contain.'
                    ),
                },
            },
            'required': ['title', 'store_id'],
        },
    },
    *SCHEDULE_DRAFT_TOOLS,
    *EMAIL_TOOLS,
    {
        'name': 'vibe_seller_set_task_error',
        **_ALWAYS_LOADED,
        'description': (
            'End a task that has no usable deliverable at all — the '
            'browser never started, the site or a required service is '
            'unreachable. The message is shown to the user as the '
            "task's error, and the task ends as failed once your "
            'session ends, so end it after this call. A partial '
            'deliverable goes to vibe_seller_set_task_result with its '
            'gaps listed in `incomplete` instead.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'error': {
                    'type': 'string',
                    'description': (
                        'What failed and what the user can do about it, '
                        'in plain words.'
                    ),
                },
            },
            'required': ['error'],
        },
    },
    {
        'name': 'vibe_seller_get_schedule_state',
        'description': (
            'For a scheduled task: read the value an earlier run of '
            'the same schedule saved under `key`, to resume where the '
            'last run left off (e.g. the last processed order id). '
            'Returns `value` (string or null) with `key`, `updated_at` '
            'and `updated_by_task_id`. When `value` is null the reply '
            'also lists `other_known_keys`, the keys this schedule '
            'does have: if the cursor you want is there under another '
            'name, read that key — it is the one an earlier run wrote. '
            'An empty `other_known_keys` means this is the first run. '
            'The schedule is the one this task belongs to, and in a '
            'schedule that runs once per store the value is kept per '
            'store, so each store resumes from its own cursor.'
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
            'For a scheduled task: save a value under `key` for the '
            'next run of the same schedule to read with '
            'vibe_seller_get_schedule_state; it replaces any earlier '
            'value. Use it after you have consumed something with a '
            'cursor (emails, orders, messages) and reported it, so '
            'the next run starts after it.'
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
                        'and empty are rejected the same way: a run '
                        'with nothing new to save leaves the cursor as '
                        'it is.'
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
            'Add one cross-store step to a schedule that runs once per '
            'store: it runs after every store of a run has finished. '
            'Use it while designing such a schedule, when the work '
            'needs a single combined step at the end — one report, '
            'pull request or message covering all stores, or a retry '
            'of the stores that failed. Work that is complete per '
            'store needs no such step, and the per-store steps stay '
            "in the per-store work. `description` is that step's "
            'instruction; at run time one extra task follows it, '
            "handed a batch_results.json with every store's status, "
            'result and output location. The schedule is the one this '
            'task belongs to; a schedule that does not run once per '
            'store refuses it.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'description': {
                    'type': 'string',
                    'description': (
                        'The combined step in plain words, e.g. "Bundle '
                        "every store's report into one pull request and "
                        'send one WeCom message listing them."'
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
            'List the group chat bots configured on this install, to '
            'find the one to post a report or alert to. Platforms: '
            'WeCom / WeChat Work (企业微信), DingTalk (钉钉), Feishu / '
            'Lark (飞书) and Slack. Returns an array of {id, name, '
            'platform, can_send_file, max_message}: pass the `id` to '
            'vibe_seller_send_chat_message or, where `can_send_file`, '
            'vibe_seller_send_chat_file; `max_message` is the '
            "platform's size limit. The webhook URLs and secrets stay "
            'on the server. Takes no arguments.'
        ),
        'inputSchema': {'type': 'object', 'properties': {}, 'required': []},
    },
    {
        'name': 'vibe_seller_send_chat_message',
        'description': (
            'Post a message to a group through its configured chat '
            'bot — to deliver a report or an alert to the team chat '
            'the user named. Use msgtype="markdown" for reports with '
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
            'Split longer content across multiple calls.'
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
            'Send a file (PDF, image, xlsx, …) to a group through its '
            'configured bot — e.g. a payment receipt or an exported '
            'report the user wants in the team chat. Only WeCom '
            '(企业微信) group bots carry files (`can_send_file` in '
            'vibe_seller_list_chat_bots). The file is one in your task '
            'workspace (a relative path such as '
            '"reports/settlement.xlsx") or a browser download under '
            '$VIBE_STORE_DOWNLOADS (absolute path). Limit: 20 MB. The '
            'webhook secret stays on the server.'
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
                    'description': (
                        'The file: a path relative to your task '
                        'workspace, or an absolute path under '
                        '$VIBE_STORE_DOWNLOADS or /tmp.'
                    ),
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
            "Record the task's answer — the result the user reads on "
            'the task page, rendered as markdown.\n'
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
            'Pass exactly one of `result` / `result_file`:\n'
            '\n'
            '1. **Direct content** — `result` is the text itself. '
            'Use it when the deliverable is short (roughly < 10 KB): '
            'a one-line confirmation, a short summary, a JSON '
            'payload, a metric row. `result` is read as text, so a '
            'short answer like `report.md` or `/2025-Q3` is a valid '
            'result.\n'
            '\n'
            '2. **Declared file** — `result_file` is a path to a '
            'file you already wrote in your task workspace (e.g. '
            '`"./AD_AUDIT_2026-04-30.md"`); its contents become the '
            'result. Use it for long-form deliverables (full '
            'reports, audits, plans). Compose those with the '
            'built-in `Write` tool first: `Write` streams content as '
            'you compose it, which is much faster than packing a '
            '25 KB payload into one tool call (some providers stall '
            'on large tool inputs). A `result_file` that names no '
            'file in your workspace is refused: write the file '
            'first.\n'
            '\n'
            'The task completes when your session ends; call this '
            'again to update the result. If you never call it, your '
            'last message is saved as the result.\n'
            '\n'
            'A partial deliverable is still a deliverable: record '
            'the partial output and list what is missing in '
            '`incomplete`. That is how an unfinished but useful run '
            'ends.\n'
            '\n' + FILES_TOOL_NOTE + '\n\n'
            '`vibe_seller_set_task_error` is for a run with no '
            'usable deliverable at all (browser never started, site '
            'unreachable); caveats about work you did produce '
            'belong in this result.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'result': {
                    'type': 'string',
                    'description': (
                        'The result text to record, read as text '
                        '(markdown). Alternative to `result_file` — '
                        'send one of the two.'
                    ),
                },
                'result_file': {
                    'type': 'string',
                    'description': (
                        'Path to a file in your task workspace holding '
                        'the deliverable (e.g. '
                        '"./AD_AUDIT_2026-06-10.md"); its contents are '
                        'recorded as the result. Alternative to '
                        '`result` — send one of the two.'
                    ),
                },
                'incomplete': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': (
                        'Optional. One short line per thing you could '
                        'not finish, when the deliverable is usable but '
                        'partial. The items are shown to the user as '
                        'caveats on the result; the result is checked '
                        'the same way as a complete one.'
                    ),
                },
                'files': FILES_ARG_SCHEMA,
            },
            # Exactly one of the two deliverable fields is enforced by the
            # handler (app/routers/task_submission.py), not here: the API
            # rejects a top-level anyOf and the tool silently disappears.
        },
    },
    *SKILL_TOOLS,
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
            "Contract: (1) Write the `prompt` in the user's language. "
            '(2) When the image must depict a real product or person, '
            'pass photos of it as `reference_images` and instruct the '
            'model to replicate them faithfully — never describe its '
            'appearance (material/texture/shape) in words, and state '
            "each reference image's role by position in the prompt "
            '("image 1 is the style reference; images 2-3 are the '
            'product"). (3) This call pauses for the user to review and '
            'edit the prompt/model before anything is generated — that '
            'is expected; wait for the result. The model on the card is '
            "the user's choice — if a call fails, retry the same model. A "
            '504 "still running" means the job is alive on the provider '
            'and a retry with that same model resumes it at no extra '
            'cost; switching models abandons a paid image, produces a '
            'different one, and overrides what the user picked. (4) It '
            'fails immediately '
            'if no vision key is configured — tell the user to set it '
            'in Settings → AI → Vision. On success it returns the saved '
            'workspace `path`; view the file to self-audit against the '
            'references and the requested text, and regenerate with a '
            'corrected prompt if anything differs. If you cannot actually '
            'see the image (the Read comes back as something you cannot '
            'look at), say so and let the user judge — it is displayed '
            'inline in the task. Never substitute a pixel-measurement '
            'script for looking, and never act on what such a script '
            'measured. (5) Every image this tool is asked to produce is '
            'produced by the model through this tool, and '
            "`generated_images/` is this tool's directory: each file's "
            "recorded prompt+model is what the user's inline card "
            'claims, so nothing local writes into it or overwrites a '
            'file there. A change to a '
            'generated image — "just remove the background", "only crop '
            'it", "make it pure white" — is fixed the way (6) describes, '
            'not by post-processing it. Local image processing is '
            "otherwise ordinary work: resize a user's photo to a "
            "platform's minimum, webp→jpg, crop a screenshot, edit a "
            'copy of a generated file you wrote out to work on — just '
            'deliver those as your own files, never under '
            '`generated_images/`. (6) Revising an image you '
            'already generated — for any change, whether the user asked '
            'for it (lighter/darker, bigger/smaller, recolour, remove or '
            'add an element, change composition) or your own audit found '
            'it (background not pure white, product touching the edges or '
            'filling too much of the frame, misspelt on-image text): call this tool again and '
            'include the previous generated image (its workspace '
            '`path`, e.g. generated_images/…) as a reference_image, with a '
            'prompt describing only the change — so the model edits that '
            'result and preserves what the user already liked, instead of '
            'regenerating from scratch and drifting. If the user also '
            'supplies new photo(s) for the change (e.g. "this image is good, '
            'add the dog from this photo into the middle"), pass both the '
            'previous generated image and the new photo(s) as '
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
                        'position and do not describe the referenced '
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
                        'provides multiple photos of the same product '
                        '(different angles/views/details), pass them all '
                        'as references for one generation — they are views '
                        'of a single subject, so they make one image, '
                        'not one per photo. Separate calls are for '
                        'when the user clearly asked for several '
                        'distinct products/images; if unsure which '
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
                        'safest for on-image text (infographics, banners) '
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
