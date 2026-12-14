"""While planning, an agent decides WHAT to do; it does not do it.

Observed in CI: a fanout schedule's planner called the live ads API
eight times and filed an ad-task declaration before writing its plan,
and overran its window doing so. Those tools run when the plan executes.

A task with no store never grows into one: its ads calls and
declarations are refused at call level in EVERY mode — planning was
already covered above, and auto mode was the gap (the server resolves
whatever store a storeless call names, so a refusal message was the
only thing standing).
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import ads_routing
from app.ai import tool_call_guards
from app.ai.claude_backend import AgentSession
from app.ai.claude_backend_utils import AUTO_APPROVE_CALLBACK
from app.ai.tool_call_guards import (
    ads_service_deny,
    planning_deny,
    storeless_ads_deny,
)

pytestmark = pytest.mark.unit

ADS_CALL = 'mcp__vibe-seller__vibe_seller_ads_call'
DECLARE = 'mcp__vibe-seller__vibe_seller_declare_ad_task'


@pytest.mark.parametrize('tool', [ADS_CALL, DECLARE])
def test_execution_tools_are_refused_while_planning(tool):
    s = SimpleNamespace(mode='plan_then_execute', _executing=False)
    deny = planning_deny(s, tool)
    assert deny and 'plan' in deny


@pytest.mark.parametrize(
    ('mode', 'executing'),
    [
        ('plan_then_execute', True),  # plan approved: now it executes
        ('auto', True),
        ('execute', True),
    ],
)
def test_they_run_once_executing(mode, executing):
    s = SimpleNamespace(mode=mode, _executing=executing)
    assert planning_deny(s, ADS_CALL) is None


def test_reading_tools_stay_open_while_planning():
    s = SimpleNamespace(mode='plan_then_execute', _executing=False)
    for tool in ('Read', 'Skill', 'mcp__vibe-seller__vibe_seller_list_stores'):
        assert planning_deny(s, tool) is None


def test_the_hook_refuses_it():
    s = AgentSession(task_id='planner', prompt='t', mode='plan_then_execute')
    sent = []
    s._send_hook_response = AsyncMock(
        side_effect=lambda rid, out: sent.append(out)
    )
    request = {
        'callback_id': AUTO_APPROVE_CALLBACK,
        'input': {
            'tool_name': ADS_CALL,
            'tool_input': {'path': '/facts/rollup', 'store': 'acme'},
        },
    }
    asyncio.run(s._handle_hook_callback('req', request))
    out = sent[0]['hookSpecificOutput']
    assert out['permissionDecision'] == 'deny'
    assert 'planning' in out['permissionDecisionReason']


class TestStorelessAdsCall:
    """A task with no store may plan, never call — in every mode.

    Planning already refuses these (``_EXECUTION_ONLY``); auto mode was
    the gap: a no-store orchestrator could call the API on any store's
    behalf, because the server resolves whatever store a storeless call
    names."""

    def _auto_storeless(self):
        ads_routing.remember('orchestrator', set(), has_store=False)
        return SimpleNamespace(
            task_id='orchestrator', mode='auto', _executing=True
        )

    @pytest.mark.parametrize('tool', [ADS_CALL, DECLARE])
    def test_an_auto_storeless_task_is_refused(self, tool):
        deny = storeless_ads_deny(self._auto_storeless(), tool)
        assert deny, tool
        assert 'no store' in deny
        # The message must carry both halves of the design: the skill
        # stays readable for planning, the data belongs to the stores.
        assert 'amazon-ads-api' in deny
        assert "each store's own task" in deny

    def test_a_store_task_keeps_the_tool_in_auto_mode(self):
        ads_routing.remember('store-task', set(), has_store=True)
        s = SimpleNamespace(task_id='store-task', mode='auto', _executing=True)
        assert storeless_ads_deny(s, ADS_CALL) is None

    def test_a_task_the_routing_never_saw_is_left_alone(self):
        s = SimpleNamespace(task_id='unknown-task', mode='auto')
        assert storeless_ads_deny(s, ADS_CALL) is None

    def test_a_planning_session_hears_the_planning_reason(self):
        """Both guards cover a plan-mode planner; planning's message is
        the one that names the plan, so it comes first."""
        ads_routing.remember('planner2', set(), has_store=False)
        s = SimpleNamespace(
            task_id='planner2', mode='plan_then_execute', _executing=False
        )
        reason = tool_call_guards.tool_call_deny(
            s,
            {
                'tool_name': ADS_CALL,
                'tool_input': {'path': '/facts/rollup', 'store': 'acme'},
            },
        )
        assert reason and 'planning' in reason

    def test_the_hook_refuses_an_auto_storeless_call(self):
        """The real hook path, end to end: the same callback the CLI
        sends for a tool call, answered with a deny."""
        ads_routing.remember('orchestrator2', set(), has_store=False)
        s = AgentSession(task_id='orchestrator2', prompt='t', mode='auto')
        sent = []
        s._send_hook_response = AsyncMock(
            side_effect=lambda rid, out: sent.append(out)
        )
        request = {
            'callback_id': AUTO_APPROVE_CALLBACK,
            'input': {
                'tool_name': ADS_CALL,
                'tool_input': {
                    'path': '/facts/rollup',
                    'store': 'acme',
                },
            },
        }
        asyncio.run(s._handle_hook_callback('req', request))
        out = sent[0]['hookSpecificOutput']
        assert out['permissionDecision'] == 'deny'
        assert 'no store' in out['permissionDecisionReason']


class TestAdsServiceBypass:
    """The ads service is reached only through vibe_seller_ads_call.

    Observed in CI: a planner refused the tool (planning) and the API
    skill (no store) found the service's port and `curl`-ed it directly.
    """

    def _host(self):
        return tool_call_guards._SERVICE_HOSTS[0]

    def test_curl_to_the_service_is_refused(self):
        cmd = f'curl -s "http://{self._host()}/facts/rollup?store_key=x"'
        deny = ads_service_deny('Bash', {'command': cmd})
        assert deny and 'vibe_seller_ads_call' in deny

    def test_wget_and_inline_code_reach_the_service_too(self):
        h = self._host()
        assert ads_service_deny('Bash', {'command': f'wget -qO- http://{h}/x'})
        assert ads_service_deny(
            'Bash',
            {
                'command': f'python -c "import requests; requests.get('
                f"'http://{h}/facts')\""
            },
        )

    def test_naming_the_host_without_requesting_it_passes(self):
        """The guard denies the REQUEST. Reading a store note that
        happens to quote the endpoint is not calling it — the old
        substring match blocked `grep` of prose that mentioned the URL."""
        h = self._host()
        assert (
            ads_service_deny('Bash', {'command': f'grep -rn {h} stores/'})
            is None
        )
        assert (
            ads_service_deny(
                'Bash', {'command': f'cat notes.md # {h} is the API'}
            )
            is None
        )
        assert (
            ads_service_deny('Bash', {'command': f'python parse_notes.py {h}'})
            is None
        )

    def test_other_commands_pass(self):
        # The stand-in URL must be one that is NEVER the ads service:
        # tests/conftest.py pins VIBE_ADS_SERVICE_URL to 127.0.0.1:9,
        # so a command touching THAT host is (correctly) denied here.
        assert (
            ads_service_deny(
                'Bash', {'command': 'curl -s http://127.0.0.1:10/'}
            )
            is None
        )
        assert ads_service_deny('Read', {'file_path': self._host()}) is None
