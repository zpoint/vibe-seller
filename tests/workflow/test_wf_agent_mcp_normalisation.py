"""Workflow tests: the argument shapes a real LLM client sends.

Phase 1 of the MCP error study measured the calls external agents
actually make: a two-minute wait asked of a 50 s ceiling (even this
repo's own e2e harness did it), numbers as JSON strings, Windows path
separators, a bare ``task_files`` call. The contract after the fix:
those calls SUCCEED — clamped onto the cap, coerced, defaulted, with
the change reported in the result — while meaning-changing mistakes
(unknown keys, wrong types) stay refusals whose text names the fix.
Real HTTP → real DB → the real dispatcher; no handler is mocked.
"""

import base64
import json as json_mod
import shutil

import pytest

from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.test_wf_agent_mcp import (
    call_tool,
    make_store,
    schema_refusal,
)

pytestmark = pytest.mark.workflow

MCP_PATH = '/api/mcp'
_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'


async def _completed_task(client) -> str:
    store_id = await make_store(client, 'Shape Store')
    created = await client.post(
        '/api/tasks',
        json={'title': 'Shape probe', 'store_id': store_id},
    )
    task_id = created.json()['id']
    await wait_for_task(client, task_id)
    return task_id


class TestWaitTaskCapClamps:
    """A model asks in the units it thinks in — minutes — and the
    schema's cap is a transport property, not the caller's business."""

    @pytest.mark.parametrize('asked', [60, 120, 300])
    async def test_a_longer_wait_clamps_onto_the_cap(
        self, admin_client, install_fake_agent, asked
    ):
        task_id = await _completed_task(admin_client)
        waited, envelope = await call_tool(
            admin_client,
            'wait_task',
            {'task_id': task_id, 'timeout_seconds': asked},
        )
        assert envelope['isError'] is False
        assert waited['status'] == 'completed'
        assert any('clamped to 50' in n for n in waited.get('notes', [])), (
            waited
        )

    async def test_a_numeric_string_waits_the_same(
        self, admin_client, install_fake_agent
    ):
        """ "30" is 30 — a number a client serialised as a string."""
        task_id = await _completed_task(admin_client)
        waited, envelope = await call_tool(
            admin_client,
            'wait_task',
            {'task_id': task_id, 'timeout_seconds': '30'},
        )
        assert envelope['isError'] is False
        assert waited['status'] == 'completed'
        assert 'notes' not in waited or not waited['notes']

    async def test_a_timed_out_wait_says_what_to_do_next(self, admin_client):
        """A pending task (defer_start, no dispatcher running) parks the
        wait until it expires: the result must state in words that the
        task is still running and that calling again is the way to keep
        waiting — flags alone let an agent abandon the follow-up."""
        created = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Never started',
                'description': 'deferred',
                'defer_start': True,
            },
        )
        task_id = created.json()['id']
        waited, envelope = await call_tool(
            admin_client,
            'wait_task',
            {'task_id': task_id, 'timeout_seconds': 1},
        )
        assert envelope['isError'] is False
        assert waited['timed_out'] is True
        assert 'still running' in waited['note']
        assert 'wait_task again' in waited['note']


class TestTaskFilesDefaultsToList:
    async def test_a_bare_call_lists_the_files(
        self, admin_client, install_fake_agent
    ):
        """The unambiguous reading of "the files a task produced" —
        a bare call with no action — is the list."""
        task_id = await _completed_task(admin_client)
        task_dir = _TASKS_DIR / task_id
        try:
            task_dir.mkdir(parents=True, exist_ok=True)
            (task_dir / 'report.txt').write_text('numbers\n', encoding='utf-8')
            listed, envelope = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            assert envelope['isError'] is False
            names = [f['name'] for f in listed['files']]
            assert 'report.txt' in names
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)


class TestWorkspacePathsAcceptWindowsSeparators:
    async def test_a_backslashed_path_reads_the_same_file(
        self, admin_client, install_fake_agent, mock_workspace
    ):
        """A Windows client writes its native separators; the file it
        names is the same one. (Climb-outs via backslashes are still
        refused — the traversal suite pins that.)"""
        (mock_workspace.root / 'knowledge').mkdir(parents=True, exist_ok=True)
        (mock_workspace.root / 'knowledge' / 'catalog.md').write_text(
            'the notes', encoding='utf-8'
        )
        read, envelope = await call_tool(
            admin_client,
            'workspace_file',
            {'action': 'read', 'path': 'knowledge\\catalog.md'},
        )
        assert envelope['isError'] is False
        assert read['path'] == 'knowledge/catalog.md'
        assert 'the notes' in read['content']


class TestWholeObjectsSentAsJsonStrings:
    """A8: a client that serialises twice sends an array/object
    argument as a JSON string — the parsed value, when it has the
    declared type, is the call; the caps still apply."""

    async def test_attachments_as_a_json_string_land_the_file(
        self, admin_client, install_fake_agent
    ):
        payload = b'pdf!'
        out, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'title': 'Stringified attachments',
                'attachments': json_mod.dumps([
                    {
                        'filename': 'report.pdf',
                        'mime_type': 'application/pdf',
                        'content_base64': base64.b64encode(payload).decode(),
                    }
                ]),
            },
        )
        assert envelope['isError'] is False, out
        task_id = out['task_id']
        await wait_for_task(admin_client, task_id)
        try:
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            assert 'uploads/report.pdf' in {f['name'] for f in listed['files']}
        finally:
            shutil.rmtree(
                VIBE_SELLER_DIR / 'tasks' / task_id, ignore_errors=True
            )

    async def test_non_json_text_for_an_array_is_still_refused(
        self, admin_client, install_fake_agent
    ):
        r = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'create_task',
                    'arguments': {
                        'title': 'nope',
                        'attachments': 'not json at all',
                    },
                },
            },
        )
        body = r.json()
        assert body['result']['isError'] is True
        text = body['result']['content'][0]['text']
        assert 'attachments' in text and 'array' in text


class TestMeaningChangingMistakesStayRefused:
    async def test_an_unknown_key_names_the_accepted_arguments(
        self, admin_client, install_fake_agent
    ):
        r = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'wait_task',
                    'arguments': {'task_id': 'x', 'timeout': 30},
                },
            },
        )
        text = schema_refusal(r)
        assert 'timeout' in text and 'timeout_seconds' in text

    async def test_a_wrong_type_is_refused_with_the_argument_named(
        self, admin_client, install_fake_agent
    ):
        r = await admin_client.post(
            MCP_PATH,
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'get_task',
                    'arguments': {'task_id': 12345},
                },
            },
        )
        text = schema_refusal(r)
        assert 'task_id' in text and 'string' in text
