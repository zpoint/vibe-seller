"""With login on, a caller with no credential reaches only listed routes.

Walks every route the app serves and calls it. A new route that forgets
its auth dependency answers something other than 401 and fails here; a
new public route has to be listed, with the reason it may be public.
"""

import asyncio
import re

import pytest

from app.main import app
from tests.route_walk import api_routes

pytestmark = pytest.mark.workflow

# (method, path) -> why no credential is needed.
PUBLIC = {
    ('GET', '/api/health'): 'liveness probe',
    ('GET', '/api/version'): 'version probe',
    ('GET', '/api/auth/status'): 'the login page asks whether to show',
    ('POST', '/api/auth/login'): 'signing in',
    ('POST', '/api/auth/logout'): 'clearing a cookie',
    ('GET', '/api/settings'): 'no secrets; the login page reads it',
    ('GET', '/api/system/info'): 'login page footer',
    ('GET', '/api/system/update-check'): 'login page update notice',
    ('GET', '/api/plugins'): 'the UI loads before sign-in',
    ('POST', '/api/telemetry/locale'): 'UI language, sent before sign-in',
    ('GET', '/api/ziniao/launcher'): 'static launcher script',
    ('GET', '/api/mcp'): 'always 405: this server offers no stream',
    ('POST', '/api/skill-uploads/{upload_id}'): 'one-time upload id',
    ('PUT', '/api/skill-uploads/{upload_id}'): 'one-time upload id',
    ('PUT', '/api/attachment-uploads/{upload_id}'): 'one-time upload id',
    ('GET', '/api/dida365/callback'): 'OAuth redirect, checked by state',
    (
        'GET',
        '/api/custom-mcp-servers/sign-in/callback',
    ): 'OAuth redirect, checked by its one-time state',
}


async def _status(client, method: str, path: str) -> int:
    url = re.sub(r'\{[^}]+\}', 'x', path)
    body = {} if method in ('POST', 'PUT', 'PATCH') else None
    response = await asyncio.wait_for(
        client.request(method, url, json=body), timeout=5
    )
    return response.status_code


async def test_every_other_route_answers_401(unauthed_client, admin_user):
    routes = {
        (method, route.path_format)
        for route in api_routes(app)
        for method in route.methods
    }
    open_routes = {}
    for method, path in sorted(routes - set(PUBLIC)):
        status = await _status(unauthed_client, method, path)
        if status != 401:
            open_routes[f'{method} {path}'] = status
    assert not open_routes, (
        f'routes that answer a caller with no credential: {open_routes}'
    )
    assert not set(PUBLIC) - routes, 'PUBLIC lists routes that are gone'
