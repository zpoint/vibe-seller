"""HubStudio's real-vendor contract fixture (recorded live shapes).

Every payload is a recorded live response from the probe (client
3.61.2, 2026-11-30), placeholdered (``demo-store-*``, ``100000000001``,
ports from the documentation ranges). Shapes worth noting:

- the envelope's ``code`` is an INT for business codes (``-1``, ``26``)
  and a STRING for the E-family (``"E010009"``) — both appear here;
- ``containerCode`` is an INT in list rows and a STRING in start
  bodies (both recorded verbatim);
- the paid gate is the free-plan answer recorded live (``code:26``)
  and maps to ``PlanRequired`` (a plan gate, not a settings switch —
  the suite's paid-gate test accepts both taxonomy codes);
- HubStudio-only behaviour (log-based port discovery, auto-login,
  env_was_open, the launcher) stays in ``test_hubstudio.py``.
"""

from app.browser.adapters.hubstudio import HubStudioClient
from tests.unit.test_browser.local_api_fixture import ContractFixture

_ROWS = [
    {
        'containerCode': 100000000001,
        'serialNumber': 1,
        'containerName': 'demo-store-one',
        'tagName': None,
        'tagCode': None,
        'labels': [],
        'remark': None,
        'proxyTypeName': '不使用代理',
        'proxyHost': None,
        'proxyPort': None,
        'proxyAccount': None,
        'proxyPassword': '',
        'asDynamicType': 0,
        'lastUsedIp': '203.0.113.10',
        'lastCountry': 'United States',
        'lastRegion': 'California',
        'lastCity': 'Los Angeles',
        'referenceCountryName': None,
        'referenceCountryCode': None,
        'referenceRegionCode': None,
        'referenceCity': None,
        'referenceIp': '',
        'openTime': '2026-11-30 14:51:21',
        'allOpenTime': '11-30 14:51:20',
        'createTime': '2026-11-30 14:51:19',
        'coreVersion': 154,
        'accounts': [
            {
                'platformName': 'Facebook',
                'name': 'demo-account',
                'accountName': 'demo-account',
            }
        ],
        'ipDatabaseChannel': 1,
        'ipProtocolType': 1,
        'refreshUrl': None,
        'ua': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/153.0.8010.47 Safari/537.36',
    },
    {
        'containerCode': 100000000002,
        'serialNumber': 2,
        'containerName': 'demo-store-two',
        'tagName': None,
        'tagCode': None,
        'labels': [],
        'remark': None,
        'proxyTypeName': 'Socks5',
        'proxyHost': 'p.example.com',
        'proxyPort': 5001,
        'proxyAccount': 'demo',
        'proxyPassword': 'demo',
        'asDynamicType': 0,
        'lastUsedIp': '203.0.113.11',
        'lastCountry': 'United Kingdom',
        'lastRegion': 'England',
        'lastCity': 'London',
        'referenceCountryName': None,
        'referenceCountryCode': None,
        'referenceRegionCode': None,
        'referenceCity': None,
        'referenceIp': '',
        'openTime': None,
        'allOpenTime': None,
        'createTime': '2026-11-29 10:00:00',
        'coreVersion': 154,
        'accounts': None,
        'ipDatabaseChannel': 1,
        'ipProtocolType': 1,
        'refreshUrl': None,
        'ua': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/153.0.8010.47 Safari/537.36',
    },
]


async def _list(request):
    body = await request.json()
    current = int(body['current'])
    size = int(body['size'])
    rows = _ROWS[(current - 1) * size : current * size]
    return 200, {
        'code': 0,
        'msg': 'Success',
        'requestId': '00000000-0000-0000-0000-000000000001',
        'timestamp': 1796022148194,
        'data': {'list': rows, 'total': len(_ROWS)},
    }


def _start_payload(code: str) -> dict:
    """The recorded start body for one env (debuggingPort is a str)."""
    return {
        'code': 0,
        'msg': 'Success',
        'requestId': '00000000-0000-0000-0000-000000000002',
        'data': {
            'action': 'startBrowserByCode',
            'backgroundPluginId': 'demo0000000000000000000000000000',
            'browserID': 1000000001,
            'browserPath': (
                'C:\\Users\\demo\\AppData\\Local\\env-kit\\Core\\'
                'chrome_64_154_demo\\hubstudio'
            ),
            'containerCode': code,
            'containerId': 1000000001,
            'debuggingPort': '54399',
            'downloadPath': 'C:\\Users\\demo\\Desktop\\Hubstudio\\demo',
            'duplicate': 1234,
            'err': '成功(Success)',
            'ip': '203.0.113.10',
            'isDynamicIp': False,
            'launcherPage': 'about:blank',
            'proxyType': 'local',
            'runMode': 2,
            'webdriver': (
                'C:\\Users\\demo\\AppData\\Local\\env-kit\\Core\\'
                'chrome_64_154_demo\\webdriver.exe'
            ),
            'statusCode': '0',
        },
    }


async def _start(request):
    body = await request.json()
    return 200, _start_payload(str(body['containerCode']))


async def _stop(request):
    return 200, {
        'code': 0,
        'msg': 'Success',
        'data': {
            'statusCode': '0',
            'err': '成功(Success)',
            'action': 'stopBrowserByCode',
        },
    }


CONTRACT = ContractFixture(
    client_cls=HubStudioClient,
    routes={
        ('POST', '/api/v1/env/list'): _list,
        ('POST', '/api/v1/browser/start'): _start,
        ('POST', '/api/v1/browser/stop'): _stop,
    },
    expected_refs=['demo-store-one', 'demo-store-two'],
    expected_cdp_port=54399,
    auth_env={},
    logged_out_routes={
        # The session-expired body, recorded verbatim (code is a str).
        ('POST', '/api/v1/env/list'): (
            200,
            {'code': 'E010009', 'msg': '登录已过期，请重新登录'},
        ),
    },
    paid_gate_routes={
        # The free-plan body, recorded verbatim on a free-plan team.
        ('POST', '/api/v1/env/list'): (
            200,
            {
                'code': 26,
                'msg': '团队当前套餐为免费版，无法使用API，请前往客户端升级套餐',
                'data': None,
            },
        ),
    },
    unknown_ref_routes={
        # The not-found body, recorded verbatim for an unknown code.
        ('POST', '/api/v1/browser/start'): (
            200,
            {
                'code': -1,
                'msg': '未找到环境信息，请检查环境ID是否正确',
                'data': {
                    'errMessage': '未找到环境信息，请检查环境ID是否正确',
                    'statusCode': '-1',
                    'err': '未找到环境信息，请检查环境ID是否正确',
                    'action': 'startBrowserByCode',
                },
            },
        ),
    },
)
