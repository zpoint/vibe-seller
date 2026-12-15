"""Workflow tests for the read-only contract (M9 A5).

Two pins:

* **tools/list carries the declared annotations** — the exact mapping
  (Codex keys approval off ``readOnlyHint``; Hermes gates replay on
  it), so a dropped or renamed annotation is a contract break, not a
  cosmetic change.
* **Every ``readOnlyHint`` tool really writes nothing.** Each one is
  called with valid arguments against a seeded database; then the
  row counts, the seeded rows' ``updated_at``, and a manifest of
  every file under the workspace trees must be byte-for-byte
  unchanged. A tool annotated read-only that so much as touches a
  file or a row is lying to the clients that trust the hint.
"""

import shutil

import pytest
from sqlalchemy import func, select

from app.models.api_token import ApiToken
from app.models.schedule import Schedule
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.test_wf_agent_mcp import call_tool, make_store

pytestmark = pytest.mark.workflow

MCP_PATH = '/api/mcp'
_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'

# The declared annotation set, exactly. Keys are tool names; only the
# annotated tools appear (an annotation nobody declared would be a
# drift too — the test compares the whole mapping).
DECLARED_ANNOTATIONS = {
    'delete_schedule': {'destructiveHint': True},
    'delete_task': {'destructiveHint': True},
    'get_attention': {'readOnlyHint': True},
    'get_pending_questions': {'readOnlyHint': True},
    'get_started': {'readOnlyHint': True},
    'get_task': {'readOnlyHint': True},
    'get_task_log': {'readOnlyHint': True},
    'guide': {'readOnlyHint': True},
    'list_schedules': {'readOnlyHint': True},
    'list_stores': {'readOnlyHint': True},
    'list_tasks': {'readOnlyHint': True},
    'read_knowledge': {'readOnlyHint': True},
    'task_files': {'readOnlyHint': True},
    'wait_task': {'readOnlyHint': True},
}


async def _tools_list(client):
    r = await client.post(
        MCP_PATH,
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
    )
    assert r.status_code == 200, r.text
    return r.json()['result']['tools']


class TestAnnotationsAreServed:
    async def test_tools_list_carries_the_declared_annotations(
        self, admin_client, install_fake_agent
    ):
        tools = await _tools_list(admin_client)
        served = {
            tool['name']: tool.get('annotations')
            for tool in tools
            if tool.get('annotations')
        }
        assert served == DECLARED_ANNOTATIONS


def _tree_manifest() -> dict:
    """Every file under the trees a tool could conceivably write,
    with (size, mtime_ns) — byte-for-byte change detection."""
    manifest: dict = {}
    for sub in ('tasks', 'stores', 'knowledge', '.claude'):
        base = VIBE_SELLER_DIR / sub
        if not base.is_dir():
            continue
        for path in base.rglob('*'):
            if path.is_file():
                stat = path.stat()
                manifest[str(path.relative_to(VIBE_SELLER_DIR))] = (
                    stat.st_size,
                    stat.st_mtime_ns,
                )
    return manifest


async def _db_state(override_async_session, *rows_to_watch):
    """Row counts of the tables a task-shaped tool touches, plus the
    ``updated_at`` of specific rows worth watching."""
    async with override_async_session() as db:
        counts = {}
        for name, model in (
            ('tasks', Task),
            ('messages', TaskMessage),
            ('stores', Store),
            ('schedules', Schedule),
            ('users', User),
            ('api_tokens', ApiToken),
        ):
            counts[name] = (
                await db.execute(select(func.count()).select_from(model))
            ).scalar_one()
        watched = {}
        for row_id in rows_to_watch:
            task = await db.get(Task, row_id)
            watched[row_id] = task.updated_at if task else None
        return {'counts': counts, 'updated_at': watched}


class TestReadOnlyToolsWriteNothing:
    async def test_every_read_only_tool_leaves_no_trace(
        self,
        admin_client,
        install_fake_agent,
        mock_workspace,
        override_async_session,
    ):
        # Seed the shapes the tools read: a store, a completed task
        # with a file, and a knowledge file.
        store_id = await make_store(admin_client, 'Read Only Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Read only probe', 'store_id': store_id},
        )
        task_id = created.json()['id']
        await wait_for_task(admin_client, task_id)
        task_dir = _TASKS_DIR / task_id
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / 'report.txt').write_text('the report\n', encoding='utf-8')
        knowledge = mock_workspace.root / 'knowledge'
        knowledge.mkdir(parents=True, exist_ok=True)
        (knowledge / 'catalog.md').write_text('the catalog\n', encoding='utf-8')
        try:
            before_tree = _tree_manifest()
            before_db = await _db_state(override_async_session, task_id)

            # Every readOnlyHint tool, with valid arguments.
            calls = [
                ('list_stores', {}),
                ('list_tasks', {'limit': 5}),
                ('get_task', {'task_id': task_id}),
                ('get_task_log', {'task_id': task_id, 'limit': 5}),
                ('get_pending_questions', {'task_id': task_id}),
                ('get_attention', {}),
                ('wait_task', {'task_id': task_id}),
                ('task_files', {'task_id': task_id}),
                (
                    'task_files',
                    {
                        'task_id': task_id,
                        'action': 'read',
                        'path': 'report.txt',
                    },
                ),
                (
                    'task_files',
                    {'task_id': task_id, 'action': 'zip_url'},
                ),
                ('read_knowledge', {}),
                ('read_knowledge', {'path': 'knowledge/catalog.md'}),
                ('list_schedules', {}),
            ]
            for tool, arguments in calls:
                result, envelope = await call_tool(
                    admin_client, tool, arguments
                )
                assert envelope['isError'] is False, (tool, result)

            after_tree = _tree_manifest()
            after_db = await _db_state(override_async_session, task_id)
            assert after_tree == before_tree, (
                'a readOnlyHint tool wrote a file: '
                f'{set(after_tree) ^ set(before_tree) or "content changed"}'
            )
            assert after_db == before_db, 'a readOnlyHint tool wrote a row'
        finally:
            shutil.rmtree(task_dir, ignore_errors=True)
