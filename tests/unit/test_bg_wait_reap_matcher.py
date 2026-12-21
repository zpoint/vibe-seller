"""The background-wait e2e's reap detector flags only a real reap.

The server log also carries the stall-reaper job's scheduler
bookkeeping, and APScheduler 3.11.4 started printing the job id
(``(id: stall_reaper)``) in those INFO lines. The detector must keep
ignoring that bookkeeping (and the reaper's own "not reaping" INFO
lines) while still flagging the reaper's WARNING action lines and a
force-close reason.
"""

from tests.e2e import test_bg_wait_mechanism as bgwait

_BENIGN_SCHEDULER_LINES = [
    # APScheduler 3.11.4: id in the scheduler/executor bookkeeping.
    '2026-12-21 05:04:53,288 apscheduler.scheduler INFO Added job '
    '"reap_stalled_running_tasks" (id: stall_reaper) to job store '
    '"default"',
    '2026-12-21 05:05:53,288 apscheduler.executors.default INFO '
    'Running job "reap_stalled_running_tasks (trigger: '
    'interval[0:01:00], next run at: 2026-12-21 05:06:53 UTC)" '
    '(id: stall_reaper, scheduled at 2026-12-21 '
    '05:05:53.288180+00:00)',
    '2026-12-21 05:05:53,296 apscheduler.executors.default INFO Job '
    '"reap_stalled_running_tasks (trigger: interval[0:01:00], next '
    'run at: 2026-12-21 05:06:53 UTC)" (id: stall_reaper) executed '
    'successfully',
    # APScheduler 3.11.3: the same bookkeeping without an id.
    '2026-12-17 08:50:22,950 apscheduler.scheduler INFO Added job '
    '"reap_stalled_running_tasks" to job store "default"',
    '2026-12-17 08:51:22,952 apscheduler.executors.default INFO '
    'Running job "reap_stalled_running_tasks (trigger: '
    'interval[0:01:00], next run at: 2026-12-17 08:52:22 UTC)" '
    '(scheduled at 2026-12-17 08:51:22.950793+00:00)',
    # The reaper itself declining to act is not a reap.
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper INFO Task abc '
    'silent for 12s but agent process is alive (request in flight) — '
    'deferring to the CLI stream-idle bound of 180s',
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper INFO Task abc '
    'stale for 20s but its launch is still preparing (no agent '
    'process yet) — not reaping',
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper INFO Task abc '
    'stale for 10s but its pipeline owner is unwinding a finished '
    'run — not reaping yet',
]

_REAL_REAP_LINES = [
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper WARNING '
    'Reaping stalled task abc (updated_at=x, threshold=y)',
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper WARNING Task '
    'abc silent for 400s WITH the agent process alive — past the '
    "stream-silence bound 300s (the CLI's own watchdog should have "
    'made the stream loud by now); reaping',
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper WARNING Task '
    'abc launch parked for 200s — past the launch bound of 180s; '
    'reaping as agent_launch_stalled',
    '2026-12-21 05:06:00,000 app.scheduler.stall_reaper WARNING Task '
    'abc stalled AFTER its deliverable was declared — marking '
    'COMPLETED (stream drop, not a task failure)',
]

_FORCE_CLOSE_LINES = [
    '2026-12-21 05:06:00,000 app.ai.claude_backend INFO turn close '
    'reason=hard_idle_75s',
    '2026-12-21 05:06:00,000 app.ai.claude_backend INFO turn close '
    'reason=quiescent_30s',
]


def test_scheduler_bookkeeping_and_deferrals_are_not_reaps():
    log = '\n'.join(_BENIGN_SCHEDULER_LINES) + '\n'
    assert bgwait._reap_offenders(log) == []


def test_every_reaper_action_line_is_flagged():
    for line in _REAL_REAP_LINES:
        assert bgwait._reap_offenders(line + '\n') == [line]


def test_force_close_reasons_are_flagged():
    for line in _FORCE_CLOSE_LINES:
        assert bgwait._reap_offenders(line + '\n') == [line]


def test_mixed_log_flags_only_the_real_reap():
    lines = _BENIGN_SCHEDULER_LINES + [_REAL_REAP_LINES[0]]
    offenders = bgwait._reap_offenders('\n'.join(lines) + '\n')
    assert offenders == [_REAL_REAP_LINES[0]]
