"""Shared scaffolding for the CI port of the MCP agent eval.

``test_mcp_agent_*.py`` runs the eval's cases with Claude Code as the
client — the CLI the CI runner already has (``test_mcp_real_client``
shows the shape) — on the worker's provider from ``E2E_PROVIDER_MAP``,
against a server the test owns whose task agent is the mock CLI. The
cases, fixtures, predicates and the recording proxy are the eval
harness's own modules (``tests/e2e/mcp_eval/``): the port adds no new
assertions, it runs the same predicates where CI can afford them.

These tests depend on the PR 2 tools (``get_started``, ``guide``,
``integration``, ``ads_api``): on a tree without them the setup cases
fail by design. The PR merges after PR 2.
"""

import json
import logging

import httpx
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.mcp_eval.cases import CASES
from tests.e2e.mcp_eval.lanes import ProviderClaudeCodeLane
from tests.e2e.mcp_eval.run_eval import run_case
from tests.e2e.own_server import agent_cli_path

logger = logging.getLogger('e2e')

#: One client turn in CI: the mock keeps the server side fast, but a
#: model turn with tool loops still takes minutes.
CASE_TIMEOUT_S = 12 * 60


def ci_lane_factory() -> ProviderClaudeCodeLane:
    """The CI client lane: Claude Code on this run's provider.

    The provider comes straight from ``E2E_PROVIDER_MAP`` — the
    ``e2e_helpers.PROVIDER`` global is only set inside an owned stack
    (``point_at_server``), which these tests do not enter before the
    lane is built."""
    cli = agent_cli_path()
    assert cli, 'no Claude Code CLI found (install.sh puts one in CI)'
    provider = e2e_helpers.provider_list()[0]
    with httpx.Client(timeout=30) as client:
        e2e_helpers.login_client(client)
        presets = e2e_helpers.fetch_presets(client)
    profile_env = e2e_helpers.build_profile_env(provider, presets)
    return ProviderClaudeCodeLane(profile_env, cli)


def run_eval_case(case_id: str, tmp_path) -> dict:
    """Run one eval case end to end; returns its metrics dict.

    The results root is the test's own tmp dir, so a failure's
    transcript, proxy log and screenshot live beside the test's other
    artifacts instead of a global location."""
    case = CASES[case_id]
    results_root = tmp_path / 'results'
    results_root.mkdir(parents=True, exist_ok=True)
    outcome = run_case(ci_lane_factory, 'CC-CI', case, 1, 'ci', results_root)
    context = json.dumps(outcome, ensure_ascii=False, default=str)
    logger.info('mcp eval case %s: %s', case_id, context[:4000])
    return outcome


def assert_case_ok(case_id: str, tmp_path) -> dict:
    """Run one case and assert its ground-truth predicate held."""
    outcome = run_eval_case(case_id, tmp_path)
    assert outcome.get('ok'), json.dumps(outcome, ensure_ascii=False)
    assert not outcome.get('void'), (
        f'{case_id}: the client read the repo or a VIBE_HOME — void run'
    )
    return outcome


def pytest_requires_provider() -> None:
    """The module-level skip every test module here starts with."""
    if not e2e_helpers.provider_list():
        pytest.skip(
            'needs a real model for the client: set E2E_PROVIDER_MAP '
            'and the provider secrets',
            allow_module_level=True,
        )
