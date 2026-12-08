"""Workflow tests for the presigned attachment uploads (M8), real HTTP.

A model retyping base64 truncates it (measured twice in M7's live
runs) — the upload URL is the channel that cannot corrupt. What
these pin, through the real tool dispatcher, routes and app:

* the happy path end to end: ``upload_file`` mints a signed ``PUT``
  URL, a CREDENTIAL-LESS client streams the bytes, and
  ``create_task``/``send_message`` land the file in the task
  workspace byte-identical (same route the base64 path uses);
* every refusal the reviewer's bar names: tampered signature,
  expired URL, a body over its declaration, reuse, another user;
* the sha256 guard on the base64 path: a mismatching hash is an
  actionable refusal, not a silently stored corrupt file.
"""

import base64
import hashlib
from pathlib import Path
import shutil

import httpx
from httpx import ASGITransport, AsyncClient
import pytest

from app import attachment_uploads
from app.main import app
from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.test_wf_agent_mcp import call_tool, make_store

pytestmark = pytest.mark.workflow

_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'
_FIXTURES = Path(__file__).parents[1] / 'unit' / 'fixtures'


@pytest.fixture
def att_staging(tmp_path, monkeypatch):
    """Attachment-upload staging isolated to the test's tmp dir."""
    staging = tmp_path / 'att-uploads'
    monkeypatch.setattr(attachment_uploads, '_uploads_dir', lambda: staging)
    return staging


async def _plain_put(url: str, content: bytes) -> httpx.Response:
    """A token-less PUT of a tool-issued URL, through the real app —
    exactly what an agent's shell does with the ``put_url``."""
    path = url.split('http://test', 1)[-1]
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url='http://test',
        trust_env=False,
    ) as plain:
        return await plain.put(path, content=content)


async def _mint(client, filename, size, mime='application/pdf'):
    """``upload_file`` over MCP; returns the tool's result."""
    out, envelope = await call_tool(
        client,
        'upload_file',
        {
            'filename': filename,
            'mime_type': mime,
            'size': size,
        },
    )
    assert envelope['isError'] is False, out
    return out


class TestHappyPath:
    async def test_upload_then_create_task_lands_the_file_intact(
        self, admin_client, install_fake_agent, att_staging
    ):
        pdf_bytes = (_FIXTURES / 'mcp_sample.pdf').read_bytes()
        minted = await _mint(admin_client, 'report.pdf', len(pdf_bytes))
        response = await _plain_put(minted['put_url'], pdf_bytes)
        assert response.status_code == 200, response.text
        staged = response.json()
        assert staged['sha256'] == hashlib.sha256(pdf_bytes).hexdigest()

        store_id = await make_store(admin_client, 'Upload Store')
        created, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'title': 'Summarize the report',
                'store_id': store_id,
                'attachment_uploads': [minted['upload_id']],
            },
        )
        assert envelope['isError'] is False, created
        task_id = created['task_id']
        await wait_for_task(admin_client, task_id)
        try:
            # THE point: the bytes the shell PUT are the bytes in the
            # task workspace — no model retyping in between.
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            by_name = {f['name'] for f in listed['files']}
            assert 'uploads/report.pdf' in by_name, by_name
            read, _ = await call_tool(
                admin_client,
                'task_files',
                {
                    'task_id': task_id,
                    'action': 'read',
                    'path': 'uploads/report.pdf',
                },
            )
            assert base64.b64decode(read['blob']) == pdf_bytes
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_upload_then_send_message_delivers_the_file(
        self, admin_client, install_fake_agent, att_staging
    ):
        pdf_bytes = (_FIXTURES / 'mcp_sample.pdf').read_bytes()
        minted = await _mint(admin_client, 'report.pdf', len(pdf_bytes))
        assert (
            await _plain_put(minted['put_url'], pdf_bytes)
        ).status_code == 200

        store_id = await make_store(admin_client, 'Upload Msg Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Waiting for a file', 'store_id': store_id},
        )
        task_id = created.json()['id']
        await install_fake_agent.wait_started(task_id)
        try:
            sent, envelope = await call_tool(
                admin_client,
                'send_message',
                {
                    'task_id': task_id,
                    'message': 'Here is the report I mentioned.',
                    'attachment_uploads': [minted['upload_id']],
                },
            )
            assert envelope['isError'] is False, sent
            # The consumed upload cannot be reused.
            again, envelope = await call_tool(
                admin_client,
                'send_message',
                {
                    'task_id': task_id,
                    'message': 'again',
                    'attachment_uploads': [minted['upload_id']],
                },
            )
            assert envelope['isError'] is True
            assert 'consumed' in again.get('error', '')
        finally:
            await admin_client.post(f'/api/tasks/{task_id}/agent/stop')
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)


class TestPutRefusals:
    async def _minted(self, admin_client, size=4):
        return await _mint(admin_client, 'x.bin', size)

    async def test_a_tampered_signature_is_refused(
        self, admin_client, att_staging
    ):
        minted = await self._minted(admin_client)
        tampered = minted['put_url'].replace('sig=', 'sig=0')
        assert (await _plain_put(tampered, b'data')).status_code == 403

    async def test_an_expired_url_is_refused(self, admin_client, att_staging):
        real_time = attachment_uploads.time.time
        attachment_uploads.time.time = lambda: real_time() - 3600
        try:
            minted = await self._minted(admin_client)
        finally:
            attachment_uploads.time.time = real_time
        assert (await _plain_put(minted['put_url'], b'data')).status_code == 403

    async def test_a_body_over_its_declaration_is_cut(
        self, admin_client, att_staging
    ):
        minted = await self._minted(admin_client, size=4)
        response = await _plain_put(minted['put_url'], b'way more than 4')
        assert response.status_code == 413
        # The route's Content-Length precheck answers first when the
        # client declares honestly; either way the refusal names the
        # declared size and says to re-mint.
        assert '4' in response.text
        assert 'mint a new URL' in response.text

    async def test_a_body_under_its_declaration_is_refused(
        self, admin_client, att_staging
    ):
        minted = await self._minted(admin_client, size=100)
        response = await _plain_put(minted['put_url'], b'short')
        assert response.status_code == 413
        assert 'minted for 100' in response.text

    async def test_a_url_is_single_use(self, admin_client, att_staging):
        minted = await self._minted(admin_client)
        assert (await _plain_put(minted['put_url'], b'data')).status_code == 200
        assert (await _plain_put(minted['put_url'], b'data')).status_code == 403

    async def test_another_users_cookie_cannot_put(
        self, admin_client, member_client, att_staging
    ):
        """Without a signature, the ordinary auth flow runs — and a
        different user's cookie is refused for an upload that is not
        theirs."""
        minted = await self._minted(admin_client)
        path = minted['put_url'].split('http://test', 1)[-1].split('?')[0]
        response = await member_client.put(path, content=b'data')
        assert response.status_code == 403
        assert 'another user' in response.text

    async def test_the_admins_own_cookie_can_put(
        self, admin_client, att_staging
    ):
        """The cookie path works for the minting user too (the UI's
        flow would use it)."""
        minted = await self._minted(admin_client)
        path = minted['put_url'].split('http://test', 1)[-1].split('?')[0]
        response = await admin_client.put(path, content=b'data')
        assert response.status_code == 200


class TestBase64Sha256OverMcp:
    async def test_a_mismatching_hash_is_an_actionable_refusal(
        self, admin_client, install_fake_agent, att_staging
    ):
        encoded = base64.b64encode(b'pdf!').decode()
        out, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'title': 'Should be refused',
                'attachments': [
                    {
                        'filename': 'report.pdf',
                        'mime_type': 'application/pdf',
                        'content_base64': encoded,
                        'sha256': 'f' * 64,
                    }
                ],
            },
        )
        assert envelope['isError'] is True
        assert 'sha256' in out['error']
        assert hashlib.sha256(b'pdf!').hexdigest()[:16] in out['error']
        assert 'upload_file' in out['error']

    async def test_a_matching_hash_still_lands_the_file(
        self, admin_client, install_fake_agent, att_staging
    ):
        payload = b'pdf!'
        out, envelope = await call_tool(
            admin_client,
            'create_task',
            {
                'title': 'Hash-checked upload',
                'attachments': [
                    {
                        'filename': 'report.pdf',
                        'mime_type': 'application/pdf',
                        'content_base64': base64.b64encode(payload).decode(),
                        'sha256': hashlib.sha256(payload).hexdigest(),
                    }
                ],
            },
        )
        assert envelope['isError'] is False, out
        task_id = out['task_id']
        await wait_for_task(admin_client, task_id)
        try:
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            assert 'uploads/report.pdf' in {f['name'] for f in listed['files']}
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)
