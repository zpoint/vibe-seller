"""The REST routes the external MCP reaches, read from its code.

Every MCP adapter reaches a route through ``call_route(route_fn, ...)``
(``app/agent_mcp/support.py``). Reading those calls out of the source
gives the tests the real set — a route a new adapter starts calling is
covered without anyone adding it to a list.
"""

import ast
import importlib
import inspect
from pathlib import Path

import fastapi.params

from app.auth import CALLER_DEPENDENCIES

_MCP_DIR = Path(__file__).resolve().parents[1] / 'app' / 'agent_mcp'


def _resolve(module, node: ast.expr):
    """The object a ``name`` / ``name.attr`` expression names in *module*."""
    if isinstance(node, ast.Name):
        return getattr(module, node.id)
    if isinstance(node, ast.Attribute):
        return getattr(_resolve(module, node.value), node.attr)
    raise AssertionError(f'call_route target is not a name: {ast.dump(node)}')


def mcp_routes() -> set:
    """Every route function an MCP adapter passes to ``call_route``."""
    routes = set()
    for path in sorted(_MCP_DIR.glob('*.py')):
        module = importlib.import_module(f'app.agent_mcp.{path.stem}')
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == 'call_route'
            ):
                routes.add(_resolve(module, node.args[0]))
    return routes


def depends_params(route) -> dict[str, object]:
    """The route's ``Depends`` parameters: name → dependency callable."""
    return {
        name: param.default.dependency
        for name, param in inspect.signature(route).parameters.items()
        if isinstance(param.default, fastapi.params.Depends)
    }


def caller_check_params(route) -> dict[str, object]:
    """The route's caller-dependency parameters that carry a check."""
    return {
        name: CALLER_DEPENDENCIES[dependency]
        for name, dependency in depends_params(route).items()
        if CALLER_DEPENDENCIES.get(dependency) is not None
    }


def gated_mcp_routes() -> list:
    """The MCP-reachable routes whose caller dependency checks a role."""
    return sorted(
        (route for route in mcp_routes() if caller_check_params(route)),
        key=lambda route: f'{route.__module__}.{route.__qualname__}',
    )


def route_id(route) -> str:
    """A stable, readable id for a route function (pytest ids)."""
    return f'{route.__module__.rsplit(".", 1)[-1]}.{route.__qualname__}'


def _route_views(routes):
    """Flatten an app's route tree into its APIRoutes (the lazy
    ``_IncludedRouter`` wrapper hides plain routes behind candidates;
    the same walk as ``tests/unit/test_api_token_scope.py``)."""
    for route in routes:
        candidates = getattr(route, 'effective_candidates', None)
        if callable(candidates):
            yield from _route_views(candidates())
            continue
        if hasattr(route, 'methods') and hasattr(route, 'dependant'):
            yield route


def mcp_api_routes(app) -> list:
    """The app's APIRoutes whose endpoint an MCP adapter calls."""
    reachable = mcp_routes()
    return [
        route
        for route in _route_views(app.routes)
        if route.endpoint in reachable
    ]
