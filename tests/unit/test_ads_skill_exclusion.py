"""A skill routed away from a task is refused however it is reached.

Observed: a task on a store NOT bound to the ads service loaded
``amazon-ads-api`` from the shared ``~/.vibe-seller/.claude/skills`` —
the task folder sits inside the shared workspace, so leaving the skill out
of the task's own copy did not hide it. The agent then called the ads
tool three times and was refused three times before falling back to the
browser. The routing decision has to hold at load time too.
"""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app import ads_routing
from app.ai.claude_backend import AgentSession
from app.ai.claude_backend_utils import AUTO_APPROVE_CALLBACK

pytestmark = pytest.mark.unit

SHARED = '/home/u/.vibe-seller/.claude/skills'


def _decision(excluded, tool, tool_input) -> dict:
    ads_routing.remember('test-task', excluded)
    s = AgentSession(task_id='test-task', prompt='test', mode='auto')
    sent = []
    s._send_hook_response = AsyncMock(
        side_effect=lambda rid, out: sent.append(out)
    )
    request = {
        'callback_id': AUTO_APPROVE_CALLBACK,
        'input': {'tool_name': tool, 'tool_input': tool_input},
    }
    with (
        patch(
            'app.ai.claude_backend_hooks.ProfileManager.get_env_for_profile',
            return_value={},
        ),
        patch('app.ai.claude_backend_hooks.record_skill_load') as recorded,
    ):
        asyncio.run(s._handle_hook_callback('req-1', request))
    assert len(sent) == 1
    out = sent[0]['hookSpecificOutput']
    out['recorded'] = [c.args[1] for c in recorded.call_args_list]
    return out


AUTHORIZED = ads_routing.skills_to_exclude([True])  # {'amazon-ads'}
UNBOUND = ads_routing.skills_to_exclude([False])  # {'amazon-ads-api'}


class TestAuthorizedStore:
    def test_the_browser_skill_is_refused_by_name(self):
        out = _decision(AUTHORIZED, 'Skill', {'skill': 'amazon-ads'})
        assert out['permissionDecision'] == 'deny'
        assert 'amazon-ads-api' in out['permissionDecisionReason']
        assert out['recorded'] == [], 'a refused load must bind no gates'

    def test_the_refusal_leaves_a_console_way_out(self):
        """The routing sets the store's DEFAULT path, not a ban: an
        agent refused the console manual must still hear where console
        work goes — `browser-harness`. A refusal without the way out
        is what turned a routed-away skill into "no browser at all"."""
        out = _decision(AUTHORIZED, 'Skill', {'skill': 'amazon-ads'})
        assert out['permissionDecision'] == 'deny'
        reason = out['permissionDecisionReason']
        assert 'browser-harness' in reason
        assert 'console itself' in reason

    @pytest.mark.parametrize(
        'path',
        [
            f'{SHARED}/amazon-ads/SKILL.md',
            f'{SHARED}/amazon-ads/references/data-contract.md',
        ],
    )
    def test_reading_its_files_from_the_shared_copy_is_refused(self, path):
        out = _decision(AUTHORIZED, 'Read', {'file_path': path})
        assert out['permissionDecision'] == 'deny'

    def test_reading_its_own_skill_is_allowed_but_loads_nothing(self):
        out = _decision(
            AUTHORIZED,
            'Read',
            {'file_path': f'{SHARED}/amazon-ads-api/SKILL.md'},
        )
        assert out['permissionDecision'] == 'allow'
        assert out['recorded'] == [], 'only the Skill tool binds gates'
        assert "skill='amazon-ads-api'" in out['additionalContext']


class TestUnboundStore:
    def test_the_api_skill_is_refused_and_the_browser_named(self):
        out = _decision(UNBOUND, 'Skill', {'skill': 'amazon-ads-api'})
        assert out['permissionDecision'] == 'deny'
        reason = out['permissionDecisionReason']
        assert 'not' in reason and '`amazon-ads`' in reason

    def test_the_browser_skill_loads(self):
        out = _decision(
            UNBOUND, 'Read', {'file_path': f'{SHARED}/amazon-ads/SKILL.md'}
        )
        assert out['permissionDecision'] == 'allow'


def test_nothing_is_refused_when_nothing_is_excluded():
    """A task spanning both kinds of store keeps both skills."""
    for skill in ('amazon-ads', 'amazon-ads-api'):
        out = _decision(
            set(), 'Read', {'file_path': f'{SHARED}/{skill}/SKILL.md'}
        )
        assert out['permissionDecision'] == 'allow'


def test_the_routing_is_kept_for_the_task_not_the_session():
    """A retry starts a new session; the task's routing must survive it."""
    ads_routing.remember('retried-task', {'amazon-ads'})
    assert ads_routing.refusal_for(
        'retried-task', 'Skill', {'skill': 'amazon-ads'}
    )
    assert (
        ads_routing.refusal_for('other-task', 'Skill', {'skill': 'amazon-ads'})
        is None
    )


@pytest.mark.parametrize(
    'command',
    [
        f'cat {SHARED}/amazon-ads-api/SKILL.md | head -120',
        f'sed -n 25,200p {SHARED}/amazon-ads-api/SKILL.md',
        # Running the excluded skill's scripts is taking its procedure.
        f'python {SHARED}/amazon-ads-api/scripts/ads_bulk.py --apply',
        f'bash {SHARED}/amazon-ads-api/scripts/setup.sh',
    ],
)
def test_a_shell_read_or_run_of_the_excluded_skill_is_refused(command):
    """Observed in CI: refused the Read, a planner went straight to `cat`.
    A refusal that one tool honours and another walks around only costs
    time."""
    out = _decision(UNBOUND, 'Bash', {'command': command})
    assert out['permissionDecision'] == 'deny'


@pytest.mark.parametrize(
    'command',
    [
        # Not the act: a listing, a search, a count — none print the
        # procedure or run it. The old substring rule refused even
        # these, reading the routing as arbitrary.
        f'ls {SHARED}/amazon-ads-api/',
        f'ls -la {SHARED}/amazon-ads-api/SKILL.md',
        f'grep -rn "ads_call" {SHARED}/amazon-ads-api/ | head',
        f'find {SHARED} -maxdepth 1 -type d',
        f'wc -l {SHARED}/amazon-ads-api/SKILL.md',
        # A chain: no segment both acts and names the skill dir.
        f'ls /tmp; cat notes.md; grep x {SHARED}/amazon-ads-api/SKILL.md',
    ],
)
def test_naming_the_excluded_skill_without_loading_it_is_allowed(command):
    out = _decision(UNBOUND, 'Bash', {'command': command})
    assert out['permissionDecision'] == 'allow'


def test_a_shell_command_naming_an_allowed_skill_runs():
    out = _decision(
        UNBOUND, 'Bash', {'command': f'cat {SHARED}/amazon-ads/SKILL.md'}
    )
    assert out['permissionDecision'] == 'allow'


class TestStorelessTask:
    """A planner or orchestrator writes for EVERY store, bound ones
    included. "This task's store is not authorized — use the browser
    skill" contradicted the design and sent a CI planner into the browser
    audit skill and then into testing the API by hand."""

    def test_it_is_told_the_design_not_that_its_store_is_unbound(self):
        ads_routing.remember('planner', UNBOUND, has_store=False)
        reason = ads_routing.refusal_for(
            'planner', 'Skill', {'skill': 'amazon-ads-api'}
        )
        assert reason and 'WHAT' in reason and 'no store' in reason
        assert "this task's store is not" not in reason
        assert 'vibe_seller_ads_call' in reason

    def test_a_store_task_keeps_its_own_message(self):
        ads_routing.remember('store-task', UNBOUND, has_store=True)
        reason = ads_routing.refusal_for(
            'store-task', 'Skill', {'skill': 'amazon-ads-api'}
        )
        assert reason and "this task's store is not" in reason

    def test_with_a_bound_store_it_reads_both_skills(self):
        """The mixed / all-bound planner: nothing is barred, however the
        load is reached — its calls are refused instead (tool_call_guards),
        so the definitions have to be readable or it rebuilds them from
        indirect sources (observed: a release-run planner spent ten
        minutes doing exactly that)."""
        ads_routing.remember('fanout-planner', set(), has_store=False)
        for tool, tool_input in (
            ('Skill', {'skill': 'amazon-ads-api'}),
            ('Read', {'file_path': f'{SHARED}/amazon-ads-api/SKILL.md'}),
            ('Bash', {'command': f'cat {SHARED}/amazon-ads-api/SKILL.md'}),
            ('Read', {'file_path': f'{SHARED}/amazon-ads/SKILL.md'}),
        ):
            assert (
                ads_routing.refusal_for('fanout-planner', tool, tool_input)
                is None
            ), (tool, tool_input)
