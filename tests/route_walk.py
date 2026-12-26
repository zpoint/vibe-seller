"""The app's API routes, for the guards that must see every one of them.

Several security tables (token scope, interactive-only, secret guard,
MCP route gates) are checked against the real routes. A walk that
silently drops routes turns those checks vacuous, so there is ONE walk:
FastAPI's supported ``iter_route_contexts`` (the layout of ``app.routes``
is private and changes between releases), and it refuses to answer when
it misses a route the app's own OpenAPI schema publishes.
"""

import warnings

from fastapi.routing import APIRoute, iter_route_contexts


def api_routes(app) -> list:
    """Every APIRoute of *app*, as served: the path, methods and
    dependencies include what each ``include_router`` added."""
    routes = [
        context
        for context in iter_route_contexts(app.routes)
        if isinstance(context.original_route, APIRoute)
    ]
    walked = {
        (method, route.path_format)
        for route in routes
        for method in route.methods
    }
    with warnings.catch_warnings():
        # One ``api_route`` serving PUT and POST shares an operation id:
        # a note about the schema's ids, which are not read here.
        warnings.filterwarnings('ignore', message='Duplicate Operation ID')
        paths = app.openapi()['paths']
    published = {
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
    }
    missed = published - walked
    assert published and not missed, f'route walk missed: {sorted(missed)}'
    return routes
