"""JSON-RPC 2.0 + MCP wire helpers for the hosted ``/api/mcp`` endpoint.

Kept deliberately small: the endpoint speaks one JSON document per
call, so the only protocol facts this module owns are the error codes
and the success/failure envelopes; the protocol-revision negotiation is
shared with the in-task server (``app/mcp_versions.py``).
"""

from typing import Any

JSONRPC_VERSION = '2.0'

# Standard JSON-RPC 2.0 error codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
# caller was not authenticated (HTTP 401).
UNAUTHORIZED = -32001
# Application-level code: the request was refused — by the transport
# guard (cross-site where that is not allowed), or because the caller
# is an agent this server runs itself (HTTP 403).
FORBIDDEN = -32002


def success(request_id: Any, result: dict) -> dict:
    """A JSON-RPC success envelope."""
    return {'jsonrpc': JSONRPC_VERSION, 'id': request_id, 'result': result}


def failure(
    request_id: Any,
    code: int,
    message: str,
    data: Any = None,
) -> dict:
    """A JSON-RPC error envelope."""
    error: dict[str, Any] = {'code': code, 'message': message}
    if data is not None:
        error['data'] = data
    return {'jsonrpc': JSONRPC_VERSION, 'id': request_id, 'error': error}


def is_notification(message: dict) -> bool:
    """True when *message* is a JSON-RPC notification (no ``id``).

    ``id: 0`` is a legal request id, so the test is membership of the
    key, not truthiness of the value.
    """
    return 'id' not in message or message.get('id') is None
