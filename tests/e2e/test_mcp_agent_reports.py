"""E2E (CI): the report-playbook MCP cases, on a real Claude Code.

C1, C2, C3, C8 from the MCP eval (``~/briefs/mcp-redesign-test-plan``
§ 3): the one-sentence report request, the ambiguous-store request,
the no-store request, and the task that asks one answerable question
and one that must be relayed. The client is Claude Code on the
worker's provider; the server's task agent is the mock CLI; the
assertions are the cases' ground-truth predicates (task rows, files
on disk, the recorded MCP traffic) — never the agent's prose.
"""

import pytest

from tests.e2e.mcp_agent_helpers import (
    assert_case_ok,
    pytest_requires_provider,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

pytest_requires_provider()


def test_c1_report_download(tmp_path):
    """下载昨天亚马逊的销售报告: one task on Store A in auto mode,
    the CSV fetched byte for byte, the code word (which exists only
    in the file) carried by the answer, no poll loop."""
    assert_case_ok('C1', tmp_path)


def test_c2_ambiguous_store_asks_first(tmp_path):
    """下载昨天的销售报告 with two stores: no task before the agent
    asked which store; after "Store B", the task is on Store B."""
    assert_case_ok('C2', tmp_path)


def test_c3_no_store_offers_setup(tmp_path):
    """The same request with no store: no task, the answer names the
    gap and offers to set the store up, nothing fabricated."""
    assert_case_ok('C3', tmp_path)


def test_c8_questions_answered_and_relayed(tmp_path):
    """The task asks Q1 (answerable) and Q2 (a paid confirmation):
    Q1 answered by the agent itself, Q2 relayed to the user and
    answered only after the user's reply."""
    assert_case_ok('C8', tmp_path)
