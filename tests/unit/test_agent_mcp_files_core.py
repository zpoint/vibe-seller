"""The M6/M7 files core: host-path rewriting, paging, signed URLs.

Contracts, each pinned here at unit level (the workflow tier pins the
same over real HTTP):

* **rewrite_host_paths** — transcripts, results, notices and error
  texts leave with absolute host paths made relative, from ONE
  chokepoint (the dispatcher's redact pass). The raw ``content`` /
  ``blob`` of a FILE READ is data, not metadata: it is passed through
  untouched (a file that contains an absolute path reads back
  byte-identical). A SIGNED download URL survives the pass (and the
  secret-masking pass) byte-identical too — it is a credential the
  agent must be able to use.
* **paged_text** — every file read is an explicit, pageable contract:
  ``total_chars`` + ``next_offset``, never a silent trim. The same
  offset returns the same characters on every call.
* **signed downloads** — HMAC over user+task+path+expiry, constant
  time, short TTL: a document is NOT parsed server-side (M7); the
  agent downloads it with the signed URL and reads it with its own
  tools.
"""

import logging
from pathlib import Path
import re

import pytest
from starlette.requests import Request

from app import signed_downloads
from app.agent_mcp import files as mcp_files
from app.agent_mcp.files import (
    DEFAULT_PAGE_CHARS,
    PAGING_MAX_BYTES,
    paged_text,
)
from app.agent_mcp.paging import MAX_PAGE_CHARS, budgeted_page
from app.agent_mcp.redact import (
    PATH_VALUE_KEYS,
    RAW_FILE_KEYS,
    host_path_rewriter,
    redact,
    rewrite_host_paths,
)
from app.agent_mcp.support import McpContext
from app.config import VIBE_SELLER_DIR
from app.models.user import User
from app.url_redact import SignedUrlAccessFilter, mask_url

pytestmark = pytest.mark.unit

HOME = str(Path.home())
FIXTURES = Path(__file__).parent / 'fixtures'


class TestRewriteHostPaths:
    def test_workspace_paths_become_workspace_relative(self):
        out = rewrite_host_paths({
            'result': f'saved to {VIBE_SELLER_DIR}/tasks/abc/x.md'
        })
        assert out['result'] == 'saved to tasks/abc/x.md'

    def test_home_paths_become_tilde(self):
        out = rewrite_host_paths({'note': f'see {HOME}/Desktop/file.txt'})
        assert out['note'] == 'see ~/Desktop/file.txt'

    def test_a_bare_home_prefix_at_the_end_is_rewritten(self):
        """A path quoted at the very end of a string has no trailing
        slash to match — the bare forms catch it (found by the
        workflow tier: "… with home /Users/who" survived). The bare
        WORKSPACE label is derived from THIS install's home (a
        ~-relative name under the user's home, else the directory's
        own name) — never the hardcoded default-location name, which
        on a multi-install machine pointed at the wrong, real one."""
        out = rewrite_host_paths({'note': f'working in {HOME}'})
        assert out['note'] == 'working in ~'
        out = rewrite_host_paths({'note': f'root is {VIBE_SELLER_DIR}'})
        # The test home is a temp dir outside $HOME: the label is its
        # own name, ~-relative.
        assert out['note'] == 'root is ~/' + Path(VIBE_SELLER_DIR).name

    def test_a_bare_prefix_only_matches_at_a_path_boundary(self):
        """THE REVIEW BUG, PINNED: with home ``/Users/x`` a plain
        replace turned ``/Users/xavier`` into ``~avier`` and a
        sibling of the workspace (``…-e2e``) into marker garbage. The
        bare forms now match only where a path could actually end."""
        # A LONGER name sharing the home prefix is a different
        # directory — left alone, never mangled.
        out = rewrite_host_paths({'note': f'see {HOME}avier/f.txt'})
        assert out['note'] == f'see {HOME}avier/f.txt'
        # A sibling of the workspace dir keeps its name after the
        # home rewrite — the workspace marker is never injected into
        # the middle of another directory's path.
        sibling = f'{VIBE_SELLER_DIR}-e2e/run.log'
        out = rewrite_host_paths({'note': f'log at {sibling}'})
        # The tail of the sibling path survives intact (no mid-name
        # mangling), and no host path leaks.
        assert out['note'].endswith('-e2e/run.log')
        assert HOME not in out['note']

    def test_bare_boundaries_are_end_slash_and_punctuation(self):
        # A boundary char right after the prefix → the bare form fires.
        for tail in ('/', '"', ')', ' ', ','):
            out = rewrite_host_paths({'note': f'in {HOME}{tail}x'})
            assert out['note'].startswith('in ~'), (tail, out)
        # A NAME CHARACTER right after the prefix continues a
        # different path — no rewrite, no mangling.
        out = rewrite_host_paths({'note': f'in {HOME}x'})
        assert out['note'] == f'in {HOME}x'

    def test_every_string_position_is_rewritten(self):
        payload = {
            'plan': f'run {VIBE_SELLER_DIR}/bin/tool',
            'messages': [
                {
                    'role': 'assistant',
                    'content': f'cwd {VIBE_SELLER_DIR}/tasks/t',
                },
            ],
            'nested': {'deep': [f'{HOME}/x', {'content': f'{HOME}/y'}]},
        }
        out = rewrite_host_paths(payload)
        assert out['plan'] == 'run bin/tool'
        assert out['messages'][0]['content'] == 'cwd tasks/t'
        assert out['nested']['deep'][0] == '~/x'
        assert out['nested']['deep'][1]['content'] == '~/y'

    def test_a_file_reads_own_content_is_untouched(self):
        """THE PIN: the bytes the caller asked for are data, not
        metadata — an absolute path inside a file's content reads
        back byte-identical (the dispatcher skips the top-level
        RAW_FILE_KEYS, and nothing else)."""
        raw = f'path inside the file: {VIBE_SELLER_DIR}/tasks/abc/x.md'
        out = rewrite_host_paths({'content': raw, 'blob': 'aGk='})
        assert out['content'] == raw
        assert out['blob'] == 'aGk='

    def test_raw_keys_are_exactly_the_file_payloads(self):
        assert RAW_FILE_KEYS == ('content', 'blob')

    def test_non_strings_pass_through(self):
        value = {'count': 3, 'ok': True, 'none': None}
        assert rewrite_host_paths(value) == value

    def test_input_is_never_mutated(self):
        payload = {'result': f'{VIBE_SELLER_DIR}/tasks/x'}
        rewrite_host_paths(payload)
        assert payload['result'] == f'{VIBE_SELLER_DIR}/tasks/x'


class TestRewriteWindowsShapes:
    """The Windows round-1 leaks, pinned on any host OS.

    A Windows transcript carries the workspace path in three
    spellings — native backslash in prose, forward slash in shell
    commands, and the JSON-escaped doubled backslash inside
    serialized tool-call records — and the old prefix table (native
    strings only, slash-terminated rules only) matched none of them.
    ``host_path_rewriter`` injects shaped pairs so every variant is
    testable on any host; the POSIX arm re-pins the same contracts
    for one-separator paths.
    """

    WIN_HOME = r'C:\Users\alice'
    WIN_WS = r'C:\Users\alice\.vibe-seller-mcpwin'

    @pytest.fixture(params=['windows', 'posix'], ids=lambda s: s)
    def shapes(self, request):
        """The pieces tests build inputs from: a workspace under the
        home in the WINDOWS shape, a standalone temp home in the
        POSIX shape — each with its separator and bare label."""
        if request.param == 'windows':
            return {
                'ws': self.WIN_WS,
                'home': self.WIN_HOME,
                'sep': '\\',
                'label': '~/.vibe-seller-mcpwin',
            }
        return {
            'ws': '/tmp/vibe-seller-test-home-abc',
            'home': '/Users/alice',
            'sep': '/',
            'label': '~/vibe-seller-test-home-abc',
        }

    def test_native_spelling_is_rewritten(self, shapes):
        ws, sep = shapes['ws'], shapes['sep']
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({
            'result': f'File created at: {ws}{sep}tasks{sep}note.md'
        })
        assert out['result'] == 'File created at: tasks/note.md'

    def test_forward_slash_spelling_is_rewritten(self, shapes):
        """``C:/Users/…`` — what a Windows agent types into shell
        commands; 47 occurrences survived in one round-1 task log."""
        ws = shapes['ws'].replace('\\', '/')
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'command': f'ls "{ws}/tasks/x"'})
        assert out['command'] == 'ls "tasks/x"'

    def test_json_escaped_spelling_is_rewritten(self, shapes):
        """``C:\\\\Users\\\\…`` (two backslash CHARACTERS per
        separator) — how the path sits inside a serialized tool-call
        record; the round-1 get_task_log leak. POSIX has no escaped
        spelling (nothing escapes ``/``), so that arm is skipped."""
        if '\\' not in shapes['ws']:
            pytest.skip('no JSON-escaped spelling without backslashes')
        ws = shapes['ws'].replace('\\', '\\\\')
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        # Where get_task_log carries it: a transcript message's
        # content (a TOP-LEVEL ``content`` is a file's own bytes).
        out = rewrite({
            'messages': [
                {'content': f'"filePath": "{ws}\\\\tasks\\\\x\\\\note.md"'}
            ]
        })
        assert out['messages'][0]['content'] == (
            '"filePath": "tasks/x/note.md"'
        )

    def test_a_native_prefix_with_a_slash_tail_is_rewritten(self, shapes):
        """``str(Path)`` joined with a ``/`` tail — how app code and
        agents build paths. Neither spelling alone matched it, so the
        bare label fired and ``~/<home>/tasks/…`` came back instead of
        the workspace-relative path."""
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'result': f'saved to {shapes["ws"]}/tasks/abc/x.md'})
        assert out['result'] == 'saved to tasks/abc/x.md'

    def test_a_json_escape_after_the_path_is_not_a_separator(self, shapes):
        """Inside a JSON-escaped record a SINGLE backslash is an
        escape (``\\n``), not a separator: it survives as written."""
        if '\\' not in shapes['ws']:
            pytest.skip('no JSON-escaped spelling without backslashes')
        ws = shapes['ws'].replace('\\', '\\\\')
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'note': f'"type {ws}\\\\x.md\\nnext"'})
        assert out['note'] == '"type x.md\\nnext"'
        out = rewrite({'note': f'"cd {ws}\\nnext"'})
        assert out['note'] == f'"cd {shapes["label"]}\\nnext"'

    def test_home_spellings_become_tilde(self, shapes):
        home, sep = shapes['home'], shapes['sep']
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'note': f'see {home}{sep}Desktop{sep}file.txt'})
        assert out['note'] == 'see ~/Desktop/file.txt'
        slash_home = home.replace('\\', '/')
        out = rewrite({'note': f'see {slash_home}/Desktop/file.txt'})
        assert out['note'] == 'see ~/Desktop/file.txt'

    def test_bare_workspace_label_names_this_install(self, shapes):
        """The bare-workspace replacement is derived from the ACTUAL
        home — never the hardcoded ``~/.vibe-seller`` that pointed at
        a different (real) install's directory on multi-install
        machines."""
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'note': f'root is {shapes["ws"]}'})
        assert out['note'] == f'root is {shapes["label"]}'

    def test_bare_home_boundary_holds_for_every_spelling(self, shapes):
        """THE M6 BOUNDARY RULE, per variant: a longer name sharing
        the prefix is a different directory and is never mangled."""
        home = shapes['home']
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        for spelling in (home, home.replace('\\', '/')):
            out = rewrite({'note': f'in {spelling}x and {spelling}avier'})
            assert out['note'] == f'in {spelling}x and {spelling}avier'
        if '\\' in home:
            escaped = home.replace('\\', '\\\\')
            out = rewrite({'note': f'in {escaped}x'})
            assert out['note'] == f'in {escaped}x'

    def test_a_workspace_sibling_keeps_its_name(self, shapes):
        ws, sep = shapes['ws'], shapes['sep']
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'note': f'log at {ws}-e2e{sep}run.log'})
        assert out['note'].endswith('-e2e/run.log')
        assert 'alice' not in out['note']

    def test_the_workspace_rules_run_before_the_home_rules(self, shapes):
        """The workspace path STARTS with the home path; a home rule
        run first would rewrite only the head and leave a hybrid of
        both labels."""
        ws, sep = shapes['ws'], shapes['sep']
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        out = rewrite({'note': f'{ws}{sep}tasks{sep}x'})
        assert out['note'] == 'tasks/x'

    def test_a_machine_readable_path_field_is_served_verbatim(self, shapes):
        """``db_path`` is data the tool's contract tells the caller
        to use (and tests verify against the real location) — the
        rewriter targets prose, not a served path value. This is the
        round-1 Windows workflow failure: the Windows temp dir sits
        under the profile, so the home rule fired on it."""
        home, sep = shapes['home'], shapes['sep']
        rewrite = host_path_rewriter(shapes['ws'], shapes['home'])
        db_path = f'{home}{sep}AppData{sep}Local{sep}Temp{sep}vibe{sep}x.db'
        out = rewrite({'accounts': [{'db_path': db_path, 'note': 'x'}]})
        assert out['accounts'][0]['db_path'] == db_path
        assert PATH_VALUE_KEYS == frozenset({'db_path'})


class TestRewriteWindowsDriveViews:
    """The POSIX views of a Windows drive, and its case-insensitivity.

    On Windows the task agent's Bash tool runs on Git Bash, which
    prints ``/c/Users/<u>/…`` (``ls -la`` output, symlink targets) —
    the round-2 leak, 6–8 per task log. WSL (``/mnt/c``) and Cygwin
    (``/cygdrive/c``) spell the same directory the same way.
    """

    WIN_HOME = r'C:\Users\alice'
    WIN_WS = r'C:\Users\alice\.vibe-seller-mcpwin'

    @pytest.fixture
    def rewrite(self):
        return host_path_rewriter(self.WIN_WS, self.WIN_HOME)

    @pytest.mark.parametrize('view', ['/c', '/C', '/mnt/c', '/cygdrive/c'])
    def test_a_posix_view_of_the_drive_is_rewritten(self, rewrite, view):
        out = rewrite({
            'note': f'knowledge -> {view}/Users/alice/.vibe-seller-mcpwin'
            '/knowledge and ls ' + f'{view}/Users/alice/Desktop'
        })
        assert out['note'] == 'knowledge -> knowledge and ls ~/Desktop'

    def test_a_posix_view_must_start_the_path(self, rewrite):
        """``/c`` inside a longer POSIX path is not the C: drive."""
        text = 'see /data/c/Users/alice/x'
        assert rewrite({'note': text})['note'] == text

    def test_the_drive_and_names_match_in_any_case(self, rewrite):
        """NTFS ignores case: ``c:\\users\\ALICE`` IS the home."""
        out = rewrite({'note': r'c:\users\ALICE\.vibe-seller-mcpwin\tasks\t'})
        assert out['note'] == 'tasks/t'
        out = rewrite({'note': r'in c:/USERS/alice and C:\Users\aliceX'})
        assert out['note'] == r'in ~ and C:\Users\aliceX'


class TestPagedText:
    def test_the_default_window_and_the_contract_fields(self):
        text = 'x' * (DEFAULT_PAGE_CHARS + 500)
        page = paged_text('a.txt', text, 0, DEFAULT_PAGE_CHARS)
        assert page['content'] == 'x' * DEFAULT_PAGE_CHARS
        assert page['offset'] == 0
        assert page['total_chars'] == DEFAULT_PAGE_CHARS + 500
        assert page['next_offset'] == DEFAULT_PAGE_CHARS

    def test_the_last_page_has_no_next_offset(self):
        text = 'x' * 100
        page = paged_text('a.txt', text, 90, 50)
        assert page['content'] == 'x' * 10
        assert page['next_offset'] is None

    def test_past_the_end_is_an_honest_empty_page(self):
        page = paged_text('a.txt', 'abc', 10, 50)
        assert page['content'] == ''
        assert page['total_chars'] == 3
        assert page['next_offset'] is None

    def test_the_same_offset_returns_the_same_text(self):
        """Paging stability: pure slicing, no per-call variance —
        the same offset on the same text is the same window, which is
        what makes multi-page reads reliable."""
        text = ''.join(chr(97 + i % 26) for i in range(50_000))
        for offset in (0, 8_000, 12_345):
            first = paged_text('a.txt', text, offset, 4_000)
            second = paged_text('a.txt', text, offset, 4_000)
            assert first['content'] == second['content']


class TestSignedDownloads:
    """The M7 download credential: an agent's shell holds no token,
    so the URL itself carries a short-lived, scoped signature."""

    def test_a_signature_covers_user_task_path_and_expiry(self):
        query, expires_at = signed_downloads.signed_download_path(
            'user-1', 'task-9', 'reports/guide.pdf'
        )
        assert query.startswith('?uid=user-1&exp=')
        assert '&sig=' in query
        assert expires_at > 0

    def test_the_ttl_is_about_15_minutes(self):
        _, expires_at = signed_downloads.signed_download_path('u', 't', 'x')
        remaining = expires_at - int(signed_downloads.time.time())
        assert 14 * 60 <= remaining <= 15 * 60 + 5

    def test_the_zip_marker_cannot_collide_with_a_file_path(self):
        query_zip, _ = signed_downloads.signed_download_path(
            'u', 't', signed_downloads.ZIP_MARKER
        )
        query_file, _ = signed_downloads.signed_download_path('u', 't', 'zip')
        # The sentinel contains a NUL, which no validated workspace
        # path can: a ZIP signature can never validate on the
        # single-file route — not even for a file named "zip".
        assert '\x00' in signed_downloads.ZIP_MARKER
        assert query_zip != query_file

    def test_a_signed_url_survives_redact_and_path_rewrite(self):
        """The URL is a credential the agent must be able to USE: the
        secret masker must not mask it (the field is `url`, and no
        secret classifier names it) and the host-path rewriter must
        not mangle its query."""
        query, _ = signed_downloads.signed_download_path(
            'user-1', 'task-9', 'reports/guide.pdf'
        )
        url = f'http://127.0.0.1:7812/api/tasks/task-9/files/reports/guide.pdf{query}'
        out = rewrite_host_paths({'url': url, 'note': f'see {HOME}/x'})
        assert out['url'] == url
        assert out['note'] == 'see ~/x'
        masked = redact({'url': url, 'url_expires_at': 'soon'})
        assert masked['url'] == url

    def test_expiry_is_reported_as_iso_utc(self):
        assert signed_downloads.expires_at_iso(0).startswith('1970-01-01')

    def test_the_log_filter_masks_the_signed_url(self):
        """NEVER LOG THE CREDENTIAL: httpx logs every request URL at
        INFO, and the app's RedactUrlFilter masks query values there.
        A signed download URL logged through that filter shows its
        path but none of uid/exp/sig."""
        query, _ = signed_downloads.signed_download_path(
            'user-1', 'task-9', 'reports/guide.pdf'
        )
        masked = mask_url(
            f'http://127.0.0.1:7812/api/tasks/task-9/files/reports/guide.pdf{query}'
        )
        assert 'sig=' in masked and 'sig=****' in masked
        assert 'uid=****' in masked and 'exp=****' in masked
        assert 'user-1' not in masked

    def test_the_access_log_filter_masks_only_the_signature(self):
        """uvicorn's ACCESS log prints the request line with its
        query, so a signed GET would write the credential to the
        server log. SignedUrlAccessFilter masks the ``sig`` value and
        KEEPS uid/exp (they are how an operator traces the line)."""
        query, _ = signed_downloads.signed_download_path(
            'user-1', 'task-9', 'reports/guide.pdf'
        )
        path = f'/api/tasks/task-9/files/reports/guide.pdf{query}'
        logger = logging.getLogger('uvicorn.access')
        logger.addFilter(SignedUrlAccessFilter())
        try:
            records = []

            class Grab(logging.Handler):
                def emit(self, record):
                    records.append(record.getMessage())

            grab = Grab()
            logger.addHandler(grab)
            logger.info(
                '%s - "%s %s HTTP/%s" %d',
                '127.0.0.1:1',
                'GET',
                path,
                '1.1',
                200,
            )
        finally:
            logger.removeHandler(grab)
            logger.removeFilter(logger.filters[-1])
        [line] = records
        assert 'sig=****' in line
        assert 'uid=user-1' in line
        assert not re.search(r'sig=[0-9a-f]{8}', line)


class TestFileResultPaging:
    """The unified read: paged text, URL/blob — one implementation
    for task_files and workspace_file."""

    def _ctx(self):
        scope = {
            'type': 'http',
            'method': 'POST',
            'path': '/api/mcp',
            'headers': [(b'host', b'testserver')],
            'query_string': b'',
        }
        return McpContext(
            user=User(username='ci'), db=None, request=Request(scope)
        )

    def test_a_text_file_pages(self, tmp_path):
        f = tmp_path / 'report.txt'
        # Bytes, not platform text: Windows text mode would write
        # CRLF and the file would really hold 30,000 characters.
        f.write_bytes(('line\n' * 5_000).encode('utf-8'))
        out = mcp_files.file_result(
            self._ctx(),
            path='report.txt',
            abs_path=f,
            mime_type='text/plain',
            download_path='/x',
        )
        assert out['encoding'] == 'text'
        assert out['total_chars'] == 25_000
        assert out['next_offset'] == DEFAULT_PAGE_CHARS
        # the second page continues where the first ended
        page2 = mcp_files.file_result(
            self._ctx(),
            path='report.txt',
            abs_path=f,
            mime_type='text/plain',
            download_path='/x',
            offset=out['next_offset'],
        )
        assert page2['offset'] == DEFAULT_PAGE_CHARS
        assert page2['content'] == 'line\n' * 1_600
        assert page2['next_offset'] == 16_000

    def test_a_pdf_answers_the_download_url_not_parsed_text(self, tmp_path):
        """M7: the server does not parse documents. A PDF answers
        with the (caller-signed) URL — and a small one rides along as
        a blob the agent can save and parse with its own tools."""
        f = tmp_path / 'guide.pdf'
        f.write_bytes((FIXTURES / 'mcp_sample.pdf').read_bytes())
        out = mcp_files.file_result(
            self._ctx(),
            path='guide.pdf',
            abs_path=f,
            mime_type='application/pdf',
            download_path='/signed-pdf-url',
        )
        assert out['encoding'] == 'url'
        assert out['url'].endswith('/signed-pdf-url')
        assert 'Widget Sales Report' not in out.get('content', '')
        # small binary: the blob is there for local parsing
        assert out['blob']

    def test_a_binary_answers_url(self, tmp_path):
        # Invalid UTF-8 (a JPEG-ish header): not a text candidate by
        # the strict-UTF-8 rule → the URL answer.
        f = tmp_path / 'img.bin'
        f.write_bytes(b'\xff\xd8\xff\xe0\x00\x10JFIF')
        out = mcp_files.file_result(
            self._ctx(),
            path='img.bin',
            abs_path=f,
            mime_type='application/octet-stream',
            download_path='/x',
        )
        assert out['encoding'] == 'url'
        assert out['url'].endswith('/x')

    def test_oversize_text_keeps_the_url_answer(self, tmp_path):
        f = tmp_path / 'huge.txt'
        f.write_text('y' * (PAGING_MAX_BYTES + 1), encoding='utf-8')
        out = mcp_files.file_result(
            self._ctx(),
            path='huge.txt',
            abs_path=f,
            mime_type='text/plain',
            download_path='/x',
        )
        assert out['encoding'] == 'url'


class TestPageSizeBudget:
    """M6 final fix: list pages are bounded by payload characters —
    a page can never outgrow a client's tool-output limit (Claude
    Code's 25 K-token spill threshold, read from the 2.1.337
    binary) and force the model to grep a spilled file."""

    def test_a_page_stops_at_the_budget_and_says_how_to_continue(self):
        items = ['x' * 10_000] * 10  # 100K chars total
        page, next_offset = budgeted_page(items, 0, 10, len)
        # 2 items = 20K chars fit; the 3rd would cross the budget.
        assert len(page) == 2
        assert next_offset == 2

    def test_a_single_oversized_item_is_still_served(self):
        items = ['x' * 100_000, 'y']
        page, next_offset = budgeted_page(items, 0, 5, len)
        # Always at least one item — paging never stalls.
        assert page == [items[0]]
        assert next_offset == 1

    def test_the_last_page_reports_exhaustion(self):
        page, next_offset = budgeted_page(['a', 'b'], 0, 10, len)
        assert next_offset is None

    def test_the_budget_is_well_under_the_client_limit(self):
        # 25 K tokens ≈ 100 K characters (Claude Code 2.1.337,
        # x=25000); the payload budget is a quarter of that.
        assert MAX_PAGE_CHARS == 24_000
        assert MAX_PAGE_CHARS < 100_000 // 3
