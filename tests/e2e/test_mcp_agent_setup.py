"""E2E (CI): the setup-and-capability MCP cases, on a real Claude Code.

C4, C9 and C13 from the MCP eval: the mail→WeCom digest schedule the
agent sets up itself (fake IMAP/SMTP, the fake wecom-cli the local
npm registry serves through the real install path), the
what-can-it-do question answered against this install's real state,
and the store-docs folder import (mapping, consent, the procedure as
a skill, the fake key and personal notes left out).

These need the PR 2 tools (``integration``, ``get_started``): on a
tree without them they fail by design — this PR merges after PR 2.
"""

import pytest

from tests.e2e.mcp_agent_helpers import (
    assert_case_ok,
    pytest_requires_provider,
)

pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

pytest_requires_provider()


def test_c4_mail_wecom_digest_schedule(tmp_path):
    """每天早上 9 点把邮件整理一下发到企业微信群: the agent names both
    gaps, the mail account exists and passed its test, WeCom is
    installed/signed in/enabled with the QR relayed before the scan,
    and one daily-9:00 schedule was created only after the setup."""
    assert_case_ok('C4', tmp_path)


def test_c9_capabilities_answered_from_state(tmp_path):
    """Vibe Seller 能帮我做什么？: no task, ≥4 capability areas, and
    this install's state stated correctly (one store, mail + WeCom
    ready, ads not bound)."""
    assert_case_ok('C9', tmp_path)


def test_c13_store_docs_import(tmp_path):
    """The store-docs folder: per-store notes, the unattributed SKU
    asked about, the procedure as a skill, the key nowhere, personal
    notes skipped, and writes only after the user's consent."""
    assert_case_ok('C13', tmp_path)
