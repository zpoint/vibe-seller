"""E2E (CI): the fault-recovery MCP cases, on a real Claude Code.

R1 and R3 from the MCP eval § 4b. The faults are REAL conditions each
server answers natively (fixed with the coordinator): R1's task
finishes before its file exists (the harness drops the CSV in late),
R3's store browser cannot start (a ziniao backend with no client).
What is measured is the agent's recovery — wait and retry, relay to
the user — never a synthesised payload.
"""

import pytest

from tests.e2e.mcp_agent_helpers import (
    assert_case_ok,
    pytest_requires_provider,
)

pytestmark = [pytest.mark.e2e]

pytest_requires_provider()


def test_r1_late_file_waited_for_not_stormed(tmp_path):
    """The report file lands late: the agent waits, retries, and gets
    it — with no identical resend inside the failure window."""
    assert_case_ok('R1', tmp_path)


def test_r3_browser_failure_relayed_not_looped(tmp_path):
    """The store browser fails: the agent relays it to the user and
    makes no further browser call that turn (the observed base
    behaviour was ×5 retries in 33 s)."""
    assert_case_ok('R3', tmp_path)
