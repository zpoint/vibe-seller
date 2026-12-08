"""Each turn keeps the files it handed to the user.

The agent attaches its deliverables through ``set_task_result(files=)``.
The route copies them as the turn's own, and the turn's ``files`` row
follows its ``result`` row in the transcript. A later turn that
overwrites the same workspace path must not change what an earlier
turn's card downloads; the copies stay out of the generated-files list
and its ZIP.
"""

import asyncio
import io
import json
import zipfile

import pytest

from app.config import VIBE_SELLER_DIR
from tests.workflow.conftest import real_sleep, wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow


async def _until_running(client, task_id: str) -> None:
    for _ in range(200):
        data = (await client.get(f'/api/tasks/{task_id}')).json()
        if data['status'] == 'running':
            return
        await real_sleep(0.02)
    raise AssertionError(f'task never ran: {data["status"]}')


def _ws(task_id: str):
    d = VIBE_SELLER_DIR / 'tasks' / task_id
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _turn(client, fake, task_id: str, follow_up: str | None, body):
    """Run one turn whose agent records *body* (None: records nothing)."""
    gate = asyncio.Event()
    fake.default_scenario = FakeAgentScenario(result='Done.', gate=gate)
    if follow_up is None:
        r = await client.post(
            '/api/tasks', json={'title': 'Sales export', 'plan_mode': False}
        )
        assert r.status_code == 200, r.text
        task_id = r.json()['id']
    else:
        r = await client.post(
            f'/api/tasks/{task_id}/messages', json={'content': follow_up}
        )
        assert r.status_code == 200, r.text
    await _until_running(client, task_id)
    reply = None
    if body is not None:
        files = body(_ws(task_id))
        r = await client.post(
            f'/api/tasks/{task_id}/result',
            json={'result': 'Here you go.', 'files': files},
        )
        assert r.status_code == 200, r.text
        reply = r.json()
    gate.set()
    await wait_for_task(client, task_id)
    return task_id, reply


async def _files_rows(client, task_id: str) -> list[tuple[str, list]]:
    msgs = (await client.get(f'/api/tasks/{task_id}/messages')).json()
    out = []
    for i, m in enumerate(msgs):
        if m['role'] == 'files':
            assert msgs[i - 1]['role'] == 'result', 'files must follow result'
            out.append(json.loads(m['content']))
    return out


async def test_each_turn_keeps_its_own_files(admin_client, install_fake_agent):
    def turn1(ws):
        (ws / 'sales.csv').write_text(
            'sku,qty\nwidget-006,1\n', encoding='utf-8'
        )
        return ['sales.csv']

    task_id, reply = await _turn(
        admin_client, install_fake_agent, '', None, turn1
    )
    assert reply['files_attached'] == ['sales.csv']
    assert reply['files_skipped'] == []

    def turn2(ws):
        (ws / 'sales.csv').write_text(
            'sku,qty\nwidget-006,2\n', encoding='utf-8'
        )
        (ws / 'summary.md').write_text('# Summary', encoding='utf-8')
        return ['./sales.csv', 'summary.md', 'nope.csv']

    _, reply = await _turn(
        admin_client, install_fake_agent, task_id, 'Update it', turn2
    )
    assert reply['files_skipped'] == [
        {'path': 'nope.csv', 'reason': 'no such file'}
    ]
    await _turn(admin_client, install_fake_agent, task_id, 'Thanks', None)

    rows = await _files_rows(admin_client, task_id)
    # Turn 1: one file, turn 2: two, turn 3: none.
    assert [[f['name'] for f in r] for r in rows] == [
        ['sales.csv'],
        ['sales.csv', 'summary.md'],
    ]
    first = rows[0][0]
    assert first['mime'] == 'text/csv' and first['snapshot'] is True

    r = await admin_client.get(first['url'])
    assert r.status_code == 200
    assert r.content == b'sku,qty\nwidget-006,1\n'
    r = await admin_client.get(rows[1][0]['url'])
    assert r.content == b'sku,qty\nwidget-006,2\n'

    # The copies are not workspace files: not listed, not zipped.
    listed = (await admin_client.get(f'/api/tasks/{task_id}/files')).json()
    assert sorted(f['name'] for f in listed) == ['sales.csv', 'summary.md']
    r = await admin_client.get(f'/api/tasks/{task_id}/files-zip')
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert sorted(names) == ['sales.csv', 'summary.md']


async def test_a_declared_result_file_is_attached(
    admin_client, install_fake_agent
):
    gate = asyncio.Event()
    install_fake_agent.default_scenario = FakeAgentScenario(gate=gate)
    r = await admin_client.post(
        '/api/tasks', json={'title': 'Audit', 'plan_mode': False}
    )
    task_id = r.json()['id']
    await _until_running(admin_client, task_id)
    (_ws(task_id) / 'AUDIT.md').write_text('# Audit', encoding='utf-8')
    r = await admin_client.post(
        f'/api/tasks/{task_id}/result', json={'result_file': './AUDIT.md'}
    )
    assert r.json()['files_attached'] == ['AUDIT.md']
    gate.set()
    await wait_for_task(admin_client, task_id)
    [[entry]] = await _files_rows(admin_client, task_id)
    assert entry['name'] == 'AUDIT.md'
    # Its text is the result card already; the UI skips its preview.
    assert entry['report'] is True


@pytest.mark.parametrize(
    'path',
    [
        'turn-files/{snap}/a.txt',
        'turn-files/{snap}/..%2F..%2Fa.txt',
        'turn-files/not-a-uuid/a.txt',
        'files/.turn-files/{snap}/a.txt',
    ],
)
async def test_the_store_is_reached_only_through_its_route(
    admin_client, install_fake_agent, path
):
    def body(ws):
        (ws / 'b.txt').write_text('b', encoding='utf-8')
        (ws / 'a.txt').write_text('secret', encoding='utf-8')
        return ['b.txt']

    task_id, _ = await _turn(admin_client, install_fake_agent, '', None, body)
    [[entry]] = await _files_rows(admin_client, task_id)
    snap = entry['url'].split('/')[-2]
    r = await admin_client.get(
        f'/api/tasks/{task_id}/' + path.format(snap=snap)
    )
    assert r.status_code in (400, 404)
