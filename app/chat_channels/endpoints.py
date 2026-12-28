"""Where an adapter connects, and how it fetches a file from there.

Every platform's servers can be replaced by a local stand-in with
``VIBE_<PLATFORM>_API_URL``, honoured only in demo mode (test and demo
servers); a normal install never reads it.
"""

import asyncio
import os
from urllib.parse import urlsplit
import urllib.request

from app import config, system_proxy

_LOOPBACK = frozenset({'127.0.0.1', 'localhost', '::1'})
_TIMEOUT = 60


def api_url(platform: str, default: str) -> str:
    """The base URL adapter *platform* talks to."""
    if config.DEMO_MODE:
        override = os.environ.get(f'VIBE_{platform.upper()}_API_URL')
        if override:
            return override.rstrip('/')
    return default


def is_loopback(url: str) -> bool:
    return urlsplit(url).hostname in _LOOPBACK


async def ws_proxy(url: str) -> str | bool | None:
    """The ``proxy=`` argument for ``websockets.connect(url)``."""
    if is_loopback(url):
        return None
    probe = 'https://' + url.split('://', 1)[1]
    decision = await asyncio.to_thread(
        system_proxy.decide_download_env, (probe,)
    )
    if decision.client_proxies is None:
        return True  # websockets' own reading of the env
    return decision.client_proxies.get('https')


def _fetch(
    url: str, headers: dict[str, str], max_bytes: int
) -> tuple[bytes, dict[str, str]]:
    request = urllib.request.Request(url, headers=headers)
    if is_loopback(url):
        # bare-client-ok: a local stand-in, reached directly
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        response = opener.open(request, timeout=_TIMEOUT)
    else:
        response = system_proxy.urlopen(request, timeout=_TIMEOUT)
    with response:
        data = response.read(max_bytes + 1)
        found = {k.lower(): v for k, v in response.headers.items()}
    if len(data) > max_bytes:
        raise ValueError(f'file is larger than {max_bytes} bytes')
    return data, found


async def fetch(
    url: str, *, max_bytes: int, headers: dict[str, str] | None = None
) -> tuple[bytes, dict[str, str]]:
    """GET *url* over the decided network path: (body, headers).

    Header names are lower-cased. Raises ``ValueError`` past
    *max_bytes*.
    """
    if urlsplit(url).scheme not in ('http', 'https'):
        raise ValueError('not an http(s) URL')
    return await asyncio.to_thread(_fetch, url, headers or {}, max_bytes)
