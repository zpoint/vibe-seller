"""Unit tests for prompt loading and auto-mode derivation."""

import pytest

from app.prompts import DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO

pytestmark = pytest.mark.unit


class TestPromptAutoDerivation:
    def test_auto_prompt_strips_plan_sections(self):
        """DESIGN_SYSTEM_PROMPT_AUTO has no ExitPlanMode or plan output."""
        # Plan mode prompt contains plan-specific sections
        assert 'ExitPlanMode' in DESIGN_SYSTEM_PROMPT
        assert 'Phase 3 — Plan Output' in DESIGN_SYSTEM_PROMPT

        # Auto mode prompt strips them
        assert 'ExitPlanMode' not in DESIGN_SYSTEM_PROMPT_AUTO
        assert '## Phase 3 — Plan Output' not in DESIGN_SYSTEM_PROMPT_AUTO

    def test_auto_prompt_preserves_shared_sections(self):
        """Knowledge Recall, the questions phase, etc. are preserved."""
        assert 'Knowledge Recall' in DESIGN_SYSTEM_PROMPT_AUTO
        assert 'Phase 2 — Questions' in DESIGN_SYSTEM_PROMPT_AUTO
        assert 'Keeping knowledge correct' in DESIGN_SYSTEM_PROMPT_AUTO
        assert 'Subagent Delegation' in DESIGN_SYSTEM_PROMPT_AUTO

    def test_auto_prompt_no_plan_mode_delimiters(self):
        """HTML comment delimiters are stripped, not visible."""
        assert 'PLAN_MODE_ONLY' not in DESIGN_SYSTEM_PROMPT_AUTO


class TestAnswerWhenEvidenceAnswers:
    """A task answers the user's question from the evidence it has.

    An agent that wrote the answer in its reasoning and kept probing a
    UI it could not reach ran for 90 minutes without a result. The
    prompt must say when the evidence is enough: answer now, state
    confidence and the one remaining check, treat an unreachable check
    as a caveat, and end a partial run with `incomplete`.
    """

    @staticmethod
    def _flat(text: str) -> str:
        return ' '.join(text.split())

    def test_record_result_as_soon_as_evidence_answers(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert 'Record the result as soon as the evidence answers' in text
        assert 'what it rests on (which source confirmed it)' in text
        assert 'how confident you are' in text
        assert 'one check that would settle' in text
        assert 'who can do it' in text

    def test_further_checks_are_refinements_by_recording_again(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert (
            'call `vibe_seller_set_task_result` again with the updated '
            'result' in text
        )
        assert 'the user reads the latest one' in text
        assert 'further checks are refinements, not blockers' in text

    def test_unreachable_check_is_a_caveat_in_the_result(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert 'a check you could not reach is a caveat in the result' in text

    def test_same_check_failing_means_another_way_or_hand_it_over(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert 'When the same check keeps failing' in text
        assert 'try a different approach' in text
        assert 'official help' in text and 'web search' in text
        assert 'hand the remaining step to the user' in text
        assert 'the exact click they can do' in text
        assert 'A partial result is a normal ending' in text

    def test_partial_result_is_named_incomplete_not_an_error(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert '`incomplete` naming what is missing' in text
        assert 'Partial: both, the error saying what is missing' not in text

    def test_scale_effort_line_says_record_once_evidence_answers(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert (
            'record the result once the evidence answers the question' in text
        )

    def test_auto_prompt_keeps_the_guidance(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT_AUTO)
        assert 'further checks are refinements, not blockers' in text
        assert 'the exact click they can do' in text
        assert '`incomplete` naming what is missing' in text
