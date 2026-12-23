"""The external MCP honours every route's caller check.

An MCP adapter calls a REST route function directly and hands it the
caller (``_user=ctx.user``), so FastAPI never runs the route's caller
dependency — and ``require_admin`` never refuses a member. The check a
caller dependency declares (``app.auth.CALLER_DEPENDENCIES``) is run
by ``call_route`` instead, before the route.

Every case here is generated from the code: the routes the adapters
pass to ``call_route`` (read from ``app/agent_mcp/``) joined with the
dependencies those routes declare. A new admin route an adapter starts
calling is covered without being listed.
"""

import functools
import inspect

from fastapi import HTTPException
import fastapi.params
import pytest

from app.agent_mcp.support import call_route
from app.api_token_scope import matching_refusal
from app.auth import CALLER_DEPENDENCIES, require_admin
from app.database import get_db
from app.main import app
from app.models.user import User
from tests.mcp_route_table import (
    caller_check_params,
    depends_params,
    gated_mcp_routes,
    mcp_api_routes,
    mcp_routes,
    route_id,
)

pytestmark = pytest.mark.unit

_GATED = gated_mcp_routes()


def _spy(route):
    """A stand-in with the route's exact signature that records calls.

    ``functools.wraps`` sets ``__wrapped__``, which
    ``inspect.signature`` follows — so ``call_route`` sees the route's
    own parameters and dependencies, but the route body never runs.
    """
    calls = []

    @functools.wraps(route)
    async def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return 'ran'

    return spy, calls


def _arguments(route, caller: User) -> dict:
    """Every parameter the adapter must supply: the caller for the
    caller dependencies, a placeholder for the rest."""
    callers = set(caller_check_params(route)) | {
        name
        for name, dependency in depends_params(route).items()
        if dependency in CALLER_DEPENDENCIES
    }
    arguments = {}
    for name, param in inspect.signature(route).parameters.items():
        if name in callers:
            arguments[name] = caller
        elif param.default is inspect.Parameter.empty or isinstance(
            param.default,
            fastapi.params.Param | fastapi.params.Depends | fastapi.params.Body,
        ):
            arguments[name] = object()
    return arguments


def test_the_admin_routes_are_found():
    """The generator finds the admin routes the adapters call (a
    sanity floor: an empty parametrisation would pass vacuously)."""
    names = {route_id(route) for route in _GATED}
    assert 'cli_integrations.enable' in names
    assert 'ads.sync_stores' in names
    assert all(
        require_admin in depends_params(route).values() for route in _GATED
    )


@pytest.mark.parametrize('route', _GATED, ids=route_id)
async def test_member_is_refused_before_the_route_runs(route):
    spy, calls = _spy(route)
    member = User(id='m', username='member', role='member')
    with pytest.raises(HTTPException) as refused:
        await call_route(spy, **_arguments(route, member))
    assert refused.value.status_code == 403
    assert refused.value.detail == 'Admin access required'
    assert calls == []


@pytest.mark.parametrize('route', _GATED, ids=route_id)
async def test_admin_reaches_the_route(route):
    spy, calls = _spy(route)
    admin = User(id='a', username='admin', role='admin')
    assert await call_route(spy, **_arguments(route, admin)) == 'ran'
    assert len(calls) == 1


def test_every_mcp_route_dependency_is_known():
    """A route an adapter calls takes only a db session and caller
    dependencies ``call_route`` knows the check of. A new caller
    dependency (say, an owner check) must be registered with
    ``app.auth.caller_dependency`` or ``call_route`` would skip it."""
    unknown = {
        f'{route_id(route)}({name}={dependency.__qualname__})'
        for route in mcp_routes()
        for name, dependency in depends_params(route).items()
        if dependency is not get_db and dependency not in CALLER_DEPENDENCIES
    }
    assert not unknown


def test_mcp_routes_declare_no_route_level_dependencies():
    """``dependencies=[...]`` on a decorator or router is invisible in
    the handler's signature, so a direct call can neither supply nor
    check it — an MCP-reachable route must declare its caller as a
    parameter."""
    routes = mcp_api_routes(app)
    assert routes
    level = {
        f'{sorted(route.methods)} {route.path}'
        for route in routes
        if route.dependencies
    }
    assert not level


def test_no_mcp_route_is_refused_to_api_tokens():
    """The MCP's callers hold ``vst_`` tokens, and the routes a token
    may never touch are refused by path in a middleware the MCP's
    direct calls do not pass through — so none of them may be
    reachable from an adapter."""
    reached = {
        f'{method} {route.path}'
        for route in mcp_api_routes(app)
        for method in route.methods
        if matching_refusal(method, route.path) is not None
    }
    assert not reached
