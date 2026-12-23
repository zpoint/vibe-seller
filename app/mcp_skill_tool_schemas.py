"""MCP tool schemas for the workspace's skills.

Split out of ``app/mcp_tool_schemas.py`` (800-line cap); ``TOOLS``
splices ``SKILL_TOOLS`` in at the same position. The workspace
assistant gets these too (``ASSISTANT_SKILL_TOOLS``), with
``vibe_seller_edit_skill`` from ``app/mcp_workspace_tool_schemas.py``.
"""

SKILL_TOOLS = [
    {
        'name': 'vibe_seller_list_skills',
        'description': (
            "List this workspace's skills, to find one that already "
            'covers a workflow before writing a new one — e.g. when the '
            'user asks to "save this workflow as a skill" / "保存为技能" '
            'or to change a skill. Returns an array of {slug, name, '
            'description, source, updatable}. Match on `description`, '
            'which says what a skill is for, not just on the slug. '
            "`source` is 'builtin' (shipped with the app; read-only, so "
            "a new skill references it), 'imported' (installed from a "
            "path or URL) or 'custom' (written in this workspace). "
            '`updatable` skills (custom and imported) can be changed '
            'one passage at a time with vibe_seller_edit_skill or '
            'replaced whole with vibe_seller_save_skill; a skill a '
            'connected service delivers lists as built-in and is not '
            'updatable. Takes no arguments.'
        ),
        'inputSchema': {'type': 'object', 'properties': {}, 'required': []},
    },
    {
        'name': 'vibe_seller_save_skill',
        'description': (
            'Write a user skill as text — a new one, or a full '
            "replacement of an existing custom or imported skill's "
            'SKILL.md — so later tasks load it. Use it to turn a '
            'workflow from this task into a skill. It saves to the '
            "shared workspace; this task's own .claude/ copy is "
            'discarded when the task ends, so a skill written there '
            'with the built-in Write is lost.\n'
            '\n'
            'Division of labour between the skill tools: this one '
            'authors text; vibe_seller_edit_skill changes one passage '
            'of an existing skill (a fix, an added step) without '
            'retyping the rest; vibe_seller_import_skill installs a '
            'skill directory or URL the user already has, byte for '
            'byte.\n'
            '\n'
            'Pass `slug` (lowercase letters/digits/hyphens), the full '
            '`skill_md` (SKILL.md content: YAML frontmatter with `name` '
            'and a third-person `description` that names when to use '
            'it, then a concise body), and optional `files` (a map of '
            'relative path → content for bundled references or '
            'scripts). `skill_md` replaces SKILL.md entirely, so to '
            'extend a skill read its current SKILL.md and pass the '
            'merged whole; `files` adds or replaces only the files it '
            'names, and the other bundled files stay. Read-only slugs '
            '(built-in skills, and skills a connected service '
            'delivers) are refused: save under a new slug whose skill '
            'references the read-only one.'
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
            'Install a skill the user already has — a whole directory '
            'or a URL — into the shared workspace as a user skill, so '
            'later tasks load it. Use it whenever the user points at '
            'a skill they already have: "把我电脑上 <path> 这个 skill 装到 '
            'Vibe Seller", "install the skill at ~/.codex/skills/foo", '
            '"从这个链接安装这个技能 <url>". This tool copies the tree '
            'byte for byte (binary files, scripts and executable bits '
            'included) without the bytes passing through you, which '
            'retyping the files with save_skill or Write cannot do.\n'
            '\n'
            'Pass exactly one source: `path` — a skill directory on '
            'this machine (it must contain SKILL.md at its root); or '
            '`url` — a GitHub tree/blob URL of a skill folder or a '
            'direct archive URL (.tar.gz / .zip / .skill), which the '
            'server fetches. Pass the url exactly as given (scheme, '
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
            'refused; an existing user skill is refused '
            'unless overwrite=true — that deletes their current copy, '
            'so ask the user first and re-call with overwrite=true '
            'once they agree; '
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
                        'Skill directory on this machine — absolute '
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
                        'URL (.tar.gz/.zip/.skill). Pass exactly the '
                        'URL the user gave — scheme, host, port and '
                        'path verbatim; do not rewrite it into a raw '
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
                        'Replace an existing user skill at this slug. '
                        'It deletes their current copy, so confirm '
                        'with your user first, then re-call with '
                        'overwrite=true.'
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
]
