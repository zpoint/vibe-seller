"""The schedule-draft scope the user named reaches the agent's call.

A release e2e (MiniMax) failed
``test_a_store_task_does_not_draft_for_all_stores``: in a store task
whose user had only asked to total an export, the agent drafted a
schedule nobody asked for, scoped to the task's own store — it read
"the user wants this to repeat" off the task's title. That quiet
store draft was the FIRST ``vibe_seller_draft_schedule`` call in the
task's history, and the user's later all-stores ask was measured
against it. The server already refuses a scope a task cannot draft
(``schedule_scope_outside_store``); the contract that the draft and
its scope come from the user's words lives on the agent-facing
surface the model reads when it fills the call — the scope param was
a menu of three values with no rule for choosing, which is where the
quiet narrowing came from.
"""

import pytest

from app.mcp_schedule_tool_schemas import SCHEDULE_DRAFT_TOOLS
from app.prompts import DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO

pytestmark = pytest.mark.unit

_TOOL = SCHEDULE_DRAFT_TOOLS[0]


def _flat(text: str) -> str:
    return ' '.join(text.split())


class TestTheScopeComesFromTheUsersAsk:
    def test_the_scope_param_names_its_source(self):
        desc = _flat(_TOOL['inputSchema']['properties']['scope']['description'])
        assert 'the user asked for' in desc

    def test_the_scope_param_forbids_the_quiet_narrowing(self):
        # The server refuses a scope this conversation cannot draft;
        # the agent must not pre-narrow to one it can.
        desc = _flat(_TOOL['inputSchema']['properties']['scope']['description'])
        assert 'Never narrow' in desc
        assert 'refuses' in desc


class TestTheDraftIsAskedFor:
    def test_the_tool_is_called_on_the_users_words(self):
        desc = _flat(_TOOL['description'])
        assert "the user's words in this conversation" in desc

    def test_a_title_or_inferred_cadence_is_not_a_request(self):
        # The failing agent drafted off the task's title ("Weekly
        # sales by SKU") with no request in the conversation at all.
        desc = _flat(_TOOL['description'])
        assert 'is not a request' in desc

    def test_the_base_prompt_ties_the_call_to_the_users_words(self):
        for text in (DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO):
            flat = _flat(text)
            assert 'with the scope they named' in flat
