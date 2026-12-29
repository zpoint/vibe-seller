"""E2E (mock CLI): which ads tools an agent sees for what is enabled.

The real server launches a scripted agent that asks the real in-task MCP
server for its tools and calls each one (``[[MOCK_ADS_TOOLS]]``), for the
four states a store can be in: nothing, the Ads API, the ads workspace,
both. The ads service is the stand-in.
"""

from __future__ import annotations

import json
import os
import time

import httpx
import pytest

from tests.e2e import fake_ads_service
from tests.e2e.e2e_helpers import (
    create_store,
    create_task,
    login_client,
    poll_task_status,
)
from tests.e2e.own_server import owned_agent_stack, pick_free_port

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — the ads tool e2e needs the mock CLI',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

CALL = 'vibe_seller_ads_call'
WORKSPACE = 'vibe_seller_ads_workspace_call'
UPLOAD = 'vibe_seller_ads_upload'
HIDDEN = 'is not available in this task'

#: (authorized, workspace on) -> the tools offered.
STATES = {
    'nothing': (False, False, set()),
    'ads_api': (True, False, {CALL}),
    'workspace': (False, True, {WORKSPACE, UPLOAD}),
    'both': (True, True, {CALL, WORKSPACE, UPLOAD}),
}


@pytest.fixture(scope='module')
def stack():
    service = fake_ads_service.serve(port=pick_free_port())
    try:
        with owned_agent_stack(
            env={
                'MOCK_CLI': MOCK_CLI,
                'VIBE_ADS_SERVICE_URL': fake_ads_service.url_of(service),
                'VIBE_SKIP_FRONTEND_BUILD': '1',
            },
        ) as srv:
            yield srv, service
    finally:
        service.shutdown()
        service.server_close()


@pytest.fixture
def api(stack):
    client = httpx.Client(timeout=120, trust_env=False)
    login_client(client, stack[0].base_url)
    yield client
    client.close()


@pytest.mark.parametrize('state', sorted(STATES))
def test_the_agent_sees_only_what_is_enabled(api, stack, state):
    authorized, workspace, offered = STATES[state]
    srv, _service = stack
    mark = fake_ads_service.AUTHORIZED_MARK if authorized else '-'
    store = create_store(api, f'tools{mark}{int(time.time() * 1000)}')
    api.put(
        f'{srv.base_url}/api/ads/workspace', json={'enabled': workspace}
    ).raise_for_status()
    api.post(f'{srv.base_url}/api/ads/stores/sync').raise_for_status()

    task = create_task(
        api,
        '看看广告工具',
        store_id=store['id'],
        description='[[MOCK_ADS_TOOLS]]',
    )
    done = poll_task_status(api, task['id'], {'completed', 'failed'})
    assert done['status'] == 'completed', done
    seen = json.loads(done['result'])

    assert set(seen['offered']) == offered, seen
    for name in (CALL, WORKSPACE, UPLOAD):
        hidden = HIDDEN in seen['answers'][name]
        assert hidden == (name not in offered), (name, seen['answers'][name])
