"""The background-wait e2e counts a wait's cost per RETURN.

A return is the agent coming back from a wait: a heartbeat wake while
parked, or an in-turn wait of its own that lasted a cadence (the
product allows a foreground wait up to the cadence). Counting per
heartbeat interval instead lumped a whole in-turn cadence wait into
one "wake" and failed an agent that came back once per cadence. The
per-return cap must still catch polling and a chatty wake.

The error case's refund correction lands mid-run, after store 3, so a
pre-run survey of the inputs cannot see it.
"""

import pytest

from tests.e2e import test_bg_wait_mechanism as bgwait

CADENCE = bgwait.HEARTBEAT_S


def _sizes(calls, start=0, end=10_000):
    return [len(r) for r in bgwait._wait_returns(calls, start, end)]


def test_an_in_turn_wait_of_a_cadence_is_one_return_per_cadence():
    # A heartbeat wake (peek + reply), then three in-turn waits of a
    # cadence each — one call per return.
    calls = [100, 104, 104 + CADENCE + 4, 104 + 2 * (CADENCE + 3)]
    calls.append(calls[-1] + CADENCE + 2)
    assert _sizes(calls) == [2, 1, 1, 1]


def test_parked_wakes_split_at_the_heartbeat_silence():
    calls = []
    t = 100
    for _ in range(4):
        calls += [t, t + 2, t + 5]
        t += 5 + CADENCE + 1
    assert _sizes(calls) == [3, 3, 3, 3]


@pytest.mark.parametrize('every', [3, 5, CADENCE - 4])
def test_polling_under_the_cadence_is_one_return_over_the_cap(every):
    calls = [100 + every * k for k in range(12)]
    assert _sizes(calls) == [12]


def test_a_chatty_wake_is_over_the_cap():
    assert _sizes([100, 102, 104, 106, 108]) == [5]


class _Server:
    def __init__(self, home):
        self.home = home


def test_the_refund_correction_lands_only_after_store_3(
    monkeypatch, tmp_path
):
    server = _Server(tmp_path)
    (tmp_path / 'knowledge' / 'scripts').mkdir(parents=True)
    bgwait._write_week_inputs(server)
    settlement = tmp_path / 'knowledge' / 'scripts' / 'settlement_export.csv'
    assert '−' not in settlement.read_text(encoding='utf-8')

    log = tmp_path / 'reconcile.log'
    lines = iter([
        '[10:00:00] start: 8 stores to reconcile this week\n',
        '[10:00:16] store 1/8: store-01 — 6 rows, 0 mismatch\n',
        '[10:00:48] store 3/8: store-03 — 6 rows, 0 mismatch\n',
    ])

    def fake_get_task(_client, _task_id):
        # Each poll: the correction has not landed yet; the job moves on.
        assert '−' not in settlement.read_text(encoding='utf-8')
        with log.open('a', encoding='utf-8') as fh:
            fh.write(next(lines))
        return {'status': 'running'}

    monkeypatch.setattr(bgwait, 'get_task', fake_get_task)
    monkeypatch.setattr(bgwait.time, 'sleep', lambda _s: None)
    bgwait._land_refund_correction(None, server, 't1', log)
    refund_rows = [
        line
        for line in settlement.read_text(encoding='utf-8').splitlines()
        if line.startswith(f'{bgwait.REFUND_STORE},')
    ]
    assert refund_rows[0].split(',')[2].startswith('−')
