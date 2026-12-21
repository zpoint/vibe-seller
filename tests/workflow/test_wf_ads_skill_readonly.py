"""Workflow: the ads skill is read-only through every workspace route.

The skill the ads service delivers is managed like a built-in: the
skill edit route, save, delete and the generic workspace file tools
all refuse it naming its correction file, while a user-created skill
in the same workspace stays editable.
"""

import json

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from app.auth import create_token
from app.main import app
from app.workspace.manager import WorkspaceManager

pytestmark = pytest.mark.workflow

ADS_MD = (
    '---\nname: amazon-ads-api\ndescription: ads api\n---\n'
    '# Ads API\n\nRead targets first.\n'
)
USER_MD = (
    '---\nname: my-export\ndescription: export\n---\n'
    '# Export\n\nWait 5 s for the file.\n'
)
CORRECTION = 'knowledge/skills/amazon-ads-api.md'


@pytest.fixture
def real_workspace(monkeypatch, tmp_path):
    """The REAL workspace manager on a tmp root with the ads skill."""
    root = tmp_path / 'ws'
    skills = root / '.claude' / 'skills'
    (skills / 'amazon-ads-api').mkdir(parents=True)
    (skills / 'amazon-ads-api' / 'SKILL.md').write_text(
        ADS_MD, encoding='utf-8'
    )
    (skills / '.sync_meta.json').write_text(
        json.dumps({'synced_skills': []}), encoding='utf-8'
    )
    (root / '.git').mkdir()
    manager = WorkspaceManager(root)
    monkeypatch.setattr('app.routers.workspace.workspace_manager', manager)
    monkeypatch.setattr(
        'app.agent_mcp.tools_workspace.workspace_manager', manager
    )
    return manager


@pytest_asyncio.fixture
async def client(
    override_async_session,
    admin_user,
    install_fake_agent,
    mock_browser_wf,
    mock_knowledge_sync,
    mock_skills_sync,
    real_workspace,
    isolated_profiles,
    fast_polling,
):
    token = create_token(admin_user.id, 'admin')
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url='http://test'
    ) as client:
        client.cookies.set('auth_token', token)
        yield client


async def test_edit_route_refuses_the_ads_skill(client, real_workspace):
    skill_md = real_workspace.root / '.claude/skills/amazon-ads-api/SKILL.md'
    before = skill_md.read_bytes()
    r = await client.post(
        '/api/workspace/skills/amazon-ads-api/edit',
        json={
            'path': 'SKILL.md',
            'old_text': 'Read targets first.',
            'new_text': 'Read campaigns first.',
        },
    )
    assert r.status_code == 400, r.text
    detail = r.json()['detail']
    assert CORRECTION in detail
    assert 'read-only' in detail
    assert skill_md.read_bytes() == before


async def test_save_and_delete_routes_refuse_the_ads_skill(
    client, real_workspace
):
    skill_md = real_workspace.root / '.claude/skills/amazon-ads-api/SKILL.md'
    before = skill_md.read_bytes()
    r = await client.put(
        '/api/workspace/skills/amazon-ads-api',
        json={'skill_md': ADS_MD + '\npatched\n'},
    )
    assert r.status_code == 400, r.text
    assert CORRECTION in r.json()['detail']
    r = await client.delete('/api/workspace/skills/amazon-ads-api')
    assert r.status_code == 400, r.text
    assert CORRECTION in r.json()['detail']
    assert skill_md.read_bytes() == before


async def test_workspace_file_route_refuses_the_ads_skill(
    client, real_workspace
):
    skill_md = real_workspace.root / '.claude/skills/amazon-ads-api/SKILL.md'
    before = skill_md.read_bytes()
    r = await client.put(
        '/api/workspace/file',
        params={'path': '.claude/skills/amazon-ads-api/SKILL.md'},
        json={'content': 'overwritten\n'},
    )
    assert r.status_code == 400, r.text
    assert CORRECTION in r.json()['detail']
    r = await client.delete(
        '/api/workspace/file',
        params={'path': '.claude/skills/amazon-ads-api/SKILL.md'},
    )
    assert r.status_code == 400, r.text
    assert skill_md.read_bytes() == before


async def test_a_user_skill_stays_editable_through_the_routes(
    client, real_workspace
):
    r = await client.put(
        '/api/workspace/skills/my-export', json={'skill_md': USER_MD}
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        '/api/workspace/skills/my-export/edit',
        json={
            'path': 'SKILL.md',
            'old_text': 'Wait 5 s',
            'new_text': 'Wait 20 s',
        },
    )
    assert r.status_code == 200, r.text
    md = real_workspace.root / '.claude/skills/my-export/SKILL.md'
    assert 'Wait 20 s' in md.read_text(encoding='utf-8')
