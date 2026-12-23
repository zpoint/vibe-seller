"""Unit test: MCP write_workspace_file tool."""

import json
from unittest.mock import AsyncMock, patch

import pytest

from app.mcp_server import handle_tool_call

pytestmark = pytest.mark.unit


class TestWriteWorkspaceFile:
    @pytest.mark.asyncio
    async def test_calls_workspace_api(self):
        """write_workspace_file calls PUT /api/workspace/file."""
        with patch(
            'app.mcp_server.call_api',
            new_callable=AsyncMock,
            return_value={'path': 'stores/test/CATALOG.md', 'status': 'ok'},
        ) as mock_api:
            result = await handle_tool_call(
                'vibe_seller_write_workspace_file',
                {
                    'path': 'stores/test/CATALOG.md',
                    'content': '# Catalog\n| File | Summary |\n',
                },
            )
            mock_api.assert_awaited_once_with(
                'PUT',
                '/api/workspace/file?path=stores/test/CATALOG.md',
                {'content': '# Catalog\n| File | Summary |\n'},
            )
            assert 'isError' not in result
            data = json.loads(result['content'][0]['text'])
            assert data['status'] == 'ok'

    @pytest.mark.asyncio
    async def test_returns_error_on_failure(self):
        """API error → an isError result naming the error."""
        with patch(
            'app.mcp_server.call_api',
            new_callable=AsyncMock,
            side_effect=Exception('Connection refused'),
        ):
            result = await handle_tool_call(
                'vibe_seller_write_workspace_file',
                {'path': 'bad/path', 'content': 'x'},
            )
            assert result['isError'] is True
            data = json.loads(result['content'][0]['text'])
            assert data['error'] == 'Connection refused'


class TestAppendAndEdit:
    @pytest.mark.asyncio
    async def test_append_calls_the_append_route(self):
        with patch(
            'app.mcp_server.call_api',
            new_callable=AsyncMock,
            return_value={'status': 'ok', 'line_count': 3},
        ) as mock_api:
            await handle_tool_call(
                'vibe_seller_append_workspace_file',
                {'path': 'knowledge/notes.md', 'content': '### New\nx'},
            )
        method, url, body = mock_api.await_args.args
        assert method == 'POST'
        assert url.startswith(
            '/api/workspace/file/append?path=knowledge/notes.md'
        )
        assert body == {'content': '### New\nx'}

    @pytest.mark.asyncio
    async def test_edit_calls_the_edit_route(self):
        with patch(
            'app.mcp_server.call_api',
            new_callable=AsyncMock,
            return_value={'status': 'ok'},
        ) as mock_api:
            await handle_tool_call(
                'vibe_seller_edit_workspace_file',
                {
                    'path': 'stores/acme/notes.md',
                    'old_string': 'margin: 40',
                    'new_string': 'margin: 35',
                },
            )
        method, url, body = mock_api.await_args.args
        assert method == 'POST'
        assert url.startswith(
            '/api/workspace/file/edit?path=stores/acme/notes.md'
        )
        assert body == {
            'old_string': 'margin: 40',
            'new_string': 'margin: 35',
            'replace_all': False,
        }
