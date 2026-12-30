"""How the ads service words a refusal: its codes, and "no such path"."""

from __future__ import annotations

from typing import Any

#: How the service says it has no such path. Two spellings: FastAPI's
#: own ``{"detail": "Not Found"}``, and the newer one that names the
#: missing route and points at the service's own list of them. A route
#: that 404s on purpose carries its own words instead — nothing else
#: the service writes starts this way.
_ROUTE_ABSENT = {'detail': 'Not Found'}
#: The newer spelling's opening words.
_NO_ROUTE = 'No route '

#: A refusal outside the envelope names its code in this header (a
#: store's dead authorization: :data:`AUTHORIZATION_LAPSED`).
ERROR_CODE_HEADER = 'X-Error-Code'
#: A store whose authorization no longer works (Amazon refused the
#: grant): the caller stops using the API for it at once.
AUTHORIZATION_LAPSED = 'authorization_lapsed'


def error_code(response: Any) -> str | None:
    """The service's own error code, from its envelope or its header.

    ``/console`` and ``/ui`` answers carry ``{"error": {"code": ...}}``;
    a plain ``detail`` refusal may name its code in
    :data:`ERROR_CODE_HEADER`. Neither names no code: the status never
    decides.
    """
    header = getattr(response, 'headers', {}).get(ERROR_CODE_HEADER)
    if header:
        return str(header)
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get('error') if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    code = error.get('code')
    return code if isinstance(code, str) and code else None


def is_unknown_route(response: Any) -> bool:
    """Whether the service answered that it has no such path.

    A 404 status alone cannot say: the same status is how the service
    answers for a store, a campaign or a search term it does not have,
    and reading those as missing paths pushes the agent off a route
    that works. The body decides: FastAPI's own answer for an unrouted
    path is exactly ``{"detail": "Not Found"}``, and the service's
    newer one opens by naming the missing route — any other body,
    including one that is not JSON at all, is the route talking.
    """
    if response.status_code != 404:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    if body == _ROUTE_ABSENT:
        return True
    return (
        isinstance(body, dict)
        and isinstance(body.get('detail'), str)
        and body['detail'].startswith(_NO_ROUTE)
    )


def body_of(response: Any) -> Any:
    """The answer's JSON body, or None when it is not JSON."""
    try:
        return response.json()
    except ValueError:
        return None
