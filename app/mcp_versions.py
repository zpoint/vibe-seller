"""MCP protocol revisions both of Vibe Seller's MCP servers speak.

A leaf module (no app imports) shared by the external ``/api/mcp``
endpoint (``app/agent_mcp/router.py``) and the in-task stdio server
(``app/mcp_server.py``), which starts once per agent launch and must not
import the FastAPI graph to answer ``initialize``.
"""

from typing import Any

# Mirrors the reference MCP implementation's ``SUPPORTED_PROTOCOL_VERSIONS``
# — a client that asks for one of them gets the same version back, which
# is what the spec requires ("respond with the same version if the server
# supports it").
SUPPORTED_PROTOCOL_VERSIONS = (
    '2024-11-05',
    '2025-03-26',
    '2025-06-18',
    '2025-11-25',
)
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[-1]


def negotiate_version(requested: Any) -> str:
    """Return the protocol revision to answer an ``initialize`` with.

    Echoes the client's requested revision when this server speaks it,
    otherwise falls back to the newest revision we speak — the same
    rule the reference server applies.
    """
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return LATEST_PROTOCOL_VERSION
