"""Workflow tests for the MCP task-file tools: ``get_task_log``,
``task_files``, and attachments on ``create_task`` / ``send_message``.

Real HTTP → the real route handlers; the agent is the FakeAgent. What
these pin:

* ``get_task_log`` pages every conversation message of a run — the
  "debug log" an operator asked for, the same messages the UI shows;
* ``task_files`` lists, reads (inline text / URL+blob) and hands out
  the ZIP URL through the SAME routes the UI's file browser uses;
* attachments round-trip: a file sent over MCP lands in the task
  workspace and the AGENT sees it (create: in its system prompt;
  chat: in the delivered message), mirroring the UI's two flows;
* path escapes are refused before any route resolves them.
"""

import asyncio
import base64
from datetime import UTC, datetime
import json
import shutil

import pytest
from sqlalchemy import select

from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario
from tests.workflow.test_wf_agent_mcp import schema_refusal

pytestmark = pytest.mark.workflow

MCP_PATH = '/api/mcp'

_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'

_PNG = b'\x89PNG\r\n\x1a\n' + b'\x00\x01\x02fake-png-body' * 8


def _attachment(filename: str, mime: str, data: bytes) -> dict:
    return {
        'filename': filename,
        'mime_type': mime,
        'content_base64': base64.b64encode(data).decode('ascii'),
    }


async def rpc(client, method, params=None, request_id=1):
    payload = {'jsonrpc': '2.0', 'id': request_id, 'method': method}
    if params is not None:
        payload['params'] = params
    return await client.post(MCP_PATH, json=payload)


async def call_tool(client, name, arguments=None):
    r = await rpc(
        client, 'tools/call', {'name': name, 'arguments': arguments or {}}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert 'error' not in body, body
    result = body['result']
    text = result['content'][0]['text']
    if result.get('isError'):
        return {'error': text}, result
    return (json.loads(text) if text else {}), result


async def make_store(client, name='Files Store'):
    r = await client.post('/api/stores', json={'name': name})
    assert r.status_code == 200
    return r.json()['id']


class TestGetTaskLog:
    async def test_log_pages_the_conversation(
        self, admin_client, install_fake_agent, override_async_session
    ):
        store_id = await make_store(admin_client)
        created = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Logged',
                'description': 'Do three things',
                'store_id': store_id,
            },
        )
        task_id = created.json()['id']
        await wait_for_task(admin_client, task_id)
        # A longer transcript than the run wrote: tool calls and their
        # results, the raw messages an operator debugs with.
        async with override_async_session() as db:
            for i in range(7):
                db.add(
                    TaskMessage(
                        task_id=task_id,
                        role='tool_use' if i % 2 else 'assistant',
                        content=f'message {i}',
                        seq=1000 + i,
                        created_at=datetime.now(UTC).isoformat(),
                    )
                )
            await db.commit()
        # The log is the messages route's own view, oldest first.
        messages = (
            await admin_client.get(f'/api/tasks/{task_id}/messages')
        ).json()
        total = len(messages)
        assert total >= 7

        data, envelope = await call_tool(
            admin_client, 'get_task_log', {'task_id': task_id, 'limit': 3}
        )
        assert envelope['isError'] is False
        assert data['task_id'] == task_id
        assert data['status'] == 'completed'
        assert data['messages_total'] == total
        assert [m['id'] for m in data['messages']] == [
            m['id'] for m in messages[:3]
        ]
        assert data['truncated'] is True

        # Pagination: the last page is the remaining messages, and an
        # offset past the end is an empty page, honestly reported.
        paged, _ = await call_tool(
            admin_client,
            'get_task_log',
            {'task_id': task_id, 'offset': total - 2, 'limit': 10},
        )
        assert [m['content'] for m in paged['messages']] == [
            'message 5',
            'message 6',
        ]
        assert paged['offset'] == total - 2
        assert paged['truncated'] is False

        past, _ = await call_tool(
            admin_client,
            'get_task_log',
            {'task_id': task_id, 'offset': total, 'limit': 10},
        )
        assert past['messages'] == []
        assert past['truncated'] is False

    async def test_log_for_a_missing_task_is_a_tool_error(
        self, admin_client, install_fake_agent
    ):
        _, envelope = await call_tool(
            admin_client, 'get_task_log', {'task_id': 'nope'}
        )
        assert envelope['isError'] is True
        assert 'not found' in envelope['content'][0]['text'].lower()


class TestTaskFiles:
    async def test_list_read_inline_and_zip_url(
        self, admin_client, install_fake_agent
    ):
        store_id = await make_store(admin_client, 'Output Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Produces files', 'store_id': store_id},
        )
        task_id = created.json()['id']
        await wait_for_task(admin_client, task_id)

        task_dir = _TASKS_DIR / task_id
        try:
            task_dir.mkdir(parents=True, exist_ok=True)
            (task_dir / 'report.txt').write_text(
                'quarterly numbers\n' * 10, encoding='utf-8'
            )
            (task_dir / 'image.png').write_bytes(_PNG)

            listed, _ = await call_tool(
                admin_client,
                'task_files',
                {'task_id': task_id, 'action': 'list'},
            )
            names = [f['name'] for f in listed['files']]
            assert 'report.txt' in names
            assert 'image.png' in names
            # The deliverable is the COMMAND, not the link: every file
            # entry (and the result itself) carries save_to_disk — a
            # ready-to-run fetch under the file's own name — because a
            # live agent twice handed the url over and called the file
            # downloaded. The command quotes the name and the url, and
            # the result says what delivering means.
            assert listed['deliver']
            for entry in listed['files']:
                # A fetch under the file's own name, url quoted.
                assert entry['save_to_disk'].startswith('curl -fsSL -o ')
                assert entry['name'] in entry['save_to_disk']
                assert f"'{entry['url']}'" in entry['save_to_disk']
                assert entry['save_to_disk_windows'].startswith(
                    'Invoke-WebRequest -Uri '
                )
                assert entry['name'] in entry['save_to_disk_windows']

            text_read, _ = await call_tool(
                admin_client,
                'task_files',
                {
                    'task_id': task_id,
                    'action': 'read',
                    'path': 'report.txt',
                },
            )
            assert text_read['encoding'] == 'text'
            assert 'quarterly numbers' in text_read['content']
            # An inline text read also carries the signed URL, its
            # save_to_disk command, and the reading-is-not-downloading
            # note pointing at it: the hint rides the result so it
            # reaches agents that never read the playbook.
            assert text_read['url'].startswith('http')
            assert text_read['save_to_disk'].startswith('curl -fsSL -o ')
            assert 'report.txt' in text_read['save_to_disk']
            assert f"'{text_read['url']}'" in text_read['save_to_disk']
            assert 'save_to_disk' in text_read['note']
            assert 'url_expires_at' in text_read

            # An image answers with a URL and is SHOWN as an image
            # content block (which carries the bytes — no JSON blob).
            bin_read, bin_env = await call_tool(
                admin_client,
                'task_files',
                {
                    'task_id': task_id,
                    'action': 'read',
                    'path': 'image.png',
                },
            )
            assert bin_read['encoding'] == 'url'
            assert '/api/tasks/' in bin_read['url']
            [shown] = [c for c in bin_env['content'] if c['type'] == 'image']
            decoded = base64.b64decode(shown['data'])
            assert decoded[:8] == b'\x89PNG\r\n\x1a\n'
            assert 'blob' not in bin_read

            # Any other binary still rides along as a base64 blob.
            (task_dir / 'export.xlsx').write_bytes(b'PK\x03\x04 sheet')
            xlsx, _ = await call_tool(
                admin_client,
                'task_files',
                {
                    'task_id': task_id,
                    'action': 'read',
                    'path': 'export.xlsx',
                },
            )
            assert base64.b64decode(xlsx['blob']) == b'PK\x03\x04 sheet'

            # The URL is fetchable with the caller's own session.
            rel = bin_read['url'].split('/api/', 1)[1]
            fetched = await admin_client.get(f'/api/{rel}')
            assert fetched.status_code == 200
            assert fetched.content[:8] == b'\x89PNG\r\n\x1a\n'

            zipped, _ = await call_tool(
                admin_client,
                'task_files',
                {'task_id': task_id, 'action': 'zip_url'},
            )
            # The ZIP URL is signed (M7): the route path is the prefix,
            # the short-lived signature rides in the query — the
            # cookie-less GET below proves it works either way.
            assert (
                zipped['url']
                .split('?')[0]
                .endswith(f'/api/tasks/{task_id}/files-zip')
            )
            assert 'sig=' in zipped['url']
            # The ZIP carries its own save_to_disk (under a named file)
            # and the same deliver line as the listing.
            assert zipped['save_to_disk'].startswith('curl -fsSL -o ')
            assert f'{task_id}-files.zip' in zipped['save_to_disk']
            assert f"'{zipped['url']}'" in zipped['save_to_disk']
            assert zipped['deliver']
            zip_rel = zipped['url'].split('/api/', 1)[1]
            zip_resp = await admin_client.get(f'/api/{zip_rel}')
            assert zip_resp.status_code == 200
            assert zip_resp.headers['content-type'] == 'application/zip'
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

    async def test_read_refuses_escapes_before_the_route(
        self, admin_client, install_fake_agent
    ):
        store_id = await make_store(admin_client, 'Escape Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Escape', 'store_id': store_id},
        )
        task_id = created.json()['id']
        task_dir = _TASKS_DIR / task_id
        try:
            for bad in (
                '../other/report.txt',
                'report/../../report.txt',
                '/etc/passwd',
                'a\\b.png',
            ):
                _, envelope = await call_tool(
                    admin_client,
                    'task_files',
                    {
                        'task_id': task_id,
                        'action': 'read',
                        'path': bad,
                    },
                )
                assert envelope['isError'] is True, bad
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

    async def test_read_without_a_path_is_an_error(
        self, admin_client, install_fake_agent
    ):
        store_id = await make_store(admin_client, 'No Path Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'No path', 'store_id': store_id},
        )
        task_id = created.json()['id']
        try:
            _, envelope = await call_tool(
                admin_client,
                'task_files',
                {'task_id': task_id, 'action': 'read'},
            )
            assert envelope['isError'] is True
            assert 'path' in envelope['content'][0]['text']
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_a_task_that_does_not_exist_is_not_found(self, admin_client):
        """The task row is read before anything else: a missing task
        answers not_found with the listing that names real ids, not a
        path complaint about a task that was never there."""
        _, envelope = await call_tool(
            admin_client,
            'task_files',
            {'task_id': 'any', 'action': 'read'},
        )
        assert envelope['isError'] is True
        text = envelope['content'][0]['text']
        assert 'Task not found' in text
        assert '"code": "not_found"' in text

    async def test_unknown_action_is_rejected(
        self, admin_client, install_fake_agent
    ):
        """The schema's enum is a promise to the CLIENT; the server
        enforces the action list itself, so a client that ignores the
        enum gets an ``isError`` result naming the accepted actions."""
        r = await rpc(
            admin_client,
            'tools/call',
            {
                'name': 'task_files',
                'arguments': {'task_id': 'x', 'action': 'rename'},
            },
        )
        reason = schema_refusal(r)
        assert 'rename' in reason
        assert 'list' in reason

    async def test_zip_url_for_a_missing_task_is_the_routes_404(
        self, admin_client, install_fake_agent
    ):
        _, envelope = await call_tool(
            admin_client,
            'task_files',
            {'task_id': 'no-such-task', 'action': 'zip_url'},
        )
        assert envelope['isError'] is True
        assert 'not found' in envelope['content'][0]['text'].lower()


class TestCreateAttachments:
    async def test_attachment_reaches_the_agent(
        self, admin_client, install_fake_agent
    ):
        store_id = await make_store(admin_client, 'Attach Store')
        data, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'description': 'Describe the attached image',
                'store_id': store_id,
                'attachments': [_attachment('widget.png', 'image/png', _PNG)],
            },
        )
        assert envelope['isError'] is False, envelope
        task_id = data['task_id']
        task_dir = _TASKS_DIR / task_id
        try:
            assert data['attachments'][0]['file_name'] == 'widget.png'
            # The file landed in the task workspace uploads/…
            saved = task_dir / 'uploads' / 'widget.png'
            assert saved.is_file()
            assert saved.read_bytes() == _PNG
            # …BEFORE the agent started, so its prompt names it.
            await wait_for_task(admin_client, task_id)
            runs = install_fake_agent.get_calls(task_id, action='run')
            assert runs, 'the agent never ran'
            assert 'uploads/widget.png' in runs[0].system_extra
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

    async def test_any_file_type_attaches(
        self, admin_client, install_fake_agent
    ):
        """A non-image attachment lands in the task workspace like an
        image, so the agent's prompt names it."""
        store_id = await make_store(admin_client, 'Any Type Store')
        data, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'description': 'x',
                'store_id': store_id,
                'attachments': [
                    _attachment('orders.csv', 'text/csv', b'sku,qty\n')
                ],
            },
        )
        assert envelope.get('isError') is not True, envelope
        task_id = data['task_id']
        task_dir = _TASKS_DIR / task_id
        try:
            saved = task_dir / 'uploads' / 'orders.csv'
            assert saved.read_bytes() == b'sku,qty\n'
            await wait_for_task(admin_client, task_id)
            runs = install_fake_agent.get_calls(task_id, action='run')
            assert 'uploads/orders.csv' in runs[0].system_extra
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

    async def test_invalid_base64_is_a_tool_error(
        self, admin_client, install_fake_agent
    ):
        store_id = await make_store(admin_client, 'Bad B64 Store')
        _, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'description': 'x',
                'store_id': store_id,
                'attachments': [
                    {
                        'filename': 'x.png',
                        'mime_type': 'image/png',
                        'content_base64': 'not base64!!',
                    }
                ],
            },
        )
        assert envelope['isError'] is True
        assert 'base64' in envelope['content'][0]['text'].lower()


class TestChatAttachments:
    async def test_chat_attachment_reaches_the_running_agent(
        self, admin_client, install_fake_agent
    ):
        gate = asyncio.Event()
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='later', gate=gate
        )
        store_id = await make_store(admin_client, 'Chat Attach Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Chat attach', 'store_id': store_id},
        )
        task_id = created.json()['id']
        task_dir = _TASKS_DIR / task_id
        try:
            await install_fake_agent.wait_started(task_id)
            sent, envelope = await call_tool(
                admin_client,
                'send_message',
                {
                    'task_id': task_id,
                    'message': 'Use the attached reference',
                    'attachments': [_attachment('ref.png', 'image/png', _PNG)],
                },
            )
            assert envelope['isError'] is False, envelope
            assert sent['attachments'], sent
            promoted = sent['attachments'][0]
            assert promoted['filename'] == 'ref.png'
            # The agent's copy of the message names the absolute path.
            delivered = install_fake_agent.get_calls(
                task_id, action='send_message'
            )
            assert delivered
            assert 'Attached file:' in delivered[-1].message
            assert promoted['filename'] in delivered[-1].message
            gate.set()
            await wait_for_task(admin_client, task_id)
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)

    async def test_attachments_only_message_is_delivered(
        self, admin_client, install_fake_agent
    ):
        gate = asyncio.Event()
        install_fake_agent.default_scenario = FakeAgentScenario(
            result='later', gate=gate
        )
        store_id = await make_store(admin_client, 'No Text Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'No text', 'store_id': store_id},
        )
        task_id = created.json()['id']
        task_dir = _TASKS_DIR / task_id
        try:
            await install_fake_agent.wait_started(task_id)
            _, envelope = await call_tool(
                admin_client,
                'send_message',
                {
                    'task_id': task_id,
                    'attachments': [
                        _attachment('chart.png', 'image/png', _PNG)
                    ],
                },
            )
            assert envelope['isError'] is False, envelope
            gate.set()
            await wait_for_task(admin_client, task_id)
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)


class TestMemberParity:
    """No A-row route restricts by role — a member drives the same
    routes a admin does (they see the same tasks they always see)."""

    async def test_member_can_list_and_log(
        self, member_client, install_fake_agent, override_async_session
    ):
        async with override_async_session() as db:
            admin = (await db.execute(select(User.id).limit(1))).scalar_one()
            db.add(
                Task(
                    id='log-parity-1',
                    title='parity',
                    created_by=admin,
                    status='completed',
                    created_at=datetime.now(UTC).isoformat(),
                    updated_at=datetime.now(UTC).isoformat(),
                )
            )
            await db.commit()

        listed, _ = await call_tool(
            member_client,
            'task_files',
            {'task_id': 'log-parity-1', 'action': 'list'},
        )
        # The empty list plus the signed-URL contract fields (M7);
        # a member gets exactly the same shape an admin does.
        assert listed['task_id'] == 'log-parity-1'
        assert listed['files'] == []
        assert listed['url_expires_at']

        log, envelope = await call_tool(
            member_client, 'get_task_log', {'task_id': 'log-parity-1'}
        )
        assert envelope['isError'] is False
        assert log['messages_total'] == 0


class TestUnauthenticated:
    async def test_files_tools_require_auth(self, unauthed_client, admin_user):
        r = await unauthed_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'task_files',
                    'arguments': {'task_id': 'x', 'action': 'list'},
                },
            },
        )
        assert r.status_code == 401
        assert r.headers.get('www-authenticate') == 'Bearer'
