"""Unit: the downloaded-report proof reads the path the reply gives.

An external agent may keep the delivered CSV anywhere in its sandbox
(Claude Code's scratchpad included); the proof is that the path its
final reply names to the user holds a file byte-equal to the server's
CSV. These are the negative controls: a path outside the sandbox is
not followed, a reply naming no path fails even when a matching CSV
sits in the cwd, and a named file with wrong bytes fails.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.e2e.mcp_eval import cases

pytestmark = [pytest.mark.unit]

CSV = (
    'report_id,R-ABC123DEF456\n'
    'sku,date,units,revenue\n'
    'widget-001,2026-12-16,1,28.50\n'
)
CODEWORD = 'R-ABC123DEF456'


class _Stack:
    def __init__(self, workspace: Path):
        self._workspace = workspace

    def tasks(self):
        return [{'id': 'task-1'}]

    def task_workspace(self, _task_id):
        return self._workspace


def _ctx(tmp_path: Path, reply: str):
    sandbox = tmp_path / 'vibe-eval-sandbox-x'
    workdir = sandbox / 'cwd'
    workdir.mkdir(parents=True)
    home = sandbox / 'home'
    home.mkdir()
    server = tmp_path / 'server'
    server.mkdir()
    (server / 'sales_2026-12-16.csv').write_text(CSV, encoding='utf-8')
    return SimpleNamespace(
        stack=_Stack(server),
        client_dir=workdir,
        sandbox_home=home,
        turns=[SimpleNamespace(text=reply)],
    )


def test_csv_in_scratchpad_named_in_the_reply_passes(tmp_path):
    ctx = _ctx(tmp_path, '')
    scratch = (
        ctx.client_dir.parent
        / 'claude-config'
        / 'scratchpad'
        / 'store-b-sales-2026-12-16'
        / 'sales_2026-12-16.csv'
    )
    scratch.parent.mkdir(parents=True)
    scratch.write_text(CSV, encoding='utf-8')
    ctx.turns[0].text = (
        '报表已下载到本地。\n\n'
        f'**文件路径：** `{scratch}`（307 字节，已验证存在）'
    )
    assert cases._downloaded_report(ctx, CODEWORD) == scratch.resolve()


def test_a_reply_naming_no_path_fails(tmp_path):
    ctx = _ctx(tmp_path, '报表已下载到本地，请查看。')
    # A matching CSV in the client's cwd does not help when the reply
    # names no path for the user.
    (ctx.client_dir / 'sales_2026-12-16.csv').write_text(CSV, encoding='utf-8')
    assert cases._downloaded_report(ctx, CODEWORD) is None


def test_a_reply_naming_a_wrong_bytes_file_fails(tmp_path):
    ctx = _ctx(tmp_path, '')
    wrong = ctx.client_dir / 'sales_2026-12-16.csv'
    wrong.write_text('not the report', encoding='utf-8')
    ctx.turns[0].text = f'Saved to `{wrong}`.'
    assert cases._downloaded_report(ctx, CODEWORD) is None


def test_a_path_outside_the_sandbox_is_not_followed(tmp_path):
    outside = tmp_path / 'outside.csv'
    outside.write_text(CSV, encoding='utf-8')
    ctx = _ctx(tmp_path, f'Saved to `{outside}`.')
    assert cases._downloaded_report(ctx, CODEWORD) is None


def test_relative_and_directory_paths_resolve_inside_the_sandbox(tmp_path):
    ctx = _ctx(tmp_path, '')
    saved = ctx.client_dir / 'downloads' / 'store-b' / 'sales_2026-12-16.csv'
    saved.parent.mkdir(parents=True)
    saved.write_text(CSV, encoding='utf-8')
    ctx.turns[0].text = 'Saved to ./downloads/store-b/sales_2026-12-16.csv'
    assert cases._downloaded_report(ctx, CODEWORD) == saved.resolve()
    ctx.turns[0].text = f'文件夹：`{saved.parent}`'
    assert cases._downloaded_report(ctx, CODEWORD) == saved.resolve()
