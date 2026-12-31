"""A vendor's kernel that stops drawing a minimised window.

A screenshot of such a page never returns. A vendor that declares
``draw_while_hidden`` has every page an agent attaches to kept drawing
BEFORE the agent hears of its session; nobody else's browser is sent
anything.
"""

import json

import pytest

from app.browser.cdp_mux_proxy import CDPMuxProxy
from app.browser.cdp_mux_types import ClientState

pytestmark = pytest.mark.unit

_METHOD = 'Page.startScreencast'


def _proxy(**kwargs):
    proxy = CDPMuxProxy(listen_port=0, target_port=0, **kwargs)
    proxy.log = []

    async def _upstream(msg):
        proxy.log.append(('browser', msg))

    async def _to_client(client, msg):
        proxy.log.append(('client', msg))

    proxy._send_upstream = _upstream
    proxy._send_client = _to_client
    proxy._clients['task'] = ClientState(client_id='task', ws=None)
    return proxy


def _attached(kind='page'):
    return {
        'method': 'Target.attachedToTarget',
        'params': {
            'sessionId': 'S1',
            'targetInfo': {'targetId': 'T', 'type': kind},
        },
    }


def _kept_drawing(proxy):
    return [
        m['sessionId']
        for to, m in proxy.log
        if to == 'browser' and m['method'] == _METHOD
    ]


async def _attach(proxy):
    """attachToTarget, asked by the client and answered by the browser."""
    await proxy._route_client_message(
        'task',
        json.dumps({
            'id': 7,
            'method': 'Target.attachToTarget',
            'params': {'targetId': 'T', 'flatten': True},
        }),
    )
    gid = proxy.log[-1][1]['id']
    await proxy._route_response({'id': gid, 'result': {'sessionId': 'S1'}})


async def test_an_attached_page_keeps_drawing_before_the_client_knows():
    proxy = _proxy(draw_while_hidden=True)
    await _attach(proxy)
    assert _kept_drawing(proxy) == ['S1']
    kinds = [(to, m.get('method')) for to, m in proxy.log]
    assert kinds.index(('browser', _METHOD)) < kinds.index(('client', None))


async def test_an_auto_attached_page_keeps_drawing():
    proxy = _proxy(draw_while_hidden=True)
    proxy._target_to_client['T'] = 'task'
    await proxy._handle_attached_to_target(_attached())
    assert _kept_drawing(proxy) == ['S1']
    assert proxy.log[-1][0] == 'client'


async def test_a_worker_is_left_alone():
    proxy = _proxy(draw_while_hidden=True)
    proxy._target_to_client['T'] = 'task'
    await proxy._handle_attached_to_target(_attached('service_worker'))
    assert _kept_drawing(proxy) == []


async def test_by_default_nothing_is_sent():
    proxy = _proxy()
    await _attach(proxy)
    proxy._target_to_client['T'] = 'task'
    await proxy._handle_attached_to_target(_attached())
    assert _kept_drawing(proxy) == []
