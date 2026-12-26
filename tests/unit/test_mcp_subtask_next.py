"""A task an agent creates is its sub-task, and it is told to end.

The parent completes by itself with its sub-tasks' results once its
turn ends. A parent that instead polls and sleeps in its session holds
a run slot for as long as its sub-tasks take — observed in CI, where an
orchestrator looped on sleep + list_tasks for ten minutes.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.mcp_server import SUBTASK_NEXT, ApiError, handle_tool_call

pytestmark = pytest.mark.unit


async def _create(args: dict, api_result) -> tuple[dict, AsyncMock]:
    with (
        patch.dict('app.mcp_server._config', {'task_id': 'p-1'}),
        patch(
            'app.mcp_server.call_api',
            new_callable=AsyncMock,
            side_effect=[api_result],
        ) as api,
    ):
        got = await handle_tool_call('vibe_seller_create_task', args)
    return json.loads(got['content'][0]['text']), api


async def test_a_created_subtask_says_end_your_turn():
    got, _ = await _create(
        {'title': 'store-a work', 'store_id': 's-a'},
        {'id': 'c-1', 'status': 'running'},
    )
    assert got['id'] == 'c-1'
    assert got['next'] == SUBTASK_NEXT
    assert 'end your turn' in SUBTASK_NEXT


async def test_the_calling_task_is_the_parent():
    """The agent names no parent; the server sends its own task id. A
    sub-task left without one was nobody's: its parent ended without the
    results, and it could itself spawn."""
    _, api = await _create(
        {'title': 'store-a work', 'store_id': 's-a'},
        {'id': 'c-1', 'status': 'running'},
    )
    assert api.await_args.args[2]['parent_task_id'] == 'p-1'


@pytest.mark.parametrize('field', ['parent_task_id', 'parent'])
async def test_a_parent_argument_is_refused_once(field):
    with patch('app.mcp_server.call_api', new=AsyncMock()) as api:
        result = await handle_tool_call(
            'vibe_seller_create_task',
            {'title': 't', 'store_id': 's-a', field: 'someone-else'},
        )
    api.assert_not_called()
    said = json.loads(result['content'][0]['text'])['error']
    assert 'already your sub-task' in said, said


async def test_a_refused_subtask_has_no_note():
    # The refusal is the whole answer — nothing was created.
    got, _ = await _create(
        {'title': 'nested', 'store_id': 's-a'},
        ApiError(400, {'detail': 'a sub-task cannot create sub-tasks'}),
    )
    assert 'next' not in got
    assert got == {'detail': 'a sub-task cannot create sub-tasks'}


async def test_a_brief_under_an_invented_field_is_refused_not_dropped():
    """An unknown create_task argument is named, not silently dropped.

    An orchestrator once sent a child's whole brief under 'prompt' — a
    key this tool never had — and the child ran on its title alone,
    blind. The refusal names the field and where the brief belongs, so
    one round fixes it; the API is never called.
    """
    called = AsyncMock()

    async def _fail(*_a, **_k):  # pragma: no cover — must not be hit
        raise AssertionError('the API was called with an invented field')

    called.side_effect = _fail
    with patch('app.mcp_server.call_api', new=AsyncMock()) as api:
        api.side_effect = _fail
        result = await handle_tool_call(
            'vibe_seller_create_task',
            {
                'title': 'Child work',
                'prompt': 'The whole brief, under a key nobody defined.',
            },
        )
    assert result.get('isError') is True, result
    got = json.loads(result['content'][0]['text'])
    assert 'error' in got, got
    assert "unknown field 'prompt'" in got['error'], got
    assert "goes in 'description'" in got['error'], got
