"""MCP tool schemas for the shared workspace files (CRUD for agents).

Split out of ``app/mcp_tool_schemas.py`` (800-line cap); ``TOOLS``
splices ``WORKSPACE_EDIT_TOOLS`` in, so the agent-facing list is one.

Shaped after Claude Code's own Write/Edit tools: append ADDS, edit
replaces one exact passage, delete-lines drops numbered lines, and
write writes a whole file. The rules live server-side in
``app/workspace/agent_files.py``.

**Why not "write the file back" for every change.** A tool that can
only replace makes every change a full retype. Observed: removing
passages from a 640-line store note, every retype slipped somewhere and
the run looped; adding a few lines, agents rewrote a 1,700-line shared
note with just their new section, and one "tried the tool" by writing
``test`` over a store's notes. Naming the passage or the lines leaves
nothing to retype, and the server applies the change itself.
"""

WORKSPACE_EDIT_TOOLS = [
    {
        'name': 'vibe_seller_write_workspace_file',
        'description': (
            'Write a whole file in the shared workspace from a relative '
            'path (e.g. "stores/my-store/seller-info.md", '
            '"store-data/my-store/ads/report.tsv", or a tier '
            '"knowledge/CATALOG.md"). The built-in Write tool cannot write '
            'through the workspace symlinks; this can, and creates parent '
            'directories. It replaces what the file says: to add to an '
            'existing file use vibe_seller_append_workspace_file; to '
            'change a passage, vibe_seller_edit_workspace_file.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': (
                        'Relative path from workspace root '
                        '(e.g. "stores/my-store/notes.md")'
                    ),
                },
                'content': {
                    'type': 'string',
                    'description': 'The whole file content',
                },
            },
            'required': ['path', 'content'],
        },
    },
    {
        'name': 'vibe_seller_append_workspace_file',
        'description': (
            'Add text to the end of a shared workspace file (e.g. a new '
            'fact to "stores/my-store/logistics.md" or '
            '"knowledge/<topic>.md"), '
            'creating the file if it does not exist. What the file already '
            'says is kept as it is — this is the way to add to notes.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': (
                        'Relative path from workspace root '
                        '(e.g. "knowledge/notes.md")'
                    ),
                },
                'content': {
                    'type': 'string',
                    'description': 'The text to add, on lines of its own',
                },
            },
            'required': ['path', 'content'],
        },
    },
    {
        'name': 'vibe_seller_edit_workspace_file',
        'description': (
            'Replace one exact passage of a shared workspace file (e.g. a '
            'line in "stores/my-store/notes.md" that is no longer true). '
            'old_string must match the file exactly and only once — include '
            'surrounding lines to make it unique, or set replace_all. An '
            'empty new_string removes the passage. Same parameters as the '
            'built-in Edit tool.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': 'Relative path from workspace root',
                },
                'old_string': {
                    'type': 'string',
                    'description': 'The exact text to replace',
                },
                'new_string': {
                    'type': 'string',
                    'description': 'The text to put in its place',
                },
                'replace_all': {
                    'type': 'boolean',
                    'description': 'Replace every occurrence (default false)',
                },
            },
            'required': ['path', 'old_string', 'new_string'],
        },
    },
    {
        'name': 'vibe_seller_delete_workspace_lines',
        'description': (
            'Delete whole lines from a workspace file (e.g. '
            '"stores/my-store/notes.md") without rewriting it. Give the '
            "file's current number of lines and the 1-based, inclusive "
            'line ranges to remove, as numbered when you read it; the '
            'server deletes exactly those lines and refuses the call if '
            'the file has a different number of lines by then (re-read '
            'it and try again).'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': (
                        'Relative path from workspace root '
                        '(e.g. "stores/my-store/notes.md")'
                    ),
                },
                'line_count': {
                    'type': 'integer',
                    'description': 'Number of lines the file has now',
                },
                'ranges': {
                    'type': 'array',
                    'description': (
                        'Line ranges to delete, each [first, last], '
                        '1-based and inclusive'
                    ),
                    'items': {
                        'type': 'array',
                        'items': {'type': 'integer'},
                        'minItems': 2,
                        'maxItems': 2,
                    },
                },
            },
            'required': ['path', 'line_count', 'ranges'],
        },
    },
    {
        'name': 'vibe_seller_delete_workspace_file',
        'description': (
            'Delete one knowledge file under stores/ or knowledge/ once '
            'its passages have moved to the files for their topics. Not a '
            'directory, not knowledge/project/, and never a system file '
            '(notes.md, STORE.md, CATALOG.md, logistics.md, '
            'browser-routing.md, metadata.json). The workspace is '
            'versioned, so a deleted file can be brought back.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'path': {
                    'type': 'string',
                    'description': (
                        'Relative path from workspace root '
                        '(e.g. "stores/my-store/old-topic.md")'
                    ),
                },
            },
            'required': ['path'],
        },
    },
    {
        'name': 'vibe_seller_edit_skill',
        'description': (
            'Replace one passage in a file of a skill that is not '
            'built-in (one the user wrote, imported, or got with an '
            'integration). `old_text` must appear exactly once in the '
            'file; include enough around it to be unique. Any file may be '
            'changed, SKILL.md, scripts and requirements.txt included; '
            "after changing code, run it to show it works (this task's "
            'copy of the skill changes too). Read-only skills (built-in, '
            'and the ads skill a connected ads service delivers) refuse '
            'edits: write what is wrong in the correction file '
            'knowledge/skills/<skill>.md instead. Each change is '
            'committed to the workspace history.'
        ),
        'inputSchema': {
            'type': 'object',
            'properties': {
                'slug': {'type': 'string', 'description': 'Skill slug'},
                'path': {
                    'type': 'string',
                    'description': (
                        'File inside the skill, e.g. "SKILL.md" or '
                        '"scripts/export.py"'
                    ),
                },
                'old_text': {
                    'type': 'string',
                    'description': 'The exact text to replace',
                },
                'new_text': {
                    'type': 'string',
                    'description': 'The text to put in its place',
                },
            },
            'required': ['slug', 'path', 'old_text', 'new_text'],
        },
    },
]
