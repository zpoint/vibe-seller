"""Unit: the wait-condition submission gate's judgement.

The gate spends its one round on the agent — an unreadable
wait-condition in a submitted result is refused once with the working
shape — then goes silent: the second unreadable submission passes to
the finalize caveat (``note_dropped_wait``), never a second refusal.
"""

import pytest

import app.ai.stop_gates as stop_gates
from app.ai.stop_gates import (
    attempt_count,
    record_attempt,
    wait_condition as gate,
)

pytestmark = pytest.mark.unit

GOOD_FENCED = (
    'Done for now.\n```wait-condition\nreason: waiting for the '
    'customer to confirm the colour\n```\n'
)
GOOD_BARE = 'Done for now.\nwait-condition\nreason: waiting for the customer\n'
BROKEN = 'Done for now.\n```wait-condition\ncolour: red\n```\n'  # no reason:
BARE_EMPTY = 'Done for now.\nwait-condition\n'  # marker, nothing after
NO_SIGNAL = 'All orders shipped. Nothing to wait for.'


@pytest.fixture(autouse=True)
def _clean_attempts():
    stop_gates._attempts.clear()
    yield
    stop_gates._attempts.clear()


def test_a_parsing_block_passes_silently():
    for text in (GOOD_FENCED, GOOD_BARE):
        assert gate.check(text, 't1') is None, text


def test_no_signal_passes_silently():
    assert gate.check(NO_SIGNAL, 't1') is None


def test_an_unreadable_signal_is_denied_once_with_the_shape():
    for text in (BROKEN, BARE_EMPTY):
        deny = gate.check(text, 't1')
        assert deny is not None, text
        assert deny.gate == gate.GATE
        assert "can't read" in deny.reason
        assert '```wait-condition' in deny.reason
        assert 'reason:' in deny.reason


def test_after_its_round_the_gate_stays_silent():
    # The framework spent the round (apply_round's record_attempt ran
    # when the first denial was refused); the second unreadable
    # submission must pass to the finalize caveat, not back here.
    assert gate.check(BROKEN, 't1') is not None
    record_attempt('t1', gate.GATE)
    assert gate.check(BROKEN, 't1') is None
    assert gate.check(BARE_EMPTY, 't1') is None


def test_a_fresh_round_on_another_task():
    record_attempt('t-other', gate.GATE)
    assert gate.check(BROKEN, 't1') is not None


def test_attempt_count_peeks_without_incrementing():
    assert attempt_count('t1', gate.GATE) == 0
    record_attempt('t1', gate.GATE)
    assert attempt_count('t1', gate.GATE) == 1
    assert attempt_count('t1', gate.GATE) == 1  # a peek, not an increment
