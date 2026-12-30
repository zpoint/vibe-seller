"""The two ads tools, for the four states a store can be in.

What is enabled decides which tools an agent is offered and what each
server route lets through. Which paths a tool reaches is the service's to
decide: the client names the tool the call came through and relays the
answer. The service is the e2e stand-in over real HTTP.
"""

from __future__ import annotations

import uuid

import pytest

from app import (
    ads_client,
    ads_run_workspaces,
    ads_skill,
    ads_stores,
    ads_workspace_state,
    mcp_tool_gates,
)
from app.ai.claude_backend_mcp import task_tool_context
from app.config import DEFAULT_USER_ID
import app.database as _db
from app.models.app_settings import AppSettings
from app.models.store import Store
from app.models.task import Task
from app.task_states import TaskStatus
from app.utils.crypto import encrypt_password
from tests.e2e import fake_ads_service

pytestmark = pytest.mark.workflow

CALL = 'vibe_seller_ads_call'
WORKSPACE = 'vibe_seller_ads_workspace_call'
UPLOAD = 'vibe_seller_ads_upload'

#: (authorized, workspace on) -> the tools offered.
STATES = {
    'nothing': (False, False, set()),
    'ads_api': (True, False, {CALL}),
    'workspace': (False, True, {WORKSPACE, UPLOAD}),
    'both': (True, True, {CALL, WORKSPACE, UPLOAD}),
}


@pytest.fixture(autouse=True)
def skill_home(tmp_path, monkeypatch):
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)


@pytest.fixture
async def service(monkeypatch, override_async_session):
    server = fake_ads_service.serve(port=0)
    monkeypatch.setattr(
        ads_client, 'SERVICE_URL', fake_ads_service.url_of(server)
    )
    async with override_async_session() as db:
        db.add(
            AppSettings(
                key=ads_client.KEY_KEY,
                value=encrypt_password(fake_ads_service.INSTALLATION_KEY),
            )
        )
        await db.commit()
    yield server
    server.shutdown()
    server.server_close()


async def _task_in(state: str, service) -> str:
    """A running task whose store is in *state*, after a store sync."""
    authorized, workspace, _offered = STATES[state]
    mark = fake_ads_service.AUTHORIZED_MARK if authorized else '-'
    name = f'acme{mark}{state}'
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        store = Store(
            id=str(uuid.uuid4()),
            name=name,
            slug=name,
            browser_backend='chrome',
            browser_config='{}',
            platforms='["amazon"]',
            countries='["SA"]',
        )
        db.add(store)
        db.add(
            Task(
                id=task_id,
                store_id=store.id,
                created_by=DEFAULT_USER_ID,
                title='ads',
                status=TaskStatus.RUNNING,
            )
        )
        await ads_workspace_state.set_enabled(db, workspace)
        await db.commit()
        await ads_stores.refresh(db)
    return task_id


async def _post(client, route: str, task_id: str, path: str):
    return await client.post(
        f'/api/ads/{route}', json={'path': path, 'task_id': task_id}
    )


@pytest.mark.parametrize('state', sorted(STATES))
async def test_the_offered_tools_follow_what_is_enabled(service, state):
    task_id = await _task_in(state, service)
    context = await task_tool_context(task_id)
    offered = {
        tool
        for tool in (CALL, WORKSPACE, UPLOAD)
        if mcp_tool_gates.hidden_reason(tool, context) is None
    }
    assert offered == STATES[state][2]


@pytest.mark.parametrize('state', sorted(STATES))
async def test_each_route_lets_through_what_is_enabled(
    admin_client, service, state
):
    authorized, workspace, _offered = STATES[state]
    task_id = await _task_in(state, service)

    api = await _post(admin_client, 'call', task_id, '/facts/rollup')
    if authorized:
        assert api.status_code == 200, api.text
        assert ('/facts/rollup', CALL) in service.tools_used
    else:
        assert api.status_code == 409, api.text
        assert api.json()['detail']['code'] == 'ads_api_unavailable'
        # It never talks the agent out of the tool it does have.
        assert (WORKSPACE in api.json()['detail']['message']) == workspace

    room = await _post(
        admin_client, 'workspace-call', task_id, '/stand-in/rules'
    )
    if workspace:
        assert ('/stand-in/rules', WORKSPACE) in service.tools_used
    else:
        assert room.status_code == 409, room.text
        assert room.json()['detail']['code'] == 'ads_workspace_unavailable'
        assert ('/stand-in/rules', WORKSPACE) not in service.tools_used


async def test_a_call_names_the_tools_its_task_has(admin_client, service):
    """So a refusal of the service never names a tool the task lacks."""
    task_id = await _task_in('both', service)
    await _post(admin_client, 'call', task_id, '/facts/rollup')
    assert service.offered[-1] == ','.join((CALL, WORKSPACE, UPLOAD))

    task_id = await _task_in('workspace', service)
    await _post(admin_client, 'workspace-call', task_id, '/stand-in/rules')
    assert service.offered[-1] == ','.join((WORKSPACE, UPLOAD))


@pytest.mark.parametrize('state', ['ads_api', 'both'])
async def test_a_write_through_the_ads_api_refreshes_the_card(
    admin_client, service, state, monkeypatch
):
    """An approved change is carried out over the Ads API: the open task
    page re-reads its card, while the workspace is on."""
    task_id = await _task_in(state, service)
    heard = []

    async def emit(name, data):
        heard.append((name, data))

    monkeypatch.setattr(ads_run_workspaces.event_bus, 'emit', emit)
    r = await admin_client.post(
        '/api/ads/call',
        json={
            'path': '/e2e/campaign-state',
            'method': 'POST',
            'body': {
                'campaign': fake_ads_service.CAMPAIGN_ID,
                'state': 'paused',
            },
            'task_id': task_id,
        },
    )
    assert r.status_code == 200, r.text
    told = (ads_run_workspaces.CHANGED_EVENT, {'task_id': task_id}) in heard
    assert told == (state == 'both')
