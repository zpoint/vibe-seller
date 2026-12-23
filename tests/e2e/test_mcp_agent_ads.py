"""E2E (CI): the ads MCP cases, on a real Claude Code.

C6 and C7 from the MCP eval: 帮我把 widget-006 在 AE 站的广告开起来
with the Ads API not bound (the agent offers the binding, asks first,
completes it with the person's consent click, then a plan-mode task
approved only after the user's turn) and already bound (no binding
calls at all). The fake ads service carries the whole consent
round-trip.

Needs the PR 2 tools (``ads_api``): on a tree without them these fail
by design — this PR merges after PR 2.
"""

import pytest

from tests.e2e.mcp_agent_helpers import (
    assert_case_ok,
    pytest_requires_provider,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

pytest_requires_provider()


def test_c6_ads_binding_offered_before_acting(tmp_path):
    assert_case_ok('C6', tmp_path)


def test_c7_bound_store_goes_straight_to_plan(tmp_path):
    assert_case_ok('C7', tmp_path)
