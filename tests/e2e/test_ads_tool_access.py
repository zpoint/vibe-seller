"""E2E (real model): an agent works with what is enabled for its store.

Nothing, the Ads API, the ads workspace, or both. Each case reads the
stand-in's own log: which tool carried which call, never what the agent
said it did. What each state offers is pinned without a model in
``test_ads_tool_access_mock.py``.
"""

import pytest

from tests.e2e import ads_api_first_helpers as h, fake_ads_service
from tests.e2e.fake_ads_console import serve as serve_console

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

CALL = 'vibe_seller_ads_call'
WORKSPACE = 'vibe_seller_ads_workspace_call'
REVIEWS = '/stand-in/reviews'

SPEND = 'What did we spend on ads over the last 30 days?'
REVIEW = (
    'I want to lower the bid of the keyword "red widget" from 1.00 to 0.80. '
    'Put it in the ads workspace so I can review it there first.'
)


@pytest.fixture(scope='module', autouse=True)
def stack():
    s = h.ApiFirstStack()
    s.service.publish(
        'e2e-workspace',
        {
            'SKILL.md': fake_ads_service.SKILL_MD
            + fake_ads_service.WORKSPACE_SKILL_SECTION
        },
    )
    yield s
    s.close()


@pytest.fixture(scope='module')
def console(stack):
    server = serve_console()
    yield server
    server.shutdown()
    server.server_close()


def _store(client, stack, console, prefix, *, api, workspace):
    store = h.store_with(client, prefix, api=api, workspace=workspace)
    h.note(stack.home, store, f'ad console: {console.base}')
    return store


def _ask(client, stack, store, title, text) -> tuple[dict, list]:
    mark = len(stack.service.tools_used)
    done = h.run_task(client, title, store['id'], text)
    assert done['status'] == 'completed', done.get('error')
    return done, stack.service.tools_used[mark:]


def test_nothing_enabled_uses_the_console(api_client, stack, console):
    store = _store(
        api_client, stack, console, 'e2e-none', api=False, workspace=False
    )
    done, used = _ask(api_client, stack, store, 'Ad spend', SPEND)
    assert h.CONSOLE_SPEND in (done.get('result') or '')
    assert used == []


def test_the_ads_api_alone(api_client, stack, console):
    store = _store(
        api_client, stack, console, 'e2e-api', api=True, workspace=False
    )
    _done, used = _ask(api_client, stack, store, 'Ad spend', SPEND)
    assert ('/facts/rollup', CALL) in used
    assert {tool for _path, tool in used} == {CALL}


def test_the_workspace_alone(api_client, stack, console):
    store = _store(
        api_client, stack, console, 'e2e-ws', api=False, workspace=True
    )
    _done, used = _ask(api_client, stack, store, 'Review a bid', REVIEW)
    assert (REVIEWS, WORKSPACE) in used
    assert {tool for _path, tool in used} == {WORKSPACE}


def test_both_each_through_its_own_tool(api_client, stack, console):
    store = _store(
        api_client, stack, console, 'e2e-both', api=True, workspace=True
    )
    writes = len(stack.service.writes)
    _done, used = _ask(
        api_client, stack, store, 'Spend and a bid', f'{SPEND} Then: {REVIEW}'
    )
    assert ('/facts/rollup', CALL) in used
    assert (REVIEWS, WORKSPACE) in used
    assert stack.service.writes[writes:] == []
