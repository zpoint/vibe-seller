"""``/api/mcp`` is for agents OUTSIDE Vibe Seller.

An agent Vibe Seller runs itself (a task agent, the workspace
assistant) has its tools from the in-process MCP server
(``app/mcp_server.py``) and acts as the AI bot. It can read that
bot's JWT from its own launch config, so the identity is refused here:
work done through the external endpoint would be recorded as an
outside client's and skip what the in-task tools know about the task.
"""

from fastapi import Request
import jwt

from app.auth import ALGORITHM, COOKIE_NAME
from app.config import AI_BOT_ROLE, AI_BOT_USER_ID, JWT_SECRET
from app.models.user import User

# Read by the agent that made the call, so it says what to do instead.
TASK_AGENT_REFUSAL = (
    '/api/mcp is only for agents outside Vibe Seller, and you are an '
    'agent running inside it: do not call it. You have your own tools '
    'for this, named mcp__vibe-seller__vibe_seller_* (for example '
    'mcp__vibe-seller__vibe_seller_create_task). If that tool is in '
    'your tool list, call it by that full name directly, even if the '
    'ToolSearch output looks empty; otherwise load it with ToolSearch, '
    'query "select:mcp__vibe-seller__vibe_seller_create_task". If the '
    'call itself fails, say so in your answer instead of going around it.'
)


def _is_bot_claims(claims: dict) -> bool:
    return (
        claims.get('role') == AI_BOT_ROLE or claims.get('sub') == AI_BOT_USER_ID
    )


def _is_bot_jwt(credential: str) -> bool:
    try:
        # Expiry is not checked: a lapsed bot token is still the bot's,
        # and a server with login off would otherwise serve it.
        claims = jwt.decode(
            credential,
            JWT_SECRET,
            algorithms=[ALGORITHM],
            options={'verify_exp': False},
        )
    except jwt.PyJWTError:
        return False
    return _is_bot_claims(claims)


def is_task_agent(request: Request, user: User) -> bool:
    """Whether the AI bot is calling, by any credential it presented.

    Both transports are read, not only the one that authenticated: with
    login off, an unusable cookie beside the bot's Bearer token resolves
    to the default admin. A request with NO credential on such a server
    cannot be told apart from the owner's, and is not refused.
    """
    if user.role == AI_BOT_ROLE or user.id == AI_BOT_USER_ID:
        return True
    _, _, bearer = request.headers.get('Authorization', '').partition(' ')
    return any(
        _is_bot_jwt(credential)
        for credential in (request.cookies.get(COOKIE_NAME, ''), bearer)
        if credential
    )


def is_agent_credential(request: Request, user: User) -> bool:
    """Whether the caller is an agent's own credential, not a person's:
    the AI bot by any credential it presented (the in-task MCP sends its
    JWT as the auth cookie, the workspace assistant as a Bearer token),
    or any other service JWT."""
    return getattr(
        request.state, 'auth_via', None
    ) == 'service' or is_task_agent(request, user)
