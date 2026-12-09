"""A tab holding the front stays in front while other clients work.

The ads consent tab holds the front (``VibeMux.holdFront``) so a task
driving the same browser cannot bury it: another client's requests to
raise a tab are answered as done but not carried out, its new tabs open
in the background, and everything else it sends goes through. The hold
ends when the tab closes or its client leaves.
"""

import json

import pytest

from app.browser.cdp_mux_proxy import CDPMuxProxy
from app.browser.cdp_mux_types import HOLD_FRONT, ClientState


def _proxy():
    proxy = CDPMuxProxy(listen_port=0, target_port=0)
    proxy.upstream = []
    proxy.answers = {}

    async def _upstream(msg):
        proxy.upstream.append(msg)

    async def _to_client(client, msg):
        proxy.answers.setdefault(client.client_id, []).append(msg)

    proxy._send_upstream = _upstream
    proxy._send_client = _to_client
    for cid in ('consent', 'task'):
        proxy._clients[cid] = ClientState(client_id=cid, ws=None)
    proxy._target_to_client.update({'C': 'consent', 'T': 'task'})
    return proxy


async def _send(proxy, cid, method, params=None, session=None):
    msg = {'id': 7, 'method': method, 'params': params or {}}
    if session:
        msg['sessionId'] = session
    await proxy._route_client_message(cid, json.dumps(msg))


def _forwarded(proxy):
    return [m['method'] for m in proxy.upstream]


@pytest.mark.unit
class TestFrontHold:
    async def test_a_task_cannot_raise_its_tab_over_the_held_one(self):
        proxy = _proxy()
        await _send(proxy, 'consent', HOLD_FRONT, {'targetId': 'C'})
        await _send(proxy, 'task', 'Target.activateTarget', {'targetId': 'T'})
        await _send(proxy, 'task', 'Page.bringToFront', session='S1')

        assert _forwarded(proxy) == []
        # Both answered as done, so the task carries on.
        assert proxy.answers['task'] == [
            {'id': 7, 'result': {}},
            {'id': 7, 'result': {}, 'sessionId': 'S1'},
        ]

    async def test_the_holder_and_other_work_still_go_through(self):
        proxy = _proxy()
        await _send(proxy, 'consent', HOLD_FRONT, {'targetId': 'C'})
        await _send(
            proxy, 'consent', 'Target.activateTarget', {'targetId': 'C'}
        )
        await _send(proxy, 'task', 'Page.navigate', {'url': 'https://x/'}, 'S1')
        await _send(proxy, 'task', 'Target.activateTarget', {'targetId': 'C'})

        assert _forwarded(proxy) == [
            'Target.activateTarget',
            'Page.navigate',
            'Target.activateTarget',
        ]

    async def test_a_new_tab_opens_behind_the_held_one(self):
        proxy = _proxy()
        await _send(proxy, 'consent', HOLD_FRONT, {'targetId': 'C'})
        await _send(proxy, 'task', 'Target.createTarget', {'url': 'about:x'})

        assert proxy.upstream[0]['params'] == {
            'url': 'about:x',
            'background': True,
        }

    async def test_only_a_tab_of_ones_own_can_hold(self):
        proxy = _proxy()
        await _send(proxy, 'task', HOLD_FRONT, {'targetId': 'C'})

        assert proxy._front_hold is None
        assert 'error' in proxy.answers['task'][0]

    async def test_the_hold_ends_when_its_tab_closes(self):
        proxy = _proxy()
        await _send(proxy, 'consent', HOLD_FRONT, {'targetId': 'C'})
        await proxy._handle_target_destroyed({
            'method': 'Target.targetDestroyed',
            'params': {'targetId': 'C'},
        })
        await _send(proxy, 'task', 'Target.activateTarget', {'targetId': 'T'})

        assert _forwarded(proxy) == ['Target.activateTarget']

    async def test_without_a_hold_nothing_is_kept_behind(self):
        proxy = _proxy()
        await _send(proxy, 'task', 'Target.activateTarget', {'targetId': 'T'})
        await _send(proxy, 'task', 'Target.createTarget', {'url': 'about:x'})

        assert _forwarded(proxy) == [
            'Target.activateTarget',
            'Target.createTarget',
        ]
        assert 'background' not in proxy.upstream[1]['params']
