"""Keep a task agent's shell from deleting or clobbering a system file.

The system files (``app.workspace.agent_files.SYSTEM_FILE_RE``) are the
ones vibe-seller creates and every task relies on. The server refuses an
agent's write that would delete or empty one; this is the same rule on
the other door, Bash: ``rm`` / ``unlink`` / ``shred`` / ``truncate`` /
``mv`` naming one, or a ``>`` redirect that would overwrite one (``>>``
appends and stays allowed) — and removing a directory that holds them
(``knowledge/``, ``stores/``, one store's dir).

Like every command-text rule it is best-effort: the agent runs as the
same OS user, and a script can still reach the file. Each write the
server makes is committed, so a file lost that way is in its history.
"""

from __future__ import annotations

import re

from app.ai.shell_patterns import COMMAND_PREFIX

_SYSTEM_PATH = (
    r'(?:knowledge/(?:notes|CATALOG)\.md'
    r'|stores/[^/\s\'"]+/(?:notes\.md|STORE\.md|CATALOG\.md|logistics\.md'
    r'|metadata\.json|browser-routing\.md))'
)
# A directory that HOLDS system files: the shared knowledge dir, the
# stores dir, or one store's dir — removing it removes them.
_SYSTEM_DIR = r'(?:knowledge|stores(?:/[^/\s\'"]+)?)/?'
_END = r'(?=$|[\s\'";&|)])'

# A delete-or-move verb in command position whose arguments name one.
_DELETE_RE = re.compile(
    COMMAND_PREFIX
    + r'(?:rm|unlink|shred|truncate|mv)\b[^;&|\n]*?(?:^|[/\s\'"=])'
    + r'('
    + _SYSTEM_PATH
    + r'|'
    + _SYSTEM_DIR
    + r')'
    + _END
)
# An overwriting redirect (`>`, `>|`, `1>` — never `>>`) onto one.
_CLOBBER_RE = re.compile(
    r'(?<![>&])(?:\d)?>\|?(?!>)\s*[\'"]?(?:[^\s;&|\'"]*/)?'
    + r'('
    + _SYSTEM_PATH
    + r')'
    + _END
)

SYSTEM_FILE_SHELL_DENY = (
    'Blocked: `{path}` is one of the workspace system files — never '
    'deleted, moved or overwritten from the shell. Add to it with '
    'vibe_seller_append_workspace_file, change a passage with '
    'vibe_seller_edit_workspace_file, or drop lines with '
    'vibe_seller_delete_workspace_lines.'
)


def system_file_shell_deny(tool_name: str, tool_input: dict) -> str | None:
    """Refuse a Bash command that would delete or clobber a system file."""
    if tool_name != 'Bash':
        return None
    cmd = str(tool_input.get('command') or '')
    m = _DELETE_RE.search(cmd) or _CLOBBER_RE.search(cmd)
    if m:
        return SYSTEM_FILE_SHELL_DENY.format(path=m.group(1))
    return None
