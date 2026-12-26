"""The ``initialize`` instructions served by ``/api/mcp``.

The instructions a client shows the model at connect time are
composed for its capabilities (:mod:`app.agent_mcp.capabilities`):
the domain facts in the self-guiding core (:func:`self_guidance`) and
the lifecycle block (:func:`app.agent_mcp.lifecycle.render_instructions`)
are shared with every client, and only the sentence that depends on
what the client can do (open a store's browser, wait for a task in a
loop, set Vibe Seller up, decide a schedule plan) is a capability
fragment. The chat bot's session never learns of a tool it does not
have: the fragments name no absent tool.

The first ~500 characters stand alone (what this server is, when to
reach for it, the two discovery tools), because some clients (Codex)
show only the head; then the lifecycle; then the one-sentence error
contract. E6 (``tests/unit/test_agent_mcp_guide.py``) pins the
2,048-character ceiling and that the head names ``get_started``.
"""

from app.agent_mcp.capabilities import CHAT, EXTERNAL, Capabilities
from app.agent_mcp.lifecycle import render_instructions

_SERVER_CORE = (
    'Vibe Seller operates e-commerce stores (Amazon, noon, ...): each '
    "store has its own logged-in browser, and the server's own agent "
    'does the store work in it. Hand it store work as tasks '
    '(create_task, then follow them) — reports 下载报表, ads 广告, '
    'listings, email 邮件 — rather than answering from your own '
    'knowledge.'
)

_BROWSER_TOOL = (
    " To open a store's browser or check it is ready and logged in, "
    'call browser.'
)

_DISCOVERY_EXTERNAL = (
    " Call get_started FIRST (this install's live state: stores, "
    'integrations, what is ready); guide(topic) gives the playbook '
    'for a job, guide with no topic lists them.'
)

_DISCOVERY_CHAT = (
    " Use get_started (this install's live state: stores, "
    'integrations, what is ready) to see whether something is set up.'
)

_RESULT_RULE = (
    " Never report a result the task did not produce; a task's "
    'outcome files come from task_files.'
)

_SETUP_EXTERNAL = (
    ' It can also set itself up — connect email, '
    'WeCom/Feishu/DingTalk and the Amazon Ads API for the user; '
    'get_started says what is missing, and a login returns a link or '
    'QR to relay.'
)

_SETUP_CHAT = (
    ' The user connects integrations in Vibe Seller themselves; '
    'get_started says what is missing.'
)

_ERROR_RULE = (
    'A failed call answers with one JSON object — code, message, '
    'recoverable: retry only when recoverable, fix what the message '
    'names, follow next_step, and never re-send an identical failing '
    'call.'
)


def self_guidance(caps: Capabilities = EXTERNAL) -> str:
    """The self-guiding head for a client with *caps*."""
    parts = [_SERVER_CORE]
    if caps.browser:
        parts.append(_BROWSER_TOOL)
    if caps.self_directed:
        parts.append(_DISCOVERY_EXTERNAL)
    else:
        parts.append(_DISCOVERY_CHAT)
    parts.append(_RESULT_RULE)
    parts.append(_SETUP_EXTERNAL if caps.self_directed else _SETUP_CHAT)
    return ''.join(parts)


def instructions(caps: Capabilities = EXTERNAL) -> str:
    """The complete ``initialize`` instructions for *caps*."""
    return (
        f'{self_guidance(caps)}\n\n{render_instructions(caps)}\n\n{_ERROR_RULE}'
    )


#: What an external agent (the full client) is served at connect time.
INSTRUCTIONS = instructions(EXTERNAL)
#: What the chat bot's dispatch session is served at connect time.
CHAT_INSTRUCTIONS = instructions(CHAT)
