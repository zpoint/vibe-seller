"""The "what it is doing now" line a chat is given about a task."""

import json
from types import SimpleNamespace

import pytest

from app.chat_channels.ledger import latest_step

pytestmark = pytest.mark.unit


class _LastMessage:
    """A database whose newest message of the task is *row*."""

    def __init__(self, role: str, content: str):
        self.row = (role, content)

    async def execute(self, _query):
        return SimpleNamespace(first=lambda: self.row)


def _call(tool: str, **given) -> str:
    return json.dumps({'tool': tool, 'input': given})


@pytest.mark.parametrize(
    ('role', 'content', 'step'),
    [
        (
            'tool_use',
            _call('Bash', command='curl x', description='Run the export'),
            'Run the export',
        ),
        ('assistant', 'Reading the orders.', 'Reading the orders.'),
        (
            'tool_use',
            _call(
                'mcp__vibe-seller__vibe_seller_append_workspace_file',
                path='stores/acme/notes.md',
                content='x',
            ),
            '',
        ),
        (
            'tool_use',
            _call(
                'mcp__vibe-seller__vibe_seller_create_task',
                description='A long brief for a sub-task',
            ),
            '',
        ),
        ('tool_use', _call('ToolSearch', query='select:x'), ''),
    ],
    ids=['described', 'prose', 'bookkeeping', 'own-tool', 'no-words'],
)
async def test_latest_step_is_words_or_nothing(role, content, step):
    task = SimpleNamespace(id='t1', todos=None)
    assert await latest_step(_LastMessage(role, content), task) == step
