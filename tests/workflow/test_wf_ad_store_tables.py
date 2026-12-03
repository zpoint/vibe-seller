"""The store ad tables, end to end through the API.

The journey the offline redesign pinned: an audit writes this run's
tables in its task dir and calls the sync route; an execution appends
its log and syncs; the next audit's cooldown reads the change from
the store CHANGE_LOG the sync wrote; and nothing but the three
server-written tables may appear under ``store-data/<slug>/ads/``.
"""

import asyncio
from datetime import UTC, datetime

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from app.ai.stop_gates import ad_changes, ad_coverage
from app.ai.stop_gates.ad_tables import (
    read_change_log,
    read_store_targets,
    store_ads_dir,
)
from app.auth import create_token
from app.main import app
import app.routers.tasks as tasks_router
from tests.unit.ad_fixtures import AdTask, change
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow


@pytest.fixture(autouse=True)
def _ad_skill_loaded(monkeypatch):
    """The session loaded an ad skill: its two gates apply."""
    monkeypatch.setattr(
        tasks_router,
        'resolve_skill_gates',
        lambda *_a: [('ad_changes', ad_changes), ('ad_coverage', ad_coverage)],
    )


async def _running(client, install_fake_agent, monkeypatch, name, store=None):
    install_fake_agent.default_scenario = FakeAgentScenario(
        result='narration', gate=asyncio.Event()
    )
    if store is None:
        r = await client.post('/api/stores', json={'name': name})
        store = (r.json()['id'], r.json()['slug'])
    store_id, slug = store
    r = await client.post(
        '/api/tasks', json={'title': 'ads', 'store_id': store_id}
    )
    task_id = r.json()['id']
    for _ in range(200):
        data = (await client.get(f'/api/tasks/{task_id}')).json()
        if data['status'] == 'running':
            break
        await asyncio.sleep(0.02)
    task = AdTask(task_id, monkeypatch)
    # The REAL slug: the sync route resolves it from the task's store,
    # and the gates must read the tables it lands in.
    monkeypatch.setattr(ad_changes, 'store_slug_for', lambda _t: slug)
    task.slug = slug
    task.store_id = store_id
    return task


async def _sync(admin_client, task):
    return await admin_client.post(f'/api/tasks/{task.id}/ad-tables/sync')


def _drill_rows(bid='1.00', **kw):
    row = {
        'ad_group': 'g1',
        'target': 'widget',
        'match_type': 'exact',
        'state': 'enabled',
        'bid': bid,
        'currency': 'SAR',
        'clicks': '10',
        'spend': '8.00',
        'orders': '2',
        'sales': '40.00',
        'acos': '20',
        'roas': '5',
    }
    row.update({k: str(v) for k, v in kw.items()})
    return row


def _term_rows():
    return [
        {
            'ad_group': 'g1',
            'search_term': 'widget buy',
            'source_target': 'widget',
            'match_type': 'exact',
            'currency': 'SAR',
            'clicks': '10',
            'spend': '8.00',
            'orders': '2',
            'sales': '40.00',
            'roas': '5.0',
        }
    ]


def _campaign_row(cid='A1234567'):
    return {
        'platform': 'amazon',
        'country': 'SA',
        'campaign_id': cid,
        'name': f'camp {cid}',
        'type': 'sp',
        'state': 'enabled',
        'currency': 'SAR',
        'window_start': '2026-11-25',
        'window_end': '2026-12-01',
        'spend': '8.00',
        'clicks': '10',
        'orders': '2',
        'sales': '40.00',
        'drill_status': 'drilled',
        'note': '',
    }


async def test_an_audit_sync_lands_exactly_three_store_tables(
    admin_client, install_fake_agent, monkeypatch
):
    task = await _running(admin_client, install_fake_agent, monkeypatch, 'T1')
    task.campaigns([_campaign_row()])
    task.drill('A1234567', [_drill_rows()], _term_rows())
    r = await _sync(admin_client, task)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['campaigns_replaced'] == 1, body
    assert body['problems'] == [], body
    assert sorted(p.name for p in store_ads_dir(task.slug).iterdir()) == [
        'CHANGE_LOG.tsv',
        'SEARCH_TERMS.tsv',
        'TARGETS.tsv',
    ]
    rows = read_store_targets(task.slug).rows
    assert len(rows) == 1
    assert rows[0]['window_start'] == '2026-11-25'
    assert rows[0]['window_end'] == '2026-12-01'
    assert rows[0]['task_id'] == task.id
    assert rows[0]['read_at']


async def test_a_partial_rerun_replaces_only_its_campaigns(
    admin_client, install_fake_agent, monkeypatch
):
    first = await _running(admin_client, install_fake_agent, monkeypatch, 'T2')
    first.campaigns([_campaign_row(), _campaign_row('A7654321')])
    first.drill('A1234567', [_drill_rows()], _term_rows())
    first.drill('A7654321', [_drill_rows(target='gadget')], [])
    await _sync(admin_client, first)
    second = await _running(
        admin_client,
        install_fake_agent,
        monkeypatch,
        'T2b',
        store=(first.store_id, first.slug),
    )
    second.campaigns([_campaign_row()])
    second.drill('A1234567', [_drill_rows(bid='2.00')], _term_rows())
    r = await _sync(admin_client, second)
    assert r.status_code == 200 and r.json()['problems'] == []
    rows = {r_['campaign_id']: r_ for r_ in read_store_targets(first.slug).rows}
    assert rows['A1234567']['bid'] == '2.00'
    assert rows['A1234567']['task_id'] == second.id
    assert rows['A7654321']['bid'] == '1.00'
    assert rows['A7654321']['task_id'] == first.id


async def test_an_execution_appends_updates_and_sets_the_cooldown(
    admin_client, install_fake_agent, monkeypatch
):
    task = await _running(admin_client, install_fake_agent, monkeypatch, 'T3')
    task.campaigns([_campaign_row()])
    task.drill('A1234567', [_drill_rows()], _term_rows())
    await _sync(admin_client, task)

    # The user approved; execution applies and syncs.
    task.changes([change(target_bid='0.90', action='lower')])
    r = await admin_client.post(
        f'/api/tasks/{task.id}/ad-declaration', json={'kind': 'audit'}
    )
    assert r.status_code == 200, r.text
    await admin_client.post(
        f'/api/tasks/{task.id}/messages', json={'content': 'go ahead'}
    )
    r = await admin_client.post(
        f'/api/tasks/{task.id}/ad-declaration', json={'kind': 'execute'}
    )
    assert r.status_code == 200, r.text
    task.execution([
        {
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'target': 'widget',
            'match_type': 'exact',
            'action': 'lower',
            'from_bid': '1.00',
            'to_bid': '0.90',
            'applied_at': datetime.now(UTC).isoformat(),
        }
    ])
    r = await _sync(admin_client, task)
    assert r.json()['change_rows_appended'] == 1, r.text
    log = read_change_log(task.slug).rows
    assert len(log) == 1 and log[0]['task_id'] == task.id
    row = read_store_targets(task.slug).rows[0]
    assert row['bid'] == '0.90'

    # A repeat sync adds nothing.
    r = await _sync(admin_client, task)
    assert r.json()['change_rows_appended'] == 0
    assert len(read_change_log(task.slug).rows) == 1

    # A NEW audit proposing a change on that target inside 7 days gets
    # the cooldown finding — from the store CHANGE_LOG the sync wrote.
    nxt = await _running(
        admin_client,
        install_fake_agent,
        monkeypatch,
        'T3b',
        store=(task.store_id, task.slug),
    )
    nxt.declare('audit')
    nxt.changes([change(current_bid='0.90', target_bid='1.10')])
    r = await admin_client.post(
        f'/api/tasks/{nxt.id}/result', json={'result': 'Audit done.'}
    )
    assert r.status_code == 400, r.text
    assert 'cooldown' in r.text, r.text
    r = await admin_client.post(
        f'/api/tasks/{nxt.id}/result', json={'result': 'Audit done.'}
    )
    assert r.status_code == 200, r.text
    data = (await admin_client.get(f'/api/tasks/{nxt.id}')).json()
    assert 'cooldown' in (data.get('review_gaps') or '')


async def test_an_unsynced_execution_is_told_once_to_sync(
    admin_client, install_fake_agent, monkeypatch
):
    task = await _running(admin_client, install_fake_agent, monkeypatch, 'T5')
    task.changes([change(target_bid='0.90', action='lower')])
    r = await admin_client.post(
        f'/api/tasks/{task.id}/ad-declaration', json={'kind': 'audit'}
    )
    assert r.status_code == 200, r.text
    await admin_client.post(
        f'/api/tasks/{task.id}/messages', json={'content': 'go ahead'}
    )
    r = await admin_client.post(
        f'/api/tasks/{task.id}/ad-declaration', json={'kind': 'execute'}
    )
    assert r.status_code == 200, r.text
    task.execution([
        {
            'campaign_id': 'A1234567',
            'ad_group': 'g1',
            'target': 'widget',
            'match_type': 'exact',
            'action': 'lower',
            'from_bid': '1.00',
            'to_bid': '0.90',
            'applied_at': datetime.now(UTC).isoformat(),
        }
    ])
    r = await admin_client.post(
        f'/api/tasks/{task.id}/result', json={'result': 'Applied.'}
    )
    assert r.status_code == 400, r.text
    assert 'vibe_seller_sync_ad_tables' in r.text, r.text
    # The one-round rule: the second submit ships with the caveat.
    r = await admin_client.post(
        f'/api/tasks/{task.id}/result', json={'result': 'Applied.'}
    )
    assert r.status_code == 200, r.text
    data = (await admin_client.get(f'/api/tasks/{task.id}')).json()
    assert 'vibe_seller_sync_ad_tables' in (data.get('review_gaps') or '')
    # Syncing clears it for good: a later audit on the same store
    # (a complete one) carries no such caveat.
    await _sync(admin_client, task)
    nxt = await _running(
        admin_client,
        install_fake_agent,
        monkeypatch,
        'T5b',
        store=(task.store_id, task.slug),
    )
    nxt.declare('audit')
    nxt.campaigns([_campaign_row()])
    nxt.drill('A1234567', [_drill_rows(bid='0.90')], _term_rows())
    nxt.changes([change(action='hold', reason='fine')])
    r = await admin_client.post(
        f'/api/tasks/{nxt.id}/result', json={'result': 'Held.'}
    )
    assert r.status_code == 200, r.text
    data = (await admin_client.get(f'/api/tasks/{nxt.id}')).json()
    assert 'vibe_seller_sync_ad_tables' not in (data.get('review_gaps') or '')


# ── the write refusal against the REAL workspace manager ────────────
#
# admin_client runs with the mocked workspace manager, whose write
# path is a stub; the refusal lives in the real one. This client
# requests every OTHER workflow mock and keeps the real manager.


@pytest_asyncio.fixture
async def raw_client(
    override_async_session,
    admin_user,
    install_fake_agent,
    mock_browser_wf,
    mock_knowledge_sync,
    mock_skills_sync,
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


async def test_the_real_manager_refuses_the_ads_dir(
    raw_client, install_fake_agent, monkeypatch
):
    """The refusal lives in the real workspace manager (the mocked one
    stubs the write path), so this journey runs entirely raw_client —
    the same route ``vibe_seller_write_workspace_file`` POSTs to."""
    task = await _running(raw_client, install_fake_agent, monkeypatch, 'T6')
    task.campaigns([_campaign_row()])
    task.drill('A1234567', [_drill_rows()], _term_rows())
    r = await raw_client.post(f'/api/tasks/{task.id}/ad-tables/sync')
    assert r.status_code == 200, r.text
    ads = store_ads_dir(task.slug)
    path = f'store-data/{task.slug}/ads/TARGETS.tsv'
    before = (ads / 'TARGETS.tsv').read_bytes()
    r = await raw_client.put(
        f'/api/workspace/file?path=store-data/{task.slug}/ads/anything.tsv',
        json={'content': 'nope'},
    )
    assert r.status_code == 400, r.text
    assert 'vibe_seller_sync_ad_tables' in r.text, r.text
    assert 'task dir' in r.text, r.text
    r = await raw_client.put(
        f'/api/workspace/file?path={path}', json={'content': 'forged'}
    )
    assert r.status_code == 400 and 'sync_ad_tables' in r.text, r.text
    # Line deletion and reset are refused the same way, and the
    # table the sync wrote is untouched.
    r = await raw_client.post(
        f'/api/workspace/file/delete-lines?path={path}',
        json={'line_count': 2, 'ranges': [[1, 1]]},
    )
    assert r.status_code == 400 and 'sync_ad_tables' in r.text, r.text
    # The agent's append and edit tools write through the same manager.
    r = await raw_client.post(
        f'/api/workspace/file/append?path={path}',
        json={'content': 'forged\n'},
    )
    assert r.status_code == 400 and 'sync_ad_tables' in r.text, r.text
    r = await raw_client.post(
        f'/api/workspace/file/edit?path={path}',
        json={'old_string': 'platform', 'new_string': 'forged'},
    )
    assert r.status_code == 400 and 'sync_ad_tables' in r.text, r.text
    r = await raw_client.post(
        '/api/workspace/file/reset',
        json={'path': path, 'commit': '0' * 40},
    )
    assert r.status_code == 400 and 'sync_ad_tables' in r.text, r.text
    assert (ads / 'TARGETS.tsv').read_bytes() == before
    # Reads are untouched by the refusal.
    r = await raw_client.get(f'/api/workspace/file?path={path}')
    assert r.status_code == 200, r.text
