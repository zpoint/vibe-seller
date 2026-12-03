"""What a woken parent is told: one readable section per sub-task."""

from types import SimpleNamespace

import pytest

from app.subtask_results import (
    CHILDREN_DONE_INSTRUCTION,
    MAX_CHILD_CHARS,
    child_sections,
    children_done_context,
)
from app.task_states import TaskStatus

pytestmark = pytest.mark.unit


def _kid(title, status, result=None, error=None):
    return SimpleNamespace(
        id='0123456789ab',
        title=title,
        status=status,
        result=result,
        error=error,
    )


def test_each_subtask_is_its_own_section():
    body = child_sections(
        [
            _kid(
                'Open orders — store-a',
                TaskStatus.COMPLETED,
                result='store-a has 12 open orders.',
            ),
            _kid(
                'Open orders — store-b',
                TaskStatus.FAILED,
                error='Not signed in to the seller center.',
            ),
        ],
    )
    sections = body.split('\n\n### ')
    assert len(sections) == 2
    assert sections[0] == (
        '### ✓ Open orders — store-a\n\nstore-a has 12 open orders.'
    )
    assert sections[1] == (
        '✗ Open orders — store-b\n\nNot signed in to the seller center.'
    )


def test_a_short_result_is_kept_whole():
    # The answer is often after a sentence of context; a 200-char cut
    # used to drop it.
    text = 'Checked the orders page after signing in. ' * 8 + 'Total: 42.'
    assert len(text) < MAX_CHILD_CHARS
    body = child_sections([_kid('a', TaskStatus.COMPLETED, text)])
    assert body.endswith('Total: 42.')


def test_a_long_result_is_cut_at_a_word_with_a_pointer():
    text = 'word ' * MAX_CHILD_CHARS
    body = child_sections([_kid('a', TaskStatus.COMPLETED, text)])
    body = body.split('\n\n', 1)[1]
    assert body.endswith('word … (full result in the subtask)')
    assert len(body) < MAX_CHILD_CHARS + 50


def test_the_wake_context_asks_for_the_answer_then_lists_every_subtask():
    ctx = children_done_context([
        _kid('store-a', TaskStatus.COMPLETED, result='12 open orders.'),
        _kid('store-b', TaskStatus.FAILED, error='Not signed in.'),
    ])
    assert ctx.startswith(CHILDREN_DONE_INSTRUCTION)
    assert 'vibe_seller_set_task_result' in ctx
    assert '### ✓ store-a\n\n12 open orders.' in ctx
    assert '### ✗ store-b\n\nNot signed in.' in ctx
