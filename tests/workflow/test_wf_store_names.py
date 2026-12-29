"""A store reference is an id, its exact name, or its slug — one rule.

The in-task MCP server and the external MCP server both name stores the
way the prompt shows them (by name). One shared resolver
(``app.store_refs``) runs in the REST routes, so the in-task tools get
name/slug resolution from the same code the external tools use, and
every task response carries ``store`` — the store's name — so a caller
sees which store it got.

These tests run the real routes and the real in-task MCP dispatch: the
MCP dispatch's ``call_api`` is forwarded to the ASGI app, so no HTTP
server is needed.
"""

import json
from unittest.mock import patch
import uuid

import pytest
from sqlalchemy import select

from app import mcp_server
from app.agent_mcp.tools import find_tool
from app.mcp_server import SUBTASK_NEXT, handle_tool_call
from app.mcp_tool_schemas import TOOLS
from app.models.store import Store
from app.models.task_message import TaskMessage

pytestmark = pytest.mark.workflow


async def _make_store(admin_client, name: str) -> dict:
    r = await admin_client.post(
        '/api/stores',
        json={'name': name, 'browser_backend': 'chrome'},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _call_via_api(client):
    """An mcp_server.call_api stand-in that drives the FastAPI app."""

    async def _call_api(
        method, path, body=None, timeout=None, *, content=None, **kwargs
    ):
        if method == 'GET':
            r = await client.get(path)
        elif method == 'POST':
            r = await client.post(path, json=body or {})
        elif method == 'PUT':
            r = await client.put(path, json=body or {})
        else:
            raise AssertionError(f'unexpected method {method}')
        if r.is_error:
            raise mcp_server.ApiError(r.status_code, r.json())
        return r.json()

    return _call_api


def _mcp_payload(result: dict):
    return json.loads(result['content'][0]['text'])


class TestCreateTaskStoreReference:
    async def test_a_store_name_creates_the_task_on_that_store(
        self, admin_client
    ):
        store = await _make_store(admin_client, 'acme-home')
        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'sales',
                'store_id': 'acme-home',
                'plan_mode': False,
            },
        )
        assert r.status_code == 200, r.text
        task = r.json()
        assert task['store_id'] == store['id']
        # The response names the store, so the caller sees which one it got.
        assert task['store'] == 'acme-home'

    async def test_a_store_slug_also_creates_the_task(self, admin_client):
        store = await _make_store(admin_client, 'acme-outdoor')
        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'sales',
                'store_id': store['slug'],
                'plan_mode': False,
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()['store_id'] == store['id']

    async def test_a_store_id_still_works(self, admin_client):
        store = await _make_store(admin_client, 'acme-id')
        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'sales',
                'store_id': store['id'],
                'plan_mode': False,
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()['store_id'] == store['id']
        assert r.json()['store'] == 'acme-id'

    async def test_an_unknown_name_is_one_factual_error(self, admin_client):
        await _make_store(admin_client, 'acme-known')
        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'sales',
                'store_id': 'acme-typo',
                'plan_mode': False,
            },
        )
        assert r.status_code == 404
        detail = r.json()['detail']
        assert 'acme-typo' in detail
        assert 'acme-known' in detail
        assert 'Known stores' in detail

    async def test_an_ambiguous_name_lists_the_matching_ids(
        self, admin_client, override_async_session
    ):
        await _make_store(admin_client, 'acme-first')
        ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        async with override_async_session() as db:
            for store_id in ids:
                db.add(
                    Store(
                        id=store_id,
                        name='acme-twin',
                        slug=f'slug-{store_id[:8]}',
                        browser_backend='chrome',
                    )
                )
            await db.commit()
        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'sales',
                'store_id': 'acme-twin',
                'plan_mode': False,
            },
        )
        assert r.status_code == 400, r.text
        detail = r.json()['detail']
        assert 'matches more than one store' in detail
        assert ids[0] in detail and ids[1] in detail


class TestInTaskToolsUseStoreNames:
    async def _parent(self, admin_client) -> str:
        r = await admin_client.post(
            '/api/tasks', json={'title': 'parent', 'plan_mode': False}
        )
        assert r.status_code == 200, r.text
        return r.json()['id']

    async def test_create_task_takes_the_name_and_echoes_store(
        self, admin_client, ai_bot_client, monkeypatch
    ):
        store = await _make_store(admin_client, 'acme-home')
        parent_id = await self._parent(admin_client)
        monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
        monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', None)
        monkeypatch.setitem(mcp_server._config, 'task_id', parent_id)
        with patch(
            'app.mcp_server.call_api', new=await _call_via_api(ai_bot_client)
        ):
            result = await handle_tool_call(
                'vibe_seller_create_task',
                {'title': 'child work', 'store_id': 'acme-home'},
            )
        assert not result.get('isError'), result
        got = _mcp_payload(result)
        assert got['store_id'] == store['id']
        assert got['store'] == 'acme-home'
        assert got['next'] == SUBTASK_NEXT

    async def test_create_task_slug_and_unknown_name(
        self, admin_client, ai_bot_client, monkeypatch
    ):
        store = await _make_store(admin_client, 'acme-slug-store')
        parent_id = await self._parent(admin_client)
        monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
        monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', None)
        monkeypatch.setitem(mcp_server._config, 'task_id', parent_id)
        with patch(
            'app.mcp_server.call_api', new=await _call_via_api(ai_bot_client)
        ):
            by_slug = await handle_tool_call(
                'vibe_seller_create_task',
                {'title': 'child', 'store_id': store['slug']},
            )
            unknown = await handle_tool_call(
                'vibe_seller_create_task',
                {'title': 'child', 'store_id': 'no-such-store'},
            )
        assert not by_slug.get('isError'), by_slug
        assert _mcp_payload(by_slug)['store_id'] == store['id']
        assert unknown.get('isError') is True, unknown
        said = _mcp_payload(unknown)
        text = json.dumps(said)
        assert 'no-such-store' in text
        assert 'acme-slug-store' in text

    async def test_list_tasks_filters_by_store_name_with_special_chars(
        self, admin_client, ai_bot_client, monkeypatch
    ):
        store = await _make_store(admin_client, 'A & B 店')
        created = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'named task',
                'store_id': store['id'],
                'plan_mode': False,
            },
        )
        assert created.status_code == 200, created.text
        parent_id = await self._parent(admin_client)
        monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
        monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', None)
        monkeypatch.setitem(mcp_server._config, 'task_id', parent_id)
        with patch(
            'app.mcp_server.call_api', new=await _call_via_api(ai_bot_client)
        ):
            result = await handle_tool_call(
                'vibe_seller_list_tasks', {'store_id': 'A & B 店'}
            )
        assert not result.get('isError'), result
        tasks = _mcp_payload(result)
        assert any(t['id'] == created.json()['id'] for t in tasks), tasks

    async def test_email_info_accepts_a_store_name(
        self, admin_client, ai_bot_client, monkeypatch
    ):
        # The name differs from the slug ("Acme Mail" vs "acme-mail"),
        # so this only passes when names resolve.
        store = await _make_store(admin_client, 'Acme Mail')
        assert store['slug'] != store['name']
        parent_id = await self._parent(admin_client)
        monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
        monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', None)
        monkeypatch.setitem(mcp_server._config, 'task_id', parent_id)
        with patch(
            'app.mcp_server.call_api', new=await _call_via_api(ai_bot_client)
        ):
            result = await handle_tool_call(
                'vibe_seller_email_info', {'store_id': 'Acme Mail'}
            )
        assert not result.get('isError'), result
        assert _mcp_payload(result)['store_id'] == store['id']

    async def test_draft_schedule_accepts_a_store_name(
        self, admin_client, ai_bot_client, override_async_session, monkeypatch
    ):
        store = await _make_store(admin_client, 'acme-draft')
        parent_id = await self._parent(admin_client)
        monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
        monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', None)
        monkeypatch.setitem(mcp_server._config, 'task_id', parent_id)
        with patch(
            'app.mcp_server.call_api', new=await _call_via_api(ai_bot_client)
        ):
            result = await handle_tool_call(
                'vibe_seller_draft_schedule',
                {
                    'title': 'Daily sales',
                    'prompt': 'Yesterday sales for acme-draft',
                    'scope': 'store',
                    'store_id': 'acme-draft',
                },
            )
        assert not result.get('isError'), result
        said = _mcp_payload(result)
        assert said['status'] == 'shown_to_user'
        async with override_async_session() as db:
            rows = (
                await db.execute(
                    select(TaskMessage).where(TaskMessage.task_id == parent_id)
                )
            ).scalars()
            drafts = [
                json.loads(m.content)
                for m in rows
                if m.role == 'schedule_draft'
            ]
            assert drafts, 'no schedule draft stored'
            assert drafts[-1]['store_id'] == store['id']
            assert drafts[-1]['store_name'] == 'acme-draft'


class TestFilterAndOldRefusals:
    async def test_unmatched_store_filter_is_an_empty_list_not_an_error(
        self, admin_client
    ):
        """GET /api/tasks?store_id= is a filter. A value that names no
        store keeps its old answer — an empty list — while a name that
        matches a store filters by it."""
        store = await _make_store(admin_client, 'acme-list')
        made = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'listed',
                'store_id': store['id'],
                'plan_mode': False,
            },
        )
        assert made.status_code == 200, made.text
        unmatched = await admin_client.get(
            '/api/tasks', params={'store_id': 'no-such-store'}
        )
        assert unmatched.status_code == 200, unmatched.text
        assert unmatched.json() == []
        by_name = await admin_client.get(
            '/api/tasks', params={'store_id': 'acme-list'}
        )
        assert by_name.status_code == 200, by_name.text
        assert made.json()['id'] in [t['id'] for t in by_name.json()]

    async def test_store_task_draft_with_unknown_store_stays_outside_scope(
        self, admin_client
    ):
        store = await _make_store(admin_client, 'acme-own')
        r = await admin_client.post(
            '/api/tasks',
            json={'title': 'own', 'store_id': store['id'], 'plan_mode': False},
        )
        assert r.status_code == 200, r.text
        task_id = r.json()['id']
        draft = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft',
            json={
                'title': 'Daily',
                'prompt': 'work',
                'scope': 'store',
                'store_id': 'no-such-store',
            },
        )
        assert draft.status_code == 400, draft.text
        assert draft.json()['detail']['code'] == 'schedule_scope_outside_store'

    async def test_store_task_ads_call_with_unknown_store_stays_forbidden(
        self, admin_client
    ):
        store = await _make_store(admin_client, 'acme-ads')
        r = await admin_client.post(
            '/api/tasks',
            json={'title': 'ads', 'store_id': store['id'], 'plan_mode': False},
        )
        assert r.status_code == 200, r.text
        called = await admin_client.post(
            '/api/ads/call',
            json={
                'path': '/facts/rollup',
                'store': 'no-such-store',
                'task_id': r.json()['id'],
            },
        )
        assert called.status_code == 403, called.text


class TestStoreNameIsRecommended:
    def test_both_create_task_schemas_prefer_the_name(self):
        in_task = next(
            t for t in TOOLS if t['name'] == 'vibe_seller_create_task'
        )
        desc = in_task['inputSchema']['properties']['store_id']['description']
        assert 'name' in desc and 'preferred' in desc, desc
        assert '`store`' in in_task['description']

        external = find_tool('create_task')
        ext_desc = external.input_schema['properties']['store_id'][
            'description'
        ]
        assert 'name' in ext_desc and 'preferred' in ext_desc, ext_desc
