"""A task that fails while `_wait_job_started` waits fails it fast.

A 150s "the fixture job never started" once hid the real story: the
agent refused the task outright, its error said so, the log never
appeared — and the assertion named the wrong thing. The wait now
polls the task too and fails the moment it does, with the agent's own
error in the message. Pinned here (red on the parent, whose wait knew
only the log) so the diagnosis stays a fact about the helper.
"""

import pytest

from tests.e2e import test_bg_wait_mechanism as bgwait


class _Server:
    def __init__(self, home):
        self.home = home


def test_a_failed_task_fails_the_wait_immediately(monkeypatch, tmp_path):
    polls = []

    def fake_get_task(_client, task_id):
        polls.append(task_id)
        return {'status': 'failed', 'error': 'no stores configured'}

    monkeypatch.setattr(bgwait, 'get_task', fake_get_task)
    with pytest.raises(AssertionError) as exc:
        bgwait._wait_job_started(None, _Server(tmp_path), 't1', timeout=10)
    assert 'the agent said: no stores configured' in str(exc.value)
    # Immediately — one poll, not the timeout's worth of waiting.
    assert polls == ['t1']


def test_a_live_task_keeps_waiting_for_the_log(monkeypatch, tmp_path):
    """A running task with no log yet is a wait, not a failure."""
    statuses = iter([
        {'status': 'running'},
        {'status': 'running'},
    ])
    monkeypatch.setattr(bgwait, 'get_task', lambda _c, _t: next(statuses))
    with pytest.raises(AssertionError) as exc:
        bgwait._wait_job_started(None, _Server(tmp_path), 't1', timeout=0.5)
    # The timeout message — the task never failed, the log never came.
    assert 'never started' in str(exc.value)


def test_the_log_still_wins_without_polling(monkeypatch, tmp_path):
    task_dir = tmp_path / 'tasks' / 't1'
    task_dir.mkdir(parents=True)
    (task_dir / 'reconcile.log').write_text('started', encoding='utf-8')

    def _no_poll(*_a):
        raise AssertionError('polled a task whose log already exists')

    monkeypatch.setattr(bgwait, 'get_task', _no_poll)
    log = bgwait._wait_job_started(None, _Server(tmp_path), 't1', timeout=5)
    assert log.exists()
