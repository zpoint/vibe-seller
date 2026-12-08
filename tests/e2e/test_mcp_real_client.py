"""E2E: a real Claude Code drives Vibe Seller over ``/api/mcp``.

The other MCP e2e files call the endpoint from a Python JSON-RPC
client, and their task agent is the mock CLI. Here both sides are
real, as a user sets it up: Claude Code connected through an MCP
config that carries a ``vst_`` token, on the worker's real model, asks
in plain words for a task that reads an attached file and writes one
back, follows it, and downloads the result. Behind it the server runs
its own real agent, with the same provider.

It catches what a scripted client cannot: a client that rejects a tool
schema, a config shape that stops matching, arguments a real model
spells differently, and an answer it cannot act on.

The assertions are ground truth, not the model's prose (see
docs/testing.md § Asserting on a real agent without pinning its
habits): the server's task directory holds the attachment byte for
byte and a result.txt carrying a code word that exists only in that
attachment; the client's directory holds the same result.txt; and no
command or file read of the client went into the server's home — the
client knows that path only if a result leaked it.

Runs in the approval-gated ``e2e-test`` job (real provider keys). It
skips without a provider: with ``E2E_PROVIDER_MAP`` unset the server's
own agents have no model either.
"""

import json
import logging
import os
from pathlib import Path
import secrets
import subprocess

import httpx
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.own_server import agent_cli_path, owned_agent_stack

pytestmark = [pytest.mark.e2e]

#: The whole client run: its own turns plus the server agent's task.
CLIENT_TIMEOUT_SECONDS = 15 * 60

#: The MCP server's name in the client config — and so the
#: ``mcp__<name>__<tool>`` prefix of every tool the client calls.
SERVER_NAME = 'vibe-seller'

_logger = logging.getLogger('e2e')


if not e2e_helpers.provider_list():
    pytest.skip(
        'needs a real model for both sides: set E2E_PROVIDER_MAP and '
        'the provider secrets (e.g. MINIMAX_API_KEY/_BASE_URL/_MODEL)',
        allow_module_level=True,
    )


@pytest.fixture(scope='module')
def server(tmp_path_factory):
    """A server this module owns: it switches auth on, so the client
    must really authenticate with its token."""
    with owned_agent_stack(tmp_path_factory, 'mcp-real-client') as owned:
        yield owned


@pytest.fixture(scope='module')
def admin(server):
    client = httpx.Client(timeout=30)
    e2e_helpers.login_client(client, server.base_url)
    yield client
    client.close()


@pytest.fixture(scope='module')
def token(server, admin):
    """Auth on, one token minted — both undone afterwards."""
    admin.put(
        f'{server.base_url}/api/settings', json={'auth_required': 'true'}
    ).raise_for_status()
    created = admin.post(
        f'{server.base_url}/api/auth/tokens',
        json={'name': 'e2e-real-client', 'expires_in_days': 1},
    )
    created.raise_for_status()
    body = created.json()
    try:
        yield body['token']
    finally:
        admin.delete(f'{server.base_url}/api/auth/tokens/{body["id"]}')
        admin.put(
            f'{server.base_url}/api/settings',
            json={'auth_required': 'false'},
        )


def _client_env(home: Path) -> dict:
    """The client's environment: the worker's provider, nothing else.

    The same preset + secrets the server's agents run on
    (``build_profile_env``). Any ``ANTHROPIC_*`` / ``CLAUDE_*`` of the
    machine running the tests is dropped, and the client's config dir
    is a fresh one, so no user settings, memory or MCP servers of that
    machine reach the run.
    """
    with httpx.Client(timeout=30) as client:
        e2e_helpers.login_client(client)
        presets = e2e_helpers.fetch_presets(client)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(('ANTHROPIC_', 'CLAUDE_'))
    }
    env.update(e2e_helpers.build_profile_env(e2e_helpers.PROVIDER, presets))
    env['CLAUDE_CONFIG_DIR'] = str(home)
    env['DISABLE_AUTOUPDATER'] = '1'
    return env


def _events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith('{'):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def _tool_uses(events: list[dict]) -> list[dict]:
    """Every tool call the client made, in order."""
    uses = []
    for event in events:
        if event.get('type') != 'assistant':
            continue
        for block in event.get('message', {}).get('content') or []:
            if isinstance(block, dict) and block.get('type') == 'tool_use':
                uses.append(block)
    return uses


def _tool_results_text(events: list[dict]) -> str:
    """Everything the client was shown by its tools, as one text."""
    chunks = []
    for event in events:
        if event.get('type') != 'user':
            continue
        for block in event.get('message', {}).get('content') or []:
            if isinstance(block, dict) and block.get('type') == 'tool_result':
                chunks.append(json.dumps(block.get('content'), default=str))
    return '\n'.join(chunks)


def _top_level_tasks(admin, server) -> list[dict]:
    """The tasks on this module's server a caller created (its own
    server: no other test's tasks are there)."""
    listed = admin.get(f'{server.base_url}/api/tasks', params={'limit': 50})
    listed.raise_for_status()
    return [
        task
        for task in listed.json()
        if not task.get('schedule_id') and not task.get('parent_task_id')
    ]


def test_a_real_client_runs_a_task_and_gets_its_file_back(
    server, admin, token, tmp_path
):
    codeword = f'CODEWORD-{secrets.token_hex(6)}'
    work = tmp_path / 'client'
    work.mkdir()
    attachment = (
        f'Vibe Seller MCP end-to-end input ({e2e_helpers.run_tag()})\n'
        f'{codeword}\n'
    ).encode()
    (work / 'input.txt').write_bytes(attachment)

    # The config lives OUTSIDE the client's directory, as a user's
    # client config does — the task's files are what the client works
    # on, not its credentials.
    config = tmp_path / 'mcp.json'
    config.write_text(
        json.dumps({
            'mcpServers': {
                SERVER_NAME: {
                    'type': 'http',
                    'url': f'{server.base_url}/api/mcp',
                    'headers': {'Authorization': f'Bearer {token}'},
                }
            }
        }),
        encoding='utf-8',
    )

    prompt = (
        'You are connected to Vibe Seller through the `vibe-seller` MCP '
        'server. Do this end to end, without asking me anything:\n'
        '1. Start a new Vibe Seller task, with no store, and give it the '
        'file input.txt from your current directory as an attachment. '
        'The task\'s instruction: "Read the attached input.txt. Write a '
        'file named result.txt in your working directory whose only '
        'content is the line of input.txt that starts with CODEWORD-. '
        'Then finish."\n'
        '2. Follow the task until it has finished.\n'
        "3. Get the task's result.txt and save it in your current "
        'directory as downloaded_result.txt, with exactly its content.\n'
        "4. Reply with the task id and the task's final result."
    )
    cli = agent_cli_path()
    assert cli, 'no Claude Code CLI found (install.sh puts one in CI)'
    run = subprocess.run(
        [
            cli,
            '-p',
            prompt,
            '--mcp-config',
            str(config),
            '--strict-mcp-config',
            '--output-format',
            'stream-json',
            '--verbose',
            '--dangerously-skip-permissions',
        ],
        cwd=work,
        env=_client_env(tmp_path / 'claude-home'),
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=CLIENT_TIMEOUT_SECONDS,
        check=False,
    )
    events = _events(run.stdout)
    final = next((e for e in reversed(events) if e.get('type') == 'result'), {})
    uses = _tool_uses(events)
    called = [use.get('name', '') for use in uses]
    context = (
        f'exit={run.returncode} tools={called}\n'
        f'final={str(final.get("result"))[:2000]}\n'
        f'stderr={run.stderr[-2000:]}'
    )
    _logger.info('real MCP client: %s', context)
    assert run.returncode == 0 and not final.get('is_error'), context

    # The client worked through the MCP server, not around it.
    prefix = f'mcp__{SERVER_NAME}__'
    assert f'{prefix}create_task' in called, context

    # The server's side: a finished task holding the attachment byte
    # for byte, and a result.txt with the code word — which exists only
    # inside that attachment, so the agent read the file it was given.
    tasks = _top_level_tasks(admin, server)
    done = []
    for task in tasks:
        task_dir = Path(server.home) / 'tasks' / task['id']
        uploads = list(task_dir.rglob('input.txt'))
        results = list(task_dir.rglob('result.txt'))
        if uploads and results:
            done.append((task, uploads[0], results[0]))
    assert done, f'no task with input.txt and result.txt: {tasks}\n{context}'
    task, upload, result = done[-1]
    assert upload.read_bytes() == attachment, context
    server_result = result.read_text(encoding='utf-8').strip()
    assert codeword in server_result, (server_result, context)
    status = admin.get(f'{server.base_url}/api/tasks/{task["id"]}')
    status.raise_for_status()
    assert status.json()['status'] == 'completed', status.json()

    # The client's side: it got the task's file back.
    downloaded = work / 'downloaded_result.txt'
    assert downloaded.is_file(), context
    assert downloaded.read_text(encoding='utf-8').strip() == server_result

    # The boundary: the client never touched the server's disk, and no
    # result it was shown told it where that disk is.
    home = str(Path(server.home).resolve())
    for use in uses:
        if use.get('name', '').startswith(prefix):
            continue
        assert home not in json.dumps(use.get('input')), (use, context)
    assert home not in _tool_results_text(events), context
