"""站斧 (Zhanfu)'s real-vendor contract fixture (recorded live shapes).

Every payload is a recorded live response from the probe (client
5.3.19, 2026-12-10), placeholdered (``demo-store-*``, ``p0000001``,
``203.0.113.10``). Shapes worth noting:

- every action POSTs to ``/`` with the action envelope — one route
  dispatches on ``body['action']`` (``args`` is a JSON STRING and
  ``browserId`` a top-level STRING; types are strict);
- ``ret:200`` covers business failures — ``returnObj.success`` is the
  verdict, and OpenBrowser answers ``true`` even for a bogus id (the
  webdriver poll decides), so the unknown-ref shape lives on
  GetBrowserWebDriver (``success:false 超时未获取到``), exactly as
  recorded live for a bogus id;
- the logged-out list is ``success:true`` with ``data: None`` (vs
  ``total: 0`` for a member account authorised for no store);
- no plan gate was observed live (a plain member account lists and
  opens) — declared NO_PAID_GATE;
- 站斧-only behaviour (Http.ini port discovery, the launch/recovery
  round, env_was_open's process check, after_open, close
  verification) stays in ``test_zhanfu.py``.
"""

import json

from app.browser.adapters.zhanfu import ZhanfuClient
from tests.unit.test_browser.local_api_fixture import (
    NO_PAID_GATE,
    ContractFixture,
)

_ROWS = [
    {
        'mall_id': 1000001,
        'mall_name': 'demo-store-one',
        'platform_name': '自定义平台',
        'ip_address': '203.0.113.10',
        'mall_account': '',
        'remark': '',
        'created_at': '2026-12-10 11:00:48',
        'updated_at': '2026-12-10 11:30:54',
    },
    {
        'mall_id': 1000002,
        'mall_name': 'demo-store-two',
        'platform_name': '亚马逊后台-美国',
        'ip_address': '203.0.113.11',
        'mall_account': '',
        'remark': '',
        'created_at': '2026-12-10 11:00:48',
        'updated_at': '2026-12-10 11:30:54',
    },
]


def _list_body(request_body: dict) -> dict:
    args = request_body.get('args') or '{}'
    parsed = json.loads(args) if isinstance(args, str) else args
    page = int(parsed.get('page', 1))
    limit = int(parsed.get('limit', 100))
    rows = _ROWS[(page - 1) * limit : page * limit]
    return {
        'action': 'GetBrowserList',
        'ret': 200,
        'returnObj': {
            'success': True,
            'data': {
                'total': len(_ROWS),
                'page_count': 1,
                'mall_list': rows,
            },
            'msg': '',
        },
        'module': 'WebDriverModule',
    }


async def _happy(request):
    """One route for every action (the envelope dispatches on it)."""
    body = await request.json()
    action = body.get('action')
    if action == 'GetBrowserList':
        return 200, _list_body(body)
    if action == 'OpenBrowser':
        # Recorded live: returnObj is a bare true, even for a bogus id.
        return 200, {
            'action': 'OpenBrowser',
            'ret': 200,
            'returnObj': True,
            'module': 'WebDriverModule',
        }
    if action == 'GetBrowserWebDriver':
        # Recorded live for an open store (the kernel's CDP port).
        return 200, {
            'action': 'GetBrowserWebDriver',
            'ret': 200,
            'returnObj': {
                'success': True,
                'msg': '',
                'WebDriverPort': 54301,
                'MainHandle': '4393688',
                'KernalNumber': 137,
            },
            'module': 'WebDriverModule',
        }
    if action == 'CloseBrowser':
        # Recorded live: no returnObj at all.
        return 200, {
            'action': 'CloseBrowser',
            'ret': 200,
            'module': 'WebDriverModule',
        }
    return 400, {'action': action, 'ret': 400, 'module': 'WebDriverModule'}


async def _logged_out(request):
    body = await request.json()
    if body.get('action') == 'GetBrowserList':
        # Recorded live: success:true with data NULL.
        return 200, {
            'action': 'GetBrowserList',
            'ret': 200,
            'returnObj': {'success': True, 'data': None, 'msg': ''},
            'module': 'WebDriverModule',
        }
    return await _happy(request)


async def _unknown_ref(request):
    body = await request.json()
    action = body.get('action')
    if action == 'OpenBrowser':
        # Recorded live for a bogus id too: a bare true.
        return 200, {
            'action': 'OpenBrowser',
            'ret': 200,
            'returnObj': True,
            'module': 'WebDriverModule',
        }
    if action == 'GetBrowserWebDriver':
        # Recorded live for a bogus id: waits ~30 s server-side, then
        # this exact shape — the not-found signal of this vendor.
        return 200, {
            'action': 'GetBrowserWebDriver',
            'ret': 200,
            'returnObj': {'success': False, 'msg': '超时未获取到'},
            'module': 'WebDriverModule',
        }
    return await _happy(request)


CONTRACT = ContractFixture(
    client_cls=ZhanfuClient,
    routes={('POST', '/'): _happy},
    expected_refs=['demo-store-one', 'demo-store-two'],
    expected_cdp_port=54301,
    auth_env={},
    logged_out_routes={('POST', '/'): _logged_out},
    # No plan/API gate was observed live (client 5.3.19: the HTTP API
    # is on by default; a plain member account lists and opens).
    paid_gate_routes=NO_PAID_GATE,
    unknown_ref_routes={('POST', '/'): _unknown_ref},
)
