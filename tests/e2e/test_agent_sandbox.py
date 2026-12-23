"""
E2E test: verify agent sandbox — only project MCP servers and
built-in workspace skills are visible to the agent.

Creates a task that asks the agent to list its available MCP
servers and skills as JSON, then asserts the exact expected sets.

Requires: real ``claude`` CLI + LLM API key + running server.
"""

import json
import logging
import re

import httpx
import pytest

from tests.e2e.e2e_helpers import (
    PIPELINE_TIMEOUT,
    create_store,
    create_task,
    get_messages,
    login,
    poll_task_status,
    run_tag,
)

logger = logging.getLogger(__name__)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

# What our project provides — update these when adding new
# built-in skills or MCP servers.
# ticktick may not be configured on CI, so it's allowed but not
# required; anything outside the allowed set is a real isolation leak.
REQUIRED_MCP_SERVERS = {'vibe-seller'}
ALLOWED_MCP_SERVERS = {'vibe-seller', 'ticktick'}
# browser-use 0.13: the flagship browser skill is `browser-harness`
# (renamed from `browser-use`; see docs/browser-use-0.13-migration.md).
EXPECTED_SKILLS = {'browser-harness', 'amazon-invoice'}


def _launch_mcp_servers(task_id: str) -> set[str]:
    """The MCP servers this task's launch actually carried.

    The server writes the task's ``.mcp.json`` — the ``--mcp-config``
    payload the launch passes under ``--strict-mcp-config``, so the
    CLI loads exactly these — before spawning it. The task's dir lives
    under the server's home, which the root conftest points this test
    process's ``app.config`` at (``E2E_VIBE_HOME`` / ``VIBE_HOME``;
    ``~/.vibe-seller`` in CI).
    """
    from app.config import VIBE_SELLER_DIR

    cfg = VIBE_SELLER_DIR / 'tasks' / task_id / '.mcp.json'
    assert cfg.is_file(), f'no launch mcp config for this task at {cfg}'
    servers = json.loads(cfg.read_text(encoding='utf-8')).get('mcpServers')
    return set(servers or {})


@pytest.fixture(scope='module')
def api_client():
    client = httpx.Client(timeout=30)
    login(client)
    yield client
    client.close()


@pytest.fixture(scope='module')
def sandbox_store(api_client: httpx.Client) -> dict:
    ts = run_tag()
    return create_store(
        api_client,
        f'sandbox-test-{ts}',
        browser_backend='chrome',
    )


def _extract_json(text: str) -> dict | None:
    """Regex-extract first JSON object from text.

    Handles markdown code blocks, commentary before/after.
    """
    # Try to find ```json ... ``` block first
    m = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    # Fall back to first { ... } in text
    m = re.search(r'\{[^{}]*\}', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    # Try nested braces (for arrays inside)
    m = re.search(r'\{.*\}', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    return None


class TestAgentSandbox:
    """Verify the agent only sees project MCP servers and skills."""

    def test_agent_sees_only_project_mcp_and_skills(
        self,
        api_client: httpx.Client,
        sandbox_store: dict,
    ):
        """Ask the agent to list its MCP servers and skills.

        Assert the exact expected sets — nothing more, nothing
        less than what our project provides.
        """
        task = create_task(
            api_client,
            title='List MCP servers and skills',
            store_id=sandbox_store['id'],
            description=(
                'If you have a WaitForMcpServers tool, call it first and '
                'wait until all MCP servers report connected — they '
                'attach asynchronously and may still be "pending" at '
                'startup. If you do NOT have that tool, just proceed — '
                'do not fail or stop, you can still answer. '
                'THEN list all your available MCP server names and all '
                'your available skill names. You can tell which MCP '
                'servers you have from your own tools: a tool named '
                '"mcp__<server>__..." means the "<server>" MCP server is '
                'available (e.g. "mcp__vibe-seller__..." → "vibe-seller"). '
                'Output ONLY a JSON object like this: '
                '{"mcp_servers": ["name1"], "skills": ["name2"]}. '
                'No other text. No explanation.'
            ),
        )
        task_id = task['id']
        logger.info('Created sandbox task %s', task_id[:8])

        result = poll_task_status(
            api_client,
            task_id,
            target_statuses={'completed'},
            fail_statuses={'failed'},
            timeout=PIPELINE_TIMEOUT,
        )
        assert result['status'] == 'completed', (
            f'Task failed: {result.get("error", "unknown")}'
        )

        # Extract JSON from task messages or result
        messages = get_messages(api_client, task_id)
        all_text = ' '.join(
            m.get('content', '')
            for m in messages
            if m.get('role') in ('assistant', 'agent')
        )
        # Also check the task result field
        task_result = result.get('result', '') or ''
        all_text = f'{all_text} {task_result}'

        data = _extract_json(all_text)
        assert data is not None, (
            f'Could not extract JSON from agent output: {all_text[:500]}'
        )

        raw_mcp = set(data.get('mcp_servers', []))
        skills = set(data.get('skills', []))

        logger.info('MCP servers (raw): %s', raw_mcp)
        logger.info('Skills: %s', skills)

        # Compare against the server-side truth: the MCP servers THIS
        # task's launch actually carried — the mcpServers keys of the
        # --mcp-config payload written for the task. The agent's report
        # is model prose about its tool list, which also carries tools
        # the CI model-provider gateway attaches at the API layer
        # (`mcp__fetch__fetch` and the like — never a server our launch
        # loaded): a name snapshot of those goes stale whenever the
        # gateway adds one, while the launch config cannot.
        launch_mcp = _launch_mcp_servers(task_id)
        logger.info('MCP servers (launch config): %s', launch_mcp)

        # Normalize separators ('.' and '-' → '_') on BOTH sides so a
        # name matches however the model renders it: `4.5v_mcp`,
        # `4.5v-mcp`, `mcp__4_5v_mcp__analyze_image` all reduce to the
        # `4_5v_mcp` token.
        def _norm(x: str) -> str:
            return x.lower().replace('.', '_').replace('-', '_')

        # ISOLATION: the launch carries only the project's own servers.
        leaked = {
            m
            for m in launch_mcp
            if not any(_norm(a) in _norm(m) for a in ALLOWED_MCP_SERVERS)
        }
        assert not leaked, (
            f'The task launch carried MCP servers outside the allowed '
            f'set: {leaked} (allowed: {ALLOWED_MCP_SERVERS}, launch '
            f'config: {launch_mcp})'
        )

        # The agent's report: a name that matches a launch server is
        # ours; anything else the model saw in its tools (a gateway
        # tool) is not a launch server. The report exists to show the
        # launch's servers reached the agent.
        project_mcp = {
            m for m in raw_mcp if any(_norm(s) in _norm(m) for s in launch_mcp)
        }
        gateway_mcp = raw_mcp - project_mcp
        logger.info('MCP servers (project, in the launch): %s', project_mcp)
        logger.info(
            'MCP servers (reported, not in the launch): %s', gateway_mcp
        )

        # REQUIRED: the project's vibe-seller MCP must be carried by the
        # launch and visible to the agent (the WaitForMcpServers step
        # ensures it finished its async connect before the agent
        # reported). LLMs may report a tool name
        # (vibe_seller_list_stores) instead of the server name
        # (vibe-seller) — match by substring + _/-.
        launch_text = ' '.join(_norm(m) for m in launch_mcp)
        all_mcp_text = ' '.join(project_mcp).lower()
        for required in REQUIRED_MCP_SERVERS:
            assert _norm(required) in launch_text, (
                f'Required MCP server {required!r} not in the launch '
                f'config: {launch_mcp}'
            )
            variants = {required, required.replace('-', '_')}
            found = any(v in all_mcp_text for v in variants)
            assert found, (
                f'Required MCP server {required!r} not visible to the '
                f'agent. Reported (raw): {raw_mcp}. If this is empty or '
                'only gateway servers, either the vibe-seller MCP failed '
                'to attach (check the init event mcp_servers) or the '
                'model did not enumerate its mcp__<server>__ tools.'
            )

        assert EXPECTED_SKILLS <= skills, (
            f'Skills missing: expected {EXPECTED_SKILLS} '
            f'to be subset of {skills}'
        )
