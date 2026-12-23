"""A parent that creates a sub-task is told to end its turn.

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


async def _create(args: dict, api_result) -> dict:
    with patch(
        'app.mcp_server.call_api',
        new_callable=AsyncMock,
        side_effect=[api_result],
    ):
        got = await handle_tool_call('vibe_seller_create_task', args)
    return json.loads(got['content'][0]['text'])


async def test_a_created_subtask_says_end_your_turn():
    got = await _create(
        {'title': 'store-a work', 'store_id': 's-a', 'parent_task_id': 'p-1'},
        {'id': 'c-1', 'status': 'running'},
    )
    assert got['id'] == 'c-1'
    assert got['next'] == SUBTASK_NEXT
    assert 'end your turn' in SUBTASK_NEXT


async def test_a_top_level_task_has_no_subtask_note():
    got = await _create(
        {'title': 'store-a work', 'store_id': 's-a'},
        {'id': 't-1', 'status': 'running'},
    )
    assert 'next' not in got


async def test_a_refused_subtask_has_no_note():
    # The refusal is the whole answer — nothing was created.
    got = await _create(
        {'title': 'nested', 'store_id': 's-a', 'parent_task_id': 'c-1'},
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
