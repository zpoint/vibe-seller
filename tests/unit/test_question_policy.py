"""Which runs may wait on a person (app/ai/question_policy.py)."""

from types import SimpleNamespace

import pytest

from app.ai.question_policy import (
    DROPPED_WAIT_MARK,
    agent_wait_condition,
    may_wait_on_a_person,
    note_dropped_wait,
    policy_for,
    waits_on_a_person,
)

pytestmark = pytest.mark.unit


def _task(schedule_id=None, is_plan_only=False):
    return SimpleNamespace(
        schedule_id=schedule_id,
        is_plan_only=is_plan_only,
        parent_unattended=False,
    )


def test_scheduled_fire_declines():
    assert policy_for(_task(schedule_id='s1')) == 'decline'


def test_schedule_plan_authoring_run_may_ask():
    assert policy_for(_task(schedule_id='s1', is_plan_only=True)) == 'ask'


def test_task_without_schedule_may_ask():
    assert policy_for(_task()) == 'ask'


def test_missing_row_may_ask():
    assert policy_for(None) == 'ask'


MANUAL_WAIT = (
    'Done what I could.\n\n```wait-condition\n'
    'reason: waiting for your choice of shipping option\n'
    'check_strategy: manual\n```'
)
EMAIL_WAIT = (
    'Asked the carrier.\n\n```wait-condition\n'
    'reason: carrier reply\ncheck_strategy: email\nkeywords: ORD-1001\n```'
)


def test_scheduled_fire_may_not_wait_on_a_person():
    assert may_wait_on_a_person(_task(schedule_id='s1')) is False
    assert may_wait_on_a_person(_task(schedule_id='s1', is_plan_only=True))
    assert may_wait_on_a_person(_task())


def test_manual_wait_is_a_wait_on_a_person():
    assert waits_on_a_person({'check_strategy': 'manual'})
    assert not waits_on_a_person({})
    assert waits_on_a_person({'reason': 'x'})
    assert not waits_on_a_person({'check_strategy': 'email'})


def test_scheduled_fire_drops_its_wait_for_a_person():
    task = SimpleNamespace(id='t' * 8, schedule_id='s1', is_plan_only=False)
    assert agent_wait_condition(task, MANUAL_WAIT) is None


def test_scheduled_fire_keeps_its_wait_on_an_outside_event():
    task = SimpleNamespace(id='t' * 8, schedule_id='s1', is_plan_only=False)
    cond = agent_wait_condition(task, EMAIL_WAIT)
    assert cond['check_strategy'] == 'email'


def test_attended_task_keeps_its_wait_for_a_person():
    task = SimpleNamespace(
        id='t' * 8,
        schedule_id=None,
        is_plan_only=False,
        parent_unattended=False,
    )
    assert agent_wait_condition(task, MANUAL_WAIT)['check_strategy'] == (
        'manual'
    )


# ── note_dropped_wait: a wait signal nobody could read ──────────

BROKEN_WAIT = (
    'Done what I could.\n\n```wait-condition\n'
    'keywords: no reason line, unclosed shape'
)
UNRELATED_PROSE = (
    'I decided not to end with a wait-condition because the user is '
    'waiting right here.'
)


def _row(**extra):
    """A task row shape resolve_outcome/apply_outcome can read."""
    row = SimpleNamespace(
        id='t' * 8,
        accepted_result='Delivered report.',
        submitted_result=None,
        transcript_tail=None,
        error=None,
        error_category=None,
        review_gaps=None,
    )
    for key, value in extra.items():
        setattr(row, key, value)
    return row


class TestNoteDroppedWait:
    def test_broken_signal_appends_one_visible_caveat(self):
        """A wait-condition the parser cannot read must not vanish
        with the run: the caveat lands in the rendered result, where
        the user and an external client both read it."""
        task = _row()
        outcome = note_dropped_wait(task, BROKEN_WAIT)
        assert outcome is not None
        assert DROPPED_WAIT_MARK in task.result
        assert '未完成项 / Unmet' in task.result
        assert task.review_gaps is not None

    def test_appends_once_across_repeated_finalizers(self):
        """Finalizers run more than once; the caveat must not stack."""
        task = _row()
        assert note_dropped_wait(task, BROKEN_WAIT) is not None
        assert note_dropped_wait(task, BROKEN_WAIT) is None
        assert task.result.count(DROPPED_WAIT_MARK) == 1

    def test_parsed_block_never_notes_a_drop(self):
        """A wait the policy itself drops (a scheduled fire's manual
        wait) parses fine — that drop is the policy's own, not a
        broken signal, and is already logged there."""
        task = _row()
        assert note_dropped_wait(task, MANUAL_WAIT) is None
        assert task.review_gaps is None

    def test_prose_mentioning_a_wait_is_not_a_signal(self):
        task = _row()
        assert note_dropped_wait(task, UNRELATED_PROSE) is None
        assert task.review_gaps is None

    def test_existing_gaps_are_kept_not_replaced(self):
        task = _row(review_gaps='["refused: needs approval"]')
        note_dropped_wait(task, BROKEN_WAIT)
        assert 'refused: needs approval' in task.result
        assert DROPPED_WAIT_MARK in task.result

    def test_unfenced_trailing_block_parses_so_no_note(self):
        """The observed live shape: a bare trailing block. With the
        unfenced parse it parks the task instead of being dropped, so
        it must not produce a dropped-wait caveat."""
        task = _row()
        text = (
            'Done.\n\nwait-condition\nreason: waiting for a person\n'
            'check_strategy: manual'
        )
        assert note_dropped_wait(task, text) is None
