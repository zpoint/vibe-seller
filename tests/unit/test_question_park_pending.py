"""A question is pending only while the task can still take an answer."""

import pytest

from app import question_park
from app.models.task import Task

pytestmark = pytest.mark.unit

LIVE = {'request_id': 'r1', 'questions': [{'question': 'Which one?'}]}


@pytest.mark.parametrize('status', ['completed', 'failed'])
def test_an_ended_task_has_no_pending_question(monkeypatch, status):
    """A stop that lands on a question being parked leaves the session's
    question behind; the ended task no longer waits on it."""
    monkeypatch.setattr(
        question_park.agent_manager,
        'get_pending_questions',
        lambda _task_id: LIVE,
    )
    task = Task(title='t', status=status)
    assert question_park.pending_question_for('t1', task) is None


def test_a_running_task_keeps_its_live_question(monkeypatch):
    monkeypatch.setattr(
        question_park.agent_manager,
        'get_pending_questions',
        lambda _task_id: LIVE,
    )
    task = Task(title='t', status='running')
    told = question_park.pending_question_for('t1', task)
    assert told['request_id'] == 'r1' and told['source'] == 'live'
