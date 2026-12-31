"""飞跨's real-vendor contract fixture (recorded live shapes).

Recorded from the Windows client 7.2.17, placeholdered. A signed-out
Windows client answers 200 with EMPTY lists everywhere, so the
logged-out fixture serves both lists empty. The Mac shapes and the
sign-in flow stay in ``test_feikua.py``.
"""

from app.browser.adapters.feikua import FeikuaClient
from tests.unit.test_browser.local_api_fixture import (
    ContractFixture,
    NoPaidGate,
)

_PREFIX = '/api/external/webdriver'


def _ok(data: dict) -> tuple[int, dict]:
    return 200, {'code': 0, 'data': data, 'msg': 'success'}


_STORES = _ok({
    'stores': [
        {
            'shop_id': 'f0000000001',
            'shop_name': 'demo-store-one',
            'status': 'idle',
        },
        {
            'shop_id': 'f0000000002',
            'shop_name': 'demo-store-two',
            'status': 'idle',
        },
    ]
})
_ACCOUNTS = _ok({
    'current_account_id': '0' * 32,
    'accounts': [
        {
            'account_id': '0' * 32,
            'username': 'demo-team',
            'sub_name': 'demo-user',
            'selected': True,
        }
    ],
})


async def _start(request):
    body = await request.json()
    return _ok({
        'shop_id': body['shop_id'],
        'pid': 1234,
        'debugger_port': 54400,
        'core_version': '150.10.4.7',
    })


CONTRACT = ContractFixture(
    client_cls=FeikuaClient,
    routes={
        ('GET', f'{_PREFIX}/stores'): _STORES,
        ('GET', f'{_PREFIX}/accounts'): _ACCOUNTS,
        ('POST', f'{_PREFIX}/stores/start'): _start,
        ('POST', f'{_PREFIX}/stores/stop'): _ok({'shop_id': 'f0000000001'}),
    },
    expected_refs=['demo-store-one', 'demo-store-two'],
    expected_cdp_port=54400,
    logged_out_routes={
        ('GET', f'{_PREFIX}/stores'): _ok({'stores': []}),
        ('GET', f'{_PREFIX}/accounts'): _ok({
            'current_account_id': '',
            'accounts': [],
        }),
    },
    paid_gate_routes=NoPaidGate(reason='the API has no plan gate'),
    unknown_ref_routes={
        ('GET', f'{_PREFIX}/stores'): _STORES,
        ('GET', f'{_PREFIX}/accounts'): _ACCOUNTS,
    },
)
