"""The in-task MCP server's protocol contract.

What the stdio server (``app/mcp_server.py``) owes every client, per
the MCP 2025-11-25 spec and Anthropic's tool-writing guidance:

* a tool that ran and failed answers with ``isError: true`` and text
  that says why;
* every tool's input schema is closed, and an argument the schema does
  not name is refused by name before the tool runs;
* ``initialize`` negotiates the protocol revision, reports the real
  version and gives a short server overview;
* a task is offered only the tools its launch facts allow
  (``app/mcp_tool_gates.py``), and a call to a hidden one is refused
  with the reason.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest

from app import mcp_server
from app.mcp_tool_gates import TaskContext, hidden_reason
from app.mcp_tool_schemas import TOOLS
from app.mcp_versions import LATEST_PROTOCOL_VERSION
from app.version import get_version

pytestmark = pytest.mark.unit

_GATED = {
    'vibe_seller_get_schedule_state',
    'vibe_seller_set_schedule_state',
    'vibe_seller_get_new_emails',
    'vibe_seller_register_finalize',
    'vibe_seller_declare_ad_task',
    'vibe_seller_sync_ad_tables',
    'vibe_seller_ads_call',
}


@pytest.fixture(autouse=True)
def _fresh_session(monkeypatch):
    monkeypatch.setattr(mcp_server, '_ALLOWED_TOOLS', None)
    monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', None, raising=False)
    monkeypatch.setitem(mcp_server._config, 'task_id', 't-1')
    monkeypatch.setattr('app.vision.is_fake', lambda: True)


def _payload(result: dict):
    return json.loads(result['content'][0]['text'])


def _names() -> set[str]:
    return {t['name'] for t in mcp_server._visible_tools()}


# ── isError ──────────────────────────────────────────────────────


async def test_a_refused_api_call_is_an_error_result_with_its_detail():
    detail = {'detail': 'register-finalize only applies to fanout schedules'}
    with patch(
        'app.mcp_server.call_api',
        new_callable=AsyncMock,
        side_effect=mcp_server.ApiError(400, detail),
    ):
        result = await mcp_server.handle_tool_call(
            'vibe_seller_set_task_error', {'error': 'browser never started'}
        )
    assert result['isError'] is True
    assert _payload(result) == detail


async def test_a_failure_inside_the_tool_is_an_error_result():
    with patch(
        'app.mcp_server.call_api',
        new_callable=AsyncMock,
        side_effect=RuntimeError('All connection attempts failed'),
    ):
        result = await mcp_server.handle_tool_call(
            'vibe_seller_set_task_error', {'error': 'x'}
        )
    assert result['isError'] is True
    assert _payload(result) == {'error': 'All connection attempts failed'}


async def test_a_success_is_not_marked_an_error():
    with patch(
        'app.mcp_server.call_api',
        new_callable=AsyncMock,
        return_value={'ok': True},
    ):
        result = await mcp_server.handle_tool_call(
            'vibe_seller_set_task_error', {'error': 'x'}
        )
    assert 'isError' not in result
    assert _payload(result) == {'ok': True}


async def test_call_api_raises_on_an_error_status(monkeypatch):
    """The HTTP status reaches the result: a 4xx body is not a success."""

    class _Resp:
        status_code = 400
        is_error = True
        text = ''

        @staticmethod
        def json():
            return {'detail': 'nope'}

    class _Client:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def post(self, *_a, **_kw):
            return _Resp()

    monkeypatch.setattr(mcp_server.httpx, 'AsyncClient', _Client)
    with pytest.raises(mcp_server.ApiError) as raised:
        await mcp_server.call_api('POST', '/api/x', {})
    assert raised.value.status == 400
    assert raised.value.body == {'detail': 'nope'}


async def test_an_unknown_tool_is_an_error_result():
    result = await mcp_server.handle_tool_call('vibe_seller_nope', {})
    assert result['isError'] is True
    assert 'Unknown tool' in _payload(result)['error']


# ── closed schemas, unknown arguments ───────────────────────────


@pytest.mark.parametrize('tool', TOOLS, ids=lambda t: t['name'])
def test_every_input_schema_is_closed(tool):
    assert tool['inputSchema']['additionalProperties'] is False


@pytest.mark.parametrize('tool', TOOLS, ids=lambda t: t['name'])
async def test_an_unknown_argument_is_refused_by_name(tool):
    args = {k: 'x' for k in tool['inputSchema'].get('required', [])}
    args['zz_invented'] = 'y'
    with patch(
        'app.mcp_server.call_api',
        new_callable=AsyncMock,
        side_effect=AssertionError('the tool ran with an unknown argument'),
    ):
        result = await mcp_server.handle_tool_call(tool['name'], args)
    assert result['isError'] is True, result
    said = _payload(result)['error']
    assert "unknown field 'zz_invented'" in said, said
    for accepted in tool['inputSchema'].get('properties', {}):
        assert accepted in said, (accepted, said)
    assert 'Nothing ran' in said, said


async def test_every_unknown_argument_is_named_at_once():
    with patch('app.mcp_server.call_api', new_callable=AsyncMock) as api:
        result = await mcp_server.handle_tool_call(
            'vibe_seller_create_task',
            {'title': 't', 'prompt': 'the brief', 'store': 'acme'},
        )
    api.assert_not_called()
    said = _payload(result)['error']
    assert "unknown fields 'prompt', 'store'" in said, said
    assert "goes in 'description'" in said, said
    assert "goes in 'store_id'" in said, said


async def test_a_nested_free_form_object_stays_open():
    """Only the top level is closed: ads_call's params carry the path's
    own query names."""
    with patch(
        'app.mcp_server.call_api',
        new_callable=AsyncMock,
        return_value={'result': []},
    ) as api:
        result = await mcp_server.handle_tool_call(
            'vibe_seller_ads_call',
            {'path': '/facts/rollup', 'params': {'anything': 1}},
        )
    assert 'isError' not in result, result
    assert api.await_args.args[2]['params'] == {'anything': 1}


# ── initialize ───────────────────────────────────────────────────


async def _initialize(version) -> dict:
    response = await mcp_server.handle_request({
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'initialize',
        'params': {'protocolVersion': version, 'capabilities': {}},
    })
    return response['result']


async def test_initialize_echoes_a_supported_protocol_version():
    assert (await _initialize('2025-06-18'))['protocolVersion'] == (
        '2025-06-18'
    )


async def test_initialize_answers_an_unknown_version_with_its_latest():
    got = await _initialize('2099-01-01')
    assert got['protocolVersion'] == LATEST_PROTOCOL_VERSION


async def test_initialize_reports_the_running_version_and_an_overview():
    got = await _initialize(LATEST_PROTOCOL_VERSION)
    assert got['serverInfo'] == {
        'name': 'vibe-seller',
        'version': get_version(),
    }
    assert got['instructions'] == mcp_server.INSTRUCTIONS
    assert 0 < len(got['instructions']) <= 1024


async def test_the_skill_session_gets_the_skill_overview(monkeypatch):
    monkeypatch.setattr(
        mcp_server, '_ALLOWED_TOOLS', {'vibe_seller_list_skills'}
    )
    got = await _initialize(LATEST_PROTOCOL_VERSION)
    assert got['instructions'] == mcp_server.SKILL_INSTRUCTIONS


async def test_ping_and_notifications():
    pong = await mcp_server.handle_request({
        'jsonrpc': '2.0',
        'id': 7,
        'method': 'ping',
    })
    assert pong == {'jsonrpc': '2.0', 'id': 7, 'result': {}}
    for method in ('notifications/initialized', 'notifications/cancelled'):
        assert (
            await mcp_server.handle_request({
                'jsonrpc': '2.0',
                'method': method,
            })
            is None
        )


async def test_tools_call_over_the_wire_carries_is_error():
    response = await mcp_server.handle_request({
        'jsonrpc': '2.0',
        'id': 2,
        'method': 'tools/call',
        'params': {'name': 'vibe_seller_create_task', 'arguments': {}},
    })
    assert response['result']['isError'] is True


# ── launch-context gating ───────────────────────────────────────


def test_task_context_round_trips_through_its_argument():
    ctx = TaskContext(scheduled=True, store=True, fanout=False, ads_api=True)
    assert TaskContext.from_arg(ctx.to_arg()) == ctx


@pytest.mark.parametrize(
    'arg', ['scheduled=1', 'scheduled=1,store=0,fanout=0,ads_api=2', 'x=1']
)
def test_a_partial_or_unknown_context_is_refused(arg):
    with pytest.raises(ValueError):
        TaskContext.from_arg(arg)


def test_a_bad_context_argument_kills_the_session():
    with pytest.raises(SystemExit):
        mcp_server._configure(['--task-id', 't-1', '--task-context', 'x=1'])


def test_no_context_hides_nothing():
    assert _GATED <= _names()


def test_an_ad_hoc_store_less_task_sees_no_gated_tool(monkeypatch):
    monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', TaskContext())
    names = _names()
    assert names & _GATED == set(), names & _GATED
    # The tools every task needs stay.
    assert {
        'vibe_seller_set_task_result',
        'vibe_seller_set_task_error',
        'vibe_seller_create_task',
        'vibe_seller_write_workspace_file',
    } <= names


def test_a_store_task_without_the_ads_api_does_its_ads_in_the_console(
    monkeypatch,
):
    monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', TaskContext(store=True))
    names = _names()
    assert {
        'vibe_seller_declare_ad_task',
        'vibe_seller_sync_ad_tables',
    } <= names
    assert 'vibe_seller_ads_call' not in names


def test_an_authorized_store_task_sees_the_ads_api(monkeypatch):
    monkeypatch.setattr(
        mcp_server, '_TASK_CONTEXT', TaskContext(store=True, ads_api=True)
    )
    assert 'vibe_seller_ads_call' in _names()


def test_a_store_scheduled_run_sees_its_cursor_tools(monkeypatch):
    monkeypatch.setattr(
        mcp_server, '_TASK_CONTEXT', TaskContext(scheduled=True, store=True)
    )
    names = _names()
    assert {
        'vibe_seller_get_schedule_state',
        'vibe_seller_set_schedule_state',
        'vibe_seller_get_new_emails',
    } <= names
    assert 'vibe_seller_register_finalize' not in names


def test_a_fanout_planner_sees_register_finalize(monkeypatch):
    monkeypatch.setattr(
        mcp_server, '_TASK_CONTEXT', TaskContext(scheduled=True, fanout=True)
    )
    names = _names()
    assert 'vibe_seller_register_finalize' in names
    assert 'vibe_seller_get_new_emails' not in names
    assert 'vibe_seller_declare_ad_task' not in names


@pytest.mark.parametrize('tool', sorted(_GATED))
async def test_a_hidden_tool_is_refused_with_its_reason(tool, monkeypatch):
    monkeypatch.setattr(mcp_server, '_TASK_CONTEXT', TaskContext())
    with patch('app.mcp_server.call_api', new_callable=AsyncMock) as api:
        result = await mcp_server.handle_tool_call(tool, {})
    api.assert_not_called()
    assert result['isError'] is True
    said = _payload(result)['error']
    assert said.startswith(f'{tool} is not available in this task: '), said


@pytest.mark.parametrize(
    ('facts', 'offered'),
    [
        ({}, set()),
        ({'ads_api': True}, {'vibe_seller_ads_call'}),
        (
            {'ads_workspace': True},
            {'vibe_seller_ads_workspace_call', 'vibe_seller_ads_upload'},
        ),
        (
            {'ads_api': True, 'ads_workspace': True},
            {
                'vibe_seller_ads_call',
                'vibe_seller_ads_workspace_call',
                'vibe_seller_ads_upload',
            },
        ),
    ],
)
def test_ads_service_tools_need_something_enabled(facts, offered):
    """Nothing enabled, nothing offered; the Ads API and the workspace
    each bring the tools behind them."""
    tools = (
        'vibe_seller_ads_call',
        'vibe_seller_ads_workspace_call',
        'vibe_seller_ads_upload',
    )
    ctx = TaskContext(store=True, **facts)
    assert {t for t in tools if hidden_reason(t, ctx) is None} == offered
    no_store = TaskContext(**facts)
    assert all(hidden_reason(t, no_store) for t in tools)
