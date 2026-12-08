"""Workflow tests for the M6/M7 files core, over real HTTP.

What these pin (real dispatcher → real routes → real files):

* **paging**: a file is read to its END through pages of
  offset/read_limit — the response always states total_chars and
  next_offset, and the pages concatenate to the whole file;
* **signed downloads**: the URLs the tools hand out carry a
  short-lived signature scoped to user+task+path, so an agent's
  shell (no token) can run a plain GET; tamper, expiry, wrong task,
  wrong path and a gone user are all refused;
* **the file-content exception**: a file whose CONTENT contains an
  absolute host path reads back byte-identical (paths are rewritten
  in transcripts, results and notices — never in the bytes the
  caller asked for);
* **the outbound path rewrite**: a transcript that quotes the
  workspace path answers with the workspace-relative form.
"""

from datetime import UTC, datetime
from pathlib import Path
import shutil
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest

from app import signed_downloads
import app.agent_mcp.paging as paging_mod
from app.agent_mcp.paging import MAX_PAGE_CHARS
from app.main import app
from app.models.task_message import TaskMessage
from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import wait_for_task
from tests.workflow.test_wf_agent_mcp import call_tool, make_store

pytestmark = pytest.mark.workflow

MCP_PATH = '/api/mcp'
_TASKS_DIR = VIBE_SELLER_DIR / 'tasks'
_FIXTURES = Path(__file__).parents[1] / 'unit' / 'fixtures'


async def _plain_get(url: str) -> httpx.Response:
    """A token-less GET of a tool-issued URL, through the real app.

    The tool builds the absolute URL from the request's own base
    (``http://test`` under ASGI); an agent's shell hits the same
    path+query on the real host with no cookie and no bearer — which
    is exactly what this reproduces (a fresh client that carries no
    credentials at all).
    """
    path = url.split('http://test', 1)[-1]
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url='http://test',
        trust_env=False,
    ) as plain:
        return await plain.get(path)


async def _completed_task_with_files(
    client, files: dict, store_name: str = 'Files Core Store'
) -> str:
    """A completed task whose workspace carries *files* ({name: bytes})."""
    store_id = await make_store(client, store_name)
    created = await client.post(
        '/api/tasks',
        json={'title': 'Produces files', 'store_id': store_id},
    )
    task_id = created.json()['id']
    await wait_for_task(client, task_id)
    task_dir = _TASKS_DIR / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in files.items():
        target = task_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(payload, bytes):
            target.write_bytes(payload)
        else:
            # BYTES, not text mode: Windows text mode translates \n
            # to \r\n on write, and the read/paging contract must be
            # about the bytes on disk, not the platform's newline
            # convention (two round-1 Windows failures).
            target.write_bytes(payload.encode('utf-8'))
    return task_id


class TestPagedReads:
    async def test_a_file_is_read_to_its_end(
        self, admin_client, install_fake_agent
    ):
        body = ('quarterly numbers line\n' * 900)[:20_000]
        task_id = await _completed_task_with_files(
            admin_client, {'big.txt': body}
        )
        try:
            pages = []
            offset = 0
            while True:
                page, envelope = await call_tool(
                    admin_client,
                    'task_files',
                    {
                        'task_id': task_id,
                        'action': 'read',
                        'path': 'big.txt',
                        'offset': offset,
                        'read_limit': 6_000,
                    },
                )
                assert envelope['isError'] is False, page
                assert page['total_chars'] == 20_000
                pages.append(page['content'])
                if page['next_offset'] is None:
                    break
                offset = page['next_offset']
            # The pages concatenate to the WHOLE file — the silent
            # trim is gone; the contract says how to get the rest.
            assert ''.join(pages) == body
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_workspace_file_and_read_knowledge_page_the_same(
        self, admin_client, install_fake_agent, mock_workspace
    ):
        (mock_workspace.root / 'knowledge').mkdir(parents=True, exist_ok=True)
        (mock_workspace.root / 'knowledge' / 'long.md').write_bytes(
            b'ab' * 5_000
        )
        page, envelope = await call_tool(
            admin_client,
            'workspace_file',
            {
                'action': 'read',
                'path': 'knowledge/long.md',
                'offset': 100,
                'read_limit': 500,
            },
        )
        assert envelope['isError'] is False
        assert page['offset'] == 100
        assert page['content'] == 'ab' * 250
        assert page['total_chars'] == 10_000
        assert page['next_offset'] == 600

        knowledge, envelope = await call_tool(
            admin_client,
            'read_knowledge',
            {'path': 'knowledge/long.md', 'offset': 0, 'read_limit': 4_000},
        )
        assert envelope['isError'] is False
        assert knowledge['total_chars'] == 10_000
        assert knowledge['next_offset'] == 4_000


class TestSignedDownloads:
    """The M7 download credential, over real HTTP. An external
    agent's shell holds no token — the URLs the tools hand out carry
    a short-lived signature that IS the authorization for one plain
    GET of exactly the scoped user/task/path."""

    async def _pdf_task(self, admin_client, install_fake_agent) -> str:
        pdf_bytes = (_FIXTURES / 'mcp_sample.pdf').read_bytes()
        task_id = await _completed_task_with_files(
            admin_client,
            {'report.pdf': pdf_bytes, 'other.txt': 'x'},
            store_name=f'Signed Store {uuid.uuid4().hex[:6]}',
        )
        return task_id

    async def test_read_of_a_pdf_answers_a_signed_downloadable_url(
        self, admin_client, install_fake_agent
    ):
        """M7: the server does NOT parse documents — a PDF answers
        with a signed URL (plus its blob), and a plain unauthenticated
        GET of that URL returns the file's exact bytes."""
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            page, envelope = await call_tool(
                admin_client,
                'task_files',
                {'task_id': task_id, 'action': 'read', 'path': 'report.pdf'},
            )
            assert envelope['isError'] is False, page
            assert page['encoding'] == 'url'
            assert 'sig=' in page['url']
            assert page['url_expires_at']
            assert 'plain GET' in page['download_note']
            # No extracted text — parsing is the agent's job now.
            assert 'Widget Sales Report' not in page.get('content', '')

            # THE point: the agent's shell has no cookie or bearer.
            response = await _plain_get(page['url'])
            assert response.status_code == 200, response.text
            assert (
                response.content == (_FIXTURES / 'mcp_sample.pdf').read_bytes()
            )
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_the_list_action_signs_every_file(
        self, admin_client, install_fake_agent
    ):
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            listed, envelope = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            assert envelope['isError'] is False
            assert listed['url_expires_at']
            by_name = {f['name']: f for f in listed['files']}
            assert 'sig=' in by_name['report.pdf']['url']
            assert 'sig=' in by_name['other.txt']['url']

            response = await _plain_get(by_name['other.txt']['url'])
            assert response.status_code == 200
            assert response.content == b'x'
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_the_zip_url_is_signed_and_downloadable(
        self, admin_client, install_fake_agent
    ):
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            zipped, envelope = await call_tool(
                admin_client,
                'task_files',
                {'task_id': task_id, 'action': 'zip_url'},
            )
            assert envelope['isError'] is False
            assert 'sig=' in zipped['url']

            response = await _plain_get(zipped['url'])
            assert response.status_code == 200
            assert response.content[:2] == b'PK'
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_a_tampered_signature_is_refused(
        self, admin_client, install_fake_agent
    ):
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            url = next(
                f['url'] for f in listed['files'] if f['name'] == 'other.txt'
            )
            tampered = url.replace('sig=', 'sig=0')
            assert tampered != url

            response = await _plain_get(tampered)
            assert response.status_code == 403
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_a_signature_for_another_task_is_refused(
        self, admin_client, install_fake_agent
    ):
        """The signature is scoped to the TASK: a URL minted for one
        task's file cannot fetch another task's bytes, even
        unexpired."""
        first = await self._pdf_task(admin_client, install_fake_agent)
        second = await self._pdf_task(admin_client, install_fake_agent)
        try:
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': first}
            )
            url = next(
                f['url'] for f in listed['files'] if f['name'] == 'other.txt'
            )
            # Same signature, the OTHER task's route.
            wrong_task = url.replace(f'/tasks/{first}/', f'/tasks/{second}/')
            assert (await _plain_get(wrong_task)).status_code == 403
        finally:
            shutil.rmtree(_TASKS_DIR / first, ignore_errors=True)
            shutil.rmtree(_TASKS_DIR / second, ignore_errors=True)

    async def test_a_signature_for_one_file_does_not_open_another(
        self, admin_client, install_fake_agent
    ):
        """The signature is scoped to the PATH: a URL minted for
        file A cannot fetch file B of the SAME task — swapping the
        path in the URL leaves the signature naming a path it was
        never minted for."""
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            by_name = {f['name']: f['url'] for f in listed['files']}
            # other.txt's signature, report.pdf's route.
            swapped = by_name['other.txt'].replace('other.txt', 'report.pdf')
            assert (await _plain_get(swapped)).status_code == 403
            # And the honest URL still works (the refusal above is
            # the signature's doing, not the route's).
            assert (await _plain_get(by_name['report.pdf'])).status_code == 200
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_a_zip_signature_fails_on_the_single_file_route(
        self, admin_client, install_fake_agent
    ):
        """The ZIP sentinel is a NUL-marked path slot no file can
        have: a whole-workspace ZIP signature never validates on the
        single-file route — not even for a file literally named
        'zip'."""
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        # A file literally named 'zip' — the worst case for the
        # sentinel.
        task_dir = _TASKS_DIR / task_id
        (task_dir / 'zip').write_bytes(b'the literal file named zip')
        try:
            zipped, _ = await call_tool(
                admin_client,
                'task_files',
                {'task_id': task_id, 'action': 'zip_url'},
            )
            # The ZIP URL's signature replayed on /files/zip.
            zip_sig_url = zipped['url'].rsplit('/files-zip', 1)[0] + (
                '/files/zip' + zipped['url'].split('/files-zip', 1)[1]
            )
            assert (await _plain_get(zip_sig_url)).status_code == 403
            # The file's own signature still opens it.
            listed, _ = await call_tool(
                admin_client, 'task_files', {'task_id': task_id}
            )
            literal = next(
                f['url'] for f in listed['files'] if f['name'] == 'zip'
            )
            response = await _plain_get(literal)
            assert response.status_code == 200
            assert response.content == b'the literal file named zip'
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_an_expired_signature_is_refused(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            # Mint with a TTL already in the past: the signature is
            # real, the window is gone. The clock is shifted ONLY for
            # the minting call — the download then runs on the real
            # clock, which is the situation being modeled.
            real_time = signed_downloads.time.time
            signed_downloads.time.time = lambda: real_time() - 3600
            try:
                listed, _ = await call_tool(
                    admin_client, 'task_files', {'task_id': task_id}
                )
            finally:
                signed_downloads.time.time = real_time
            url = next(
                f['url'] for f in listed['files'] if f['name'] == 'other.txt'
            )

            response = await _plain_get(url)
            assert response.status_code == 403
            assert 'expired' in response.text
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_a_signature_for_a_gone_user_is_refused(
        self, admin_client, install_fake_agent, override_async_session
    ):
        """The user is re-resolved at download time: a URL for a user
        that no longer exists (or is deactivated) is dead even inside
        its window."""
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            query, _ = signed_downloads.signed_download_path(
                'no-such-user', task_id, 'other.txt'
            )
            url = f'http://test/api/tasks/{task_id}/files/other.txt{query}'

            response = await _plain_get(url)
            assert response.status_code == 403
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_cookie_auth_still_works_on_the_download_routes(
        self, admin_client, install_fake_agent
    ):
        """The UI's flow is untouched: the session cookie downloads
        without any signature."""
        task_id = await self._pdf_task(admin_client, install_fake_agent)
        try:
            response = await admin_client.get(
                f'/api/tasks/{task_id}/files/other.txt'
            )
            assert response.status_code == 200
            assert response.content == b'x'
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)


class TestPathRewriteOutbound:
    async def test_file_content_with_a_path_is_byte_identical(
        self, admin_client, install_fake_agent
    ):
        """THE PIN (review adjustment): the content of a file the
        caller asked to read is data, not metadata — a path inside it
        reads back unchanged, byte for byte."""
        raw = (
            f'see also {Path.home()}/.vibe-seller/tasks/other/x.md\n'
            f'and {VIBE_SELLER_DIR}/tasks/other/y.md\n'
        )
        task_id = await _completed_task_with_files(
            admin_client, {'note.txt': raw}
        )
        try:
            page, envelope = await call_tool(
                admin_client,
                'task_files',
                {
                    'task_id': task_id,
                    'action': 'read',
                    'path': 'note.txt',
                },
            )
            assert envelope['isError'] is False, page
            assert page['content'] == raw
        finally:
            shutil.rmtree(_TASKS_DIR / task_id, ignore_errors=True)

    async def test_a_transcript_quoting_the_workspace_path_is_rewritten(
        self, admin_client, install_fake_agent, override_async_session
    ):
        """THE M5 LEAK, CLOSED: ``get_task_log`` hands external agents
        the inner agent's transcript — which quotes its absolute
        workspace cwd. On the wire that path is now
        workspace-relative, so an external agent is never told where
        this machine keeps its files."""
        store_id = await make_store(admin_client, 'Log Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Logged', 'store_id': store_id},
        )
        task_id = created.json()['id']
        await wait_for_task(admin_client, task_id)
        leak = (
            f'assistant working in {VIBE_SELLER_DIR}/tasks/{task_id} '
            f'with home {Path.home()}'
        )
        async with override_async_session() as db:
            db.add(
                TaskMessage(
                    task_id=task_id,
                    role='assistant',
                    content=leak,
                    seq=999,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )
            await db.commit()

        log, envelope = await call_tool(
            admin_client, 'get_task_log', {'task_id': task_id}
        )
        assert envelope['isError'] is False, log
        text = envelope['content'][0]['text']
        # The absolute forms never leave; the relative form does.
        assert str(VIBE_SELLER_DIR) not in text
        assert str(Path.home()) not in text
        assert f'tasks/{task_id}' in text

    async def test_read_knowledge_result_is_rewritten(
        self, admin_client, install_fake_agent, mock_workspace
    ):
        (mock_workspace.root / 'knowledge').mkdir(parents=True, exist_ok=True)
        (mock_workspace.root / 'knowledge' / 'paths.md').write_bytes(
            b'innocuous'
        )
        # read_knowledge's own result goes through the same chokepoint.
        _, envelope = await call_tool(
            admin_client, 'read_knowledge', {'path': 'knowledge/paths.md'}
        )
        text = envelope['content'][0]['text']
        assert str(VIBE_SELLER_DIR) not in text
        assert str(Path.home()) not in text


class TestLogPageSizeBudget:
    """THE M6b GAP, CLOSED: a get_task_log page is bounded by SIZE —
    Claude Code spills oversized tool results to a file the model
    then greps (observed live in the M6b matrix); a budgeted page
    with next_offset keeps the whole log readable through MCP."""

    async def test_a_large_log_pages_within_the_budget(
        self, admin_client, install_fake_agent, override_async_session
    ):
        store_id = await make_store(admin_client, 'Log Budget Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'Chatty', 'store_id': store_id},
        )
        task_id = created.json()['id']
        await wait_for_task(admin_client, task_id)
        # 30 messages × 8K chars = 240K chars — far over one page.
        async with override_async_session() as db:
            for i in range(30):
                db.add(
                    TaskMessage(
                        task_id=task_id,
                        role='assistant',
                        content=f'message {i} ' + 'x' * 8_000,
                        seq=1_000 + i,
                        created_at=datetime.now(UTC).isoformat(),
                    )
                )
            await db.commit()

        pages = []
        offset = 0
        while True:
            page, envelope = await call_tool(
                admin_client,
                'get_task_log',
                {'task_id': task_id, 'offset': offset, 'limit': 500},
            )
            assert envelope['isError'] is False, page
            assert page['messages'], 'a page is never empty mid-log'
            payload = sum(len(m['content']) for m in page['messages'])
            # Whole pages (more than the single-message floor) stay
            # within the budget.
            if len(page['messages']) > 1:
                assert payload <= MAX_PAGE_CHARS, payload
            pages.extend(page['messages'])
            if page['next_offset'] is None:
                break
            offset = page['next_offset']
        # The run's own messages ride along; the invariant is that
        # paging to exhaustion returns EXACTLY messages_total.
        assert len(pages) == page['messages_total']
        assert len(pages) >= 30

    async def test_a_single_huge_message_is_served_trimmed_and_marked(
        self, admin_client, install_fake_agent, override_async_session
    ):
        store_id = await make_store(admin_client, 'Huge Msg Store')
        created = await admin_client.post(
            '/api/tasks',
            json={'title': 'One big message', 'store_id': store_id},
        )
        task_id = created.json()['id']
        await wait_for_task(admin_client, task_id)
        async with override_async_session() as db:
            db.add(
                TaskMessage(
                    task_id=task_id,
                    role='assistant',
                    content='z' * 100_000,
                    seq=1_000,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )
            await db.commit()

        # Page 1 carries the run's own small message; the huge one
        # is excluded by the budget and served NEXT — the single-item
        # floor guarantees paging never stalls on it.
        page, envelope = await call_tool(
            admin_client, 'get_task_log', {'task_id': task_id}
        )
        assert envelope['isError'] is False, page
        assert page['next_offset'] is not None
        page2, envelope = await call_tool(
            admin_client,
            'get_task_log',
            {'task_id': task_id, 'offset': page['next_offset']},
        )
        assert envelope['isError'] is False, page2
        # The single oversized message is served (trimmed to the
        # per-message cap) and the page says so — never dropped.
        assert len(page2['messages']) == 1
        assert len(page2['messages'][0]['content']) <= 4_100
        assert (
            'cut' in page2.get('note', '')
            or 'truncated' in (page2['messages'][0]['content'])
        )
        assert page2['next_offset'] is None

    async def test_list_tasks_pages_within_the_budget(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """list_tasks carries the same size bound (budget tightened
        via monkeypatch: real summaries are ~300 chars, so the
        production budget would need ~50 tasks to fire)."""
        monkeypatch.setattr(paging_mod, 'MAX_PAGE_CHARS', 1_000)
        store_id = await make_store(admin_client, 'Many Tasks Store')
        for i in range(12):
            created = await admin_client.post(
                '/api/tasks',
                json={
                    'title': f'Task {i}',
                    'description': 'Summarise ' + 'y' * 3_000,
                    'store_id': store_id,
                },
            )
            await wait_for_task(admin_client, created.json()['id'])
        listed, envelope = await call_tool(
            admin_client,
            'list_tasks',
            {'store_id': store_id, 'limit': 200},
        )
        assert envelope['isError'] is False, listed
        # Each summary is ~3K chars of result — the 24K budget holds
        # ~7 tasks per page, not 13.
        assert 0 < len(listed['tasks']) < 13
        assert listed['next_cursor'] is not None
        # Follow the cursors to exhaustion: every page cut short by
        # the budget continues after its last SERVED row, and the
        # walk covers all 12 tasks exactly once.
        paged_ids = {t['id'] for t in listed['tasks']}
        cursor = listed['next_cursor']
        pages = 1
        while cursor is not None:
            page, _ = await call_tool(
                admin_client,
                'list_tasks',
                {
                    'store_id': store_id,
                    'limit': 200,
                    'cursor': cursor,
                },
            )
            assert page['tasks'], 'a page must always make progress'
            page_ids = {t['id'] for t in page['tasks']}
            assert not page_ids & paged_ids, 'a cursor repeated a row'
            paged_ids |= page_ids
            cursor = page['next_cursor']
            pages += 1
        # The store's whole task list, straight from the REST route
        # (no MCP page budget) — the ground truth for the walk.
        all_rows = (
            await admin_client.get(f'/api/tasks?store_id={store_id}&limit=200')
        ).json()
        assert paged_ids == {t['id'] for t in all_rows}
        # The budget genuinely cut the walk into multiple pages.
        assert pages > 2
