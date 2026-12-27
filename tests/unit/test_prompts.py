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

    The prompt must say when the evidence is enough: record the result
    once the evidence answers the question, keep action-level
    confirmation, treat a wider scope as a question to offer the user
    rather than start on, record again only if further checking changes
    the answer, and end a partial run with `incomplete`.
    """

    @staticmethod
    def _flat(text: str) -> str:
        return ' '.join(text.split())

    def test_record_result_once_evidence_answers(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert 'The user wants the answer they asked for' in text
        assert 'Once the evidence answers it, record the result' in text
        assert 'what it rests on (which source confirmed it)' in text
        assert 'how confident you are' in text
        assert (
            'A further check is worth its minutes only if it could '
            'change that answer' in text
        )

    def test_action_confirmation_is_part_of_the_step(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert (
            'confirming that a click or submit took effect is part of '
            'the step itself and stays' in text
        )

    def test_wider_scope_is_a_plain_line_in_the_result(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert (
            'A wider scope — other SKUs, marketplaces, windows or '
            'history — is a new question, not part of the one asked' in text
        )
        assert 'add one plain line at the end of the result offering it' in text
        assert 'for the user to take up in a follow-up' in text
        assert 'then finish the task without starting it' in text
        assert (
            'If further checking does change the answer, record the '
            'updated result' in text
        )

    def test_fix_request_is_a_path_not_a_form_visit(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert (
            'When the user asks how to fix something, the answer is the '
            'fix path' in text
        )
        assert 'where to go and what to change' in text
        assert (
            "the skill, the store's knowledge or the platform's own help"
            in text
        )
        assert (
            'Opening the form to check it is part of making the change, '
            'which is a separate request' in text
        )
        assert 'name the path and record without making the change' in text
        start = text.index('When the user asks how to fix something')
        principle = text[start : start + 400]
        assert 'Amazon' not in principle and 'FBM' not in principle

    def test_unreachable_check_is_a_caveat_in_the_result(self):
        text = self._flat(DESIGN_SYSTEM_PROMPT)
        assert 'any check you could not reach as a caveat' in text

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
        assert 'add one plain line at the end of the result offering it' in text
        assert 'the exact click they can do' in text
        assert '`incomplete` naming what is missing' in text


class TestFiguresAreComputedWithATool:
    """A calculated figure comes from a tool, not the model's head.

    The result prompt asks that any calculated figure be computed with a
    tool (python through Bash) and written as the tool computed it.
    """

    def test_the_result_prompt_asks_for_a_tool_for_figures(self):
        for prompt in (DESIGN_SYSTEM_PROMPT, DESIGN_SYSTEM_PROMPT_AUTO):
            text = ' '.join(prompt.split())
            assert (
                'Any figure you calculate is computed with a tool '
                '(python through Bash), not in your head' in text
            )
            assert 'write the figure the tool computed' in text
