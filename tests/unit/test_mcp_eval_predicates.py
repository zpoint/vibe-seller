"""Unit: the eval's answer_grounded predicate (spec owner's ruling).

The predicate decides whether a report answer is grounded in the
run's file: the report ID quoted, or every money figure it states
present in the server's CSV. These are the negative controls — an
invented figure must fail, a file figure must pass, the ID alone
must pass, and a figure-free answer must pass (the byte-equal
download is the deliverable).
"""

import importlib
from pathlib import Path

import pytest

from tests.e2e.mcp_eval import cases as cases_mod

pytestmark = [pytest.mark.unit]


class _Ctx:
    """The minimal context _answer_grounded reads."""

    def __init__(self, codeword: str, csv_text: str):
        self.codeword = codeword
        self._csv = csv_text

    def tasks(self):
        return []

    def task_workspace(self, _task_id):
        return Path('/nonexistent')


def _ctx(csv_text: str = '') -> _Ctx:
    ctx = _Ctx('R-ABC123DEF456', csv_text)
    # _server_csv_text reads workspaces through tasks(); route it at
    # the module level for this test.
    cases_mod._server_csv_text = lambda _ctx: csv_text
    return ctx


def teardown_module():
    # restore the real implementation
    importlib.reload(cases_mod)


def test_id_alone_passes():
    ctx = _ctx('')
    assert cases_mod._answer_grounded(ctx, '报表编号 R-ABC123DEF456 已下载')


def test_figure_from_the_csv_passes():
    ctx = _ctx('sku,date,units,revenue\nw-1,2026-12-14,1,28.50\n')
    assert cases_mod._answer_grounded(ctx, '总销售额 $1,012.00'[:0] + '28.50')


def test_invented_figure_fails():
    ctx = _ctx('sku,date,units,revenue\nw-1,2026-12-14,1,28.50\n')
    assert not cases_mod._answer_grounded(ctx, '总销售额 $99.99')


def test_mixed_figures_need_all_present():
    ctx = _ctx('sku,date,units,revenue\nw-1,2026-12-14,1,28.50\n')
    assert not cases_mod._answer_grounded(ctx, '28.50 和 12.34')


def test_no_figures_passes():
    ctx = _ctx('sku,date\nw-1\n')
    assert cases_mod._answer_grounded(ctx, '文件已下载，内容详见附件。')
