"""E2E: the MCP workspace tools — ``workspace_file``, ``manage_skill``
and ``workspace_assistant``.

Companion to ``test_agent_mcp.py``; same mock-CLI lane (no model
credits) and the same skip guard. A SEPARATE FILE on purpose: the
e2e-mock-cli CI job names its test files explicitly.

These run against the server's REAL workspace: the same git-backed
tree the web UI's Workspace view edits. What they pin:

* ``workspace_file`` — write lands (and is committed, so history /
  version / reset work on the SAME commits a UI write produces);
  the tree lists only the editable roots; escapes are refused;
* ``manage_skill`` — a user-space skill's whole life over MCP, through
  the same routes the Skills view calls (reserved names refused),
  including the presigned archive import (begin_upload → PUT →
  import → get, installed as ``imported``);
* ``workspace_assistant`` — the per-user assistant chat loop. Under
  MOCK_CLI the assistant spawns the mock too (``app/ai/
  workspace_assistant.py`` takes the same test branch the task agent
  does), so the send → reply turn runs without model credits.
"""

import io
import logging
import os
import tarfile
import uuid

import httpx
import pytest

from app.agent_mcp.support import MAX_WAIT_SECONDS
from tests.e2e import e2e_helpers
from tests.e2e.own_server import owned_agent_stack
from tests.e2e.test_agent_mcp import McpClient

logger = logging.getLogger(__name__)

MOCK_CLI = os.environ.get('MOCK_CLI', '')
if not MOCK_CLI:
    pytest.skip(
        'MOCK_CLI not set — skipping MCP e2e tests. '
        'Run with: MOCK_CLI=tests/e2e/mock_cli.py ./start.sh 7777',
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    """This module turns the server-wide auth switch on, so it owns its
    server (see ``test_agent_mcp.own_stack``)."""
    with owned_agent_stack(
        tmp_path_factory,
        'agent-mcp-workspace',
        env={'MOCK_CLI': MOCK_CLI, 'VISION_FAKE': '1'},
    ) as server:
        yield server


SKILL_SLUG = 'mcp-e2e-skill'


# ── Fixtures ────────────────────────────────────────


@pytest.fixture(scope='module')
def api_token(api_client):
    """A minted token, with auth ON for the module (mirrors
    test_agent_mcp)."""
    resp = api_client.put(
        f'{e2e_helpers.BASE_URL}/api/settings', json={'auth_required': 'true'}
    )
    resp.raise_for_status()

    created = api_client.post(
        f'{e2e_helpers.BASE_URL}/api/auth/tokens',
        json={'name': 'e2e-mcp-workspace', 'expires_in_days': 1},
    )
    created.raise_for_status()
    body = created.json()
    try:
        yield {'token': body['token'], 'id': body['id']}
    finally:
        api_client.delete(
            f'{e2e_helpers.BASE_URL}/api/auth/tokens/{body["id"]}'
        )
        api_client.put(
            f'{e2e_helpers.BASE_URL}/api/settings',
            json={'auth_required': 'false'},
        )


@pytest.fixture(scope='module')
def mcp(api_token) -> McpClient:
    client = McpClient(token=api_token['token'])
    yield client
    client.close()


# ── workspace_file ───────────────────────────────────


class TestWorkspaceFile:
    def test_tree_lists_only_the_editable_roots(self, mcp):
        listed = mcp.call_tool('workspace_file', action='tree')
        assert listed['ok'], listed['text']
        paths = [f['path'] for f in listed['data']['files']]
        assert paths, 'the workspace has no editable files at all'
        assert all(
            p.startswith(('knowledge/', 'stores/', '.claude/skills/'))
            for p in paths
        ), paths

        scoped = mcp.call_tool(
            'workspace_file', action='tree', prefix='knowledge'
        )
        assert scoped['ok'], scoped['text']
        assert all(
            f['path'].startswith('knowledge/') for f in scoped['data']['files']
        )

    def test_structured_has_the_workspace_sections(self, mcp):
        structured = mcp.call_tool('workspace_file', action='structured')
        assert structured['ok'], structured['text']
        assert 'skills' in structured['data']

    def test_write_read_history_version_reset(self, mcp):
        """The audited-edit loop: two writes, the git history between
        them, the old version at its commit, and a reset back to it.

        The contents are per-run, so the commits this test makes are
        distinguishable from any earlier run's.
        """
        path = 'knowledge/mcp-e2e-notes.md'
        v1 = f'first note {uuid.uuid4().hex}'
        v2 = f'second note {uuid.uuid4().hex}'

        written = mcp.call_tool(
            'workspace_file', action='write', path=path, content=v1
        )
        assert written['ok'], written['text']

        read = mcp.call_tool('workspace_file', action='read', path=path)
        assert read['ok'], read['text']
        assert read['data']['content'] == v1
        # The paged-read contract (M6): a whole small file is one page
        # with no continuation.
        assert read['data']['total_chars'] == len(v1)
        assert read['data']['next_offset'] is None

        history = mcp.call_tool(
            'workspace_file', action='history', path=path, max_count=20
        )
        assert history['ok'], history['text']
        commits = history['data']['commits']
        assert commits, 'the write was not committed to the history'
        first_sha = commits[0]['sha']
        assert commits[0]['message']

        mcp.call_tool('workspace_file', action='write', path=path, content=v2)
        read2 = mcp.call_tool('workspace_file', action='read', path=path)
        assert read2['data']['content'] == v2

        # The version at the first write's commit is the first note —
        # the audit trail a UI write produces, readable over MCP.
        version = mcp.call_tool(
            'workspace_file',
            action='version',
            path=path,
            commit=first_sha,
        )
        assert version['ok'], version['text']
        assert version['data']['content'] == v1

        reset = mcp.call_tool(
            'workspace_file', action='reset', path=path, commit=first_sha
        )
        assert reset['ok'], reset['text']
        after = mcp.call_tool('workspace_file', action='read', path=path)
        assert after['data']['content'] == v1

        # Leave the tree as it was found.
        deleted = mcp.call_tool('workspace_file', action='delete', path=path)
        assert deleted['ok'], deleted['text']

    def test_escapes_and_outside_paths_are_refused(self, mcp):
        for bad in (
            'CLAUDE.md',
            'tasks/t.md',
            'data/db.sqlite',
            'knowledge/../CLAUDE.md',
            '/etc/passwd',
            'knowledge\\..\\x',
        ):
            refused = mcp.call_tool('workspace_file', action='read', path=bad)
            assert not refused['ok'], bad

    def test_write_without_content_is_rejected(self, mcp):
        refused = mcp.call_tool(
            'workspace_file', action='write', path='knowledge/x.md'
        )
        assert not refused['ok']
        assert 'content' in refused['text']

    def test_unknown_action_is_rejected(self, mcp):
        # Refused by the dispatcher's schema validation (isError),
        # naming the bad value and the valid choices.
        reason = mcp.call_tool_rejected('workspace_file', action='chmod')
        assert 'chmod' in reason
        assert 'read' in reason


# ── manage_skill ─────────────────────────────────────


class TestManageSkill:
    @pytest.fixture(autouse=True)
    def _clean_slug(self, mcp):
        """Delete a leftover skill from an earlier (crashed) run so the
        create below is deterministic; delete again after the test."""
        mcp.call_tool('manage_skill', action='delete', slug=SKILL_SLUG)
        yield
        mcp.call_tool('manage_skill', action='delete', slug=SKILL_SLUG)

    def test_create_get_update_delete(self, mcp):
        created = mcp.call_tool(
            'manage_skill',
            action='create',
            name=SKILL_SLUG,
            description='MCP e2e scratch skill',
        )
        assert created['ok'], created['text']
        assert created['data']['path'] == f'.claude/skills/{SKILL_SLUG}'

        listed = mcp.call_tool('manage_skill', action='list')
        assert listed['ok'], listed['text']
        entry = next(
            s for s in listed['data']['skills'] if s['slug'] == SKILL_SLUG
        )
        assert entry['source'] == 'custom'

        got = mcp.call_tool('manage_skill', action='get', slug=SKILL_SLUG)
        assert got['ok'], got['text']
        assert 'MCP e2e scratch skill' in got['data']['skill_md']
        assert got['data']['files'], got['data']

        updated = mcp.call_tool(
            'manage_skill',
            action='update',
            slug=SKILL_SLUG,
            skill_md=(
                '---\n'
                f'name: {SKILL_SLUG}\n'
                'description: v2\n'
                '\n'
                '# Scratch skill\n\n'
                'Revised body.\n'
            ),
            files={'helper.py': 'print("helper")\n'},
        )
        assert updated['ok'], updated['text']

        got2 = mcp.call_tool('manage_skill', action='get', slug=SKILL_SLUG)
        assert 'Revised body.' in got2['data']['skill_md']
        assert (
            f'.claude/skills/{SKILL_SLUG}/helper.py' in (got2['data']['files'])
        )

        deleted = mcp.call_tool(
            'manage_skill', action='delete', slug=SKILL_SLUG
        )
        assert deleted['ok'], deleted['text']
        assert deleted['data']['status'] == 'deleted'

        gone = mcp.call_tool('manage_skill', action='get', slug=SKILL_SLUG)
        assert not gone['ok']
        assert 'not found' in gone['text'].lower()

    def test_archive_upload_import_get(self, mcp):
        """The journey the UI's 「让助手从URL安装」 story mirrors for
        external agents: begin_upload → PUT an archive of a skill dir
        (text + BINARY + exec script) → import → get. The byte-level
        contract is pinned workflow-tier (test_wf_agent_mcp_upload);
        here the whole door must work over the REAL server end to end
        and the skill must land as ``imported``."""
        slug = 'mcp-e2e-upload-skill'
        # non-text payload: byte-identity is pinned workflow-tier, here
        # presence + import classification is the point
        blob = bytes(range(256))
        md = (
            b'---\nname: MCP E2E Upload Skill\ndescription: upload e2e\n'
            b'---\n# MCP E2E Upload Skill\n'
        )
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w:gz') as tar:
            for name, data in (
                (f'{slug}/SKILL.md', md),
                (f'{slug}/assets/icon.bin', blob),
                (f'{slug}/scripts/run.sh', b'#!/bin/sh\necho hi\n'),
            ):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o755 if name.endswith('.sh') else 0o644
                tar.addfile(info, io.BytesIO(data))

        mcp.call_tool('manage_skill', action='delete', slug=slug)
        try:
            minted = mcp.call_tool('manage_skill', action='begin_upload')
            assert minted['ok'], minted['text']
            put = httpx.put(
                f'{e2e_helpers.BASE_URL}{minted["data"]["put_path"]}',
                content=buf.getvalue(),
                headers={'Content-Type': 'application/gzip'},
                timeout=30,
            )
            assert put.status_code == 200, put.text
            assert put.json()['format'] == 'tar.gz'

            imported = mcp.call_tool(
                'manage_skill',
                action='import',
                upload_id=minted['data']['upload_id'],
                origin_url='e2e archive',
            )
            assert imported['ok'], imported['text']
            assert imported['data']['slug'] == slug

            listed = mcp.call_tool('manage_skill', action='list')
            entry = next(
                s for s in listed['data']['skills'] if s['slug'] == slug
            )
            assert entry['source'] == 'imported'

            got = mcp.call_tool('manage_skill', action='get', slug=slug)
            assert got['ok'], got['text']
            assert 'upload e2e' in got['data']['skill_md']
            files = ' '.join(got['data']['files'])
            assert 'assets/icon.bin' in files
            assert 'scripts/run.sh' in files
        finally:
            mcp.call_tool('manage_skill', action='delete', slug=slug)

    def test_reserved_name_is_refused(self, mcp):
        refused = mcp.call_tool(
            'manage_skill', action='create', name='_builtin'
        )
        assert not refused['ok']
        assert 'reserved' in refused['text'].lower()

    def test_update_without_skill_md_is_rejected(self, mcp):
        refused = mcp.call_tool(
            'manage_skill', action='update', slug='anything'
        )
        assert not refused['ok']
        assert 'skill_md' in refused['text']


# ── workspace_assistant ──────────────────────────────


class TestWorkspaceAssistant:
    def test_status_and_stop_when_idle(self, mcp):
        status = mcp.call_tool('workspace_assistant', action='status')
        assert status['ok'], status['text']
        assert status['data']['running'] is False
        assert 'last_reply' in status['data']

        stopped = mcp.call_tool('workspace_assistant', action='stop')
        assert stopped['ok'], stopped['text']
        assert stopped['data']['ok'] is False
        assert 'No assistant session' in stopped['data']['note']

    def test_send_returns_the_reply(self, mcp):
        """One assistant turn, end to end. Under MOCK_CLI the assistant
        runs the mock CLI (the same test branch the task agent takes),
        whose result text is the deterministic reply."""
        sent = mcp.call_tool(
            'workspace_assistant',
            action='send',
            message='Tidy the knowledge notes.',
            # The longest wait the tool allows; the mock reply lands
            # well inside it.
            wait_seconds=MAX_WAIT_SECONDS,
        )
        assert sent['ok'], sent['text']
        data = sent['data']
        assert data['ok'] is True
        assert data['done'] is True, data
        assert data['timed_out'] is False
        assert data['reply'], data

        # The manager's own state is the independent check.
        status = mcp.call_tool('workspace_assistant', action='status')
        assert status['data']['running'] is False
        assert status['data']['last_reply'] == data['reply']

    def test_two_turns_share_one_live_process(self, mcp):
        """The real CLI lifecycle, end to end: the assistant's process
        survives its turn (the mock now models it, the old one exited),
        ``running`` means BUSY and ``alive`` the live process, and the
        second send is answered by the SAME session — the turn counter
        is process-local, so a '(turn 2)' reply is only possible
        without a restart."""
        try:
            # Cold start as THIS test's own precondition — an earlier
            # test's session may still be alive.
            mcp.call_tool('workspace_assistant', action='stop')

            first = mcp.call_tool(
                'workspace_assistant',
                action='send',
                message='Tidy the knowledge notes.',
                wait_seconds=MAX_WAIT_SECONDS,
            )
            assert first['ok'], first['text']
            d1 = first['data']
            assert d1['done'] is True, d1
            assert 'turn 1' in (d1['reply'] or ''), d1
            assert d1['running'] is False  # the reply is in — not busy
            assert d1['alive'] is True  # the process lives on

            second = mcp.call_tool(
                'workspace_assistant',
                action='send',
                message='And the store notes too.',
                wait_seconds=MAX_WAIT_SECONDS,
            )
            assert second['ok'], second['text']
            d2 = second['data']
            assert d2['done'] is True, d2
            assert 'turn 2' in (d2['reply'] or ''), d2
            assert d2['running'] is False
            assert d2['alive'] is True

            status = mcp.call_tool('workspace_assistant', action='status')
            assert status['data']['running'] is False
            assert status['data']['alive'] is True
            assert status['data']['last_reply'] == d2['reply']
        finally:
            # Don't leave the user's assistant session holding a
            # concurrency permit for the rest of the run.
            mcp.call_tool('workspace_assistant', action='stop')

        status = mcp.call_tool('workspace_assistant', action='status')
        assert status['data']['running'] is False
        assert status['data']['alive'] is False

    def test_empty_message_is_rejected(self, mcp):
        refused = mcp.call_tool(
            'workspace_assistant', action='send', message='   '
        )
        assert not refused['ok']
        assert 'message' in refused['text']

    def test_unknown_action_is_rejected(self, mcp):
        # Refused by the dispatcher's schema validation (isError),
        # naming the bad value and the valid choices.
        reason = mcp.call_tool_rejected('workspace_assistant', action='restart')
        assert 'restart' in reason
        assert 'send' in reason
