"""What the MCP endpoint says to the chat bot's session.

The chat's agent is a restricted dispatcher (``ChatAgentSession``): no
wait_task, no shell, no file tools, no schedule-plan approval, and
Vibe Seller watches the tasks it starts. It is a client capability set
(:data:`app.agent_mcp.capabilities.CHAT`), not a second copy of the
text: the endpoint composes the SHARED domain text (the MCP
instructions and tool descriptions every external agent reads) with
the chat's capability fragments. This module is the chat package's
entry point to that composed text; it holds no wording of its own, so
it cannot drift from what external agents are told.

Importing this module first is safe: it imports ``app.agent_mcp``,
which never imports back into ``app.chat_channels.mcp_text``.
"""

from app.agent_mcp.capabilities import CHAT
from app.agent_mcp.instructions import CHAT_INSTRUCTIONS
from app.agent_mcp.registry import tool_definitions


def chat_tool_definitions() -> list[dict]:
    """``tools/list`` for the chat bot's session: the shared definitions
    composed for the chat's capabilities. External agents keep the
    shared text unchanged."""
    return tool_definitions(CHAT)


__all__ = ['CHAT_INSTRUCTIONS', 'chat_tool_definitions']
