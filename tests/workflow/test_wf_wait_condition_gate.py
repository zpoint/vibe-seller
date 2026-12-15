"""The wait-condition submission gate, end to end through the API.

One refusal, then the caveat path — the release-run shape the gate
exists for. A submitted result whose trailing wait-condition cannot be
read is refused ONCE with the working shape; whatever the agent does
next passes: a fixed block parks the task WAITING (no caveat), a
removed signal completes it (no caveat), a still-unreadable one
completes it with the finalize caveat the user approved. A result that
parses first try, or carries no wait signal at all, is never touched.
"""

import asyncio
import json

import pytest

from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

GOOD = (
    'Report ready.\n```wait-condition\nreason: waiting for the '
    'customer to confirm the shipping address\n```\n'
)
BROKEN = 'Report ready.\n```wait-condition\ncolour: red\n```\n'  # no reason:


async def _running_task(admin_client, install_fake_agent):
    """A task whose agent holds its turn open on a gate event.

    The scenario's ``gate`` holds the FakeAgent's turn open (the
    pattern the ad-changes gate tests use): while it is unset the
    task stays RUNNING, so the tests submit results through the real
    ``set_task_result`` door — the one the gate guards — and release
    the agent only when the scenario wants the run to end.
    """
    hold = asyncio.Event()
    install_fake_agent.default_scenario = FakeAgentScenario(
        result='narration', gate=hold
    )
    r = await admin_client.post('/api/stores', json={'name': 'Wait Gate Store'})
    store_id = r.json()['id']
    r = await admin_client.post(
        '/api/tasks',
        json={'title': 'wait gate', 'store_id': store_id},
    )
    task_id = r.json()['id']
    for _ in range(200):
        data = (await admin_client.get(f'/api/tasks/{task_id}')).json()
        if data['status'] == 'running':
            return task_id, hold
        await asyncio.sleep(0.02)
    raise AssertionError('task never reached running')


async def _submit(admin_client, task_id, text):
    return await admin_client.post(
        f'/api/tasks/{task_id}/result', json={'result': text}
    )


async def _finish(admin_client, task_id, hold, want):
    """Release the agent and wait for the run to settle on *want*."""
    hold.set()
    for status in want:
        await wait_for_task(admin_client, task_id, status)


async def test_first_try_parses_no_interception(
    admin_client, install_fake_agent
):
    """a — a readable wait goes straight to WAITING; the gate never
    speaks (a 200 on the submission, no caveat on the task)."""
    task_id, hold = await _running_task(admin_client, install_fake_agent)
    r = await _submit(admin_client, task_id, GOOD)
    assert r.status_code == 200, r.text
    await _finish(admin_client, task_id, hold, ['waiting'])
    task = (await admin_client.get(f'/api/tasks/{task_id}')).json()
    assert not task.get('review_gaps'), task.get('review_gaps')


async def test_wrong_then_right_gets_one_refusal_then_waits(
    admin_client, install_fake_agent
):
    """b — refused once, the fixed block parks WAITING, no caveat."""
    task_id, hold = await _running_task(admin_client, install_fake_agent)
    r = await _submit(admin_client, task_id, BROKEN)
    assert r.status_code == 400, r.text
    assert "can't read" in r.text, r.text
    r = await _submit(admin_client, task_id, GOOD)
    assert r.status_code == 200, r.text
    await _finish(admin_client, task_id, hold, ['waiting'])
    task = (await admin_client.get(f'/api/tasks/{task_id}')).json()
    assert not task.get('review_gaps'), task.get('review_gaps')


async def test_wrong_then_removed_completes_without_a_caveat(
    admin_client, install_fake_agent
):
    """c — refused once, the agent drops the wait; completed, clean."""
    task_id, hold = await _running_task(admin_client, install_fake_agent)
    r = await _submit(admin_client, task_id, BROKEN)
    assert r.status_code == 400, r.text
    r = await _submit(
        admin_client, task_id, 'Report ready. Nothing to wait for.'
    )
    assert r.status_code == 200, r.text
    await _finish(admin_client, task_id, hold, ['completed'])
    task = (await admin_client.get(f'/api/tasks/{task_id}')).json()
    assert not task.get('review_gaps'), task.get('review_gaps')


async def test_wrong_twice_passes_with_the_approved_caveat(
    admin_client, install_fake_agent
):
    """d — refused once; the second unreadable submission passes,
    completes, and carries the finalize caveat — never a second
    refusal."""
    task_id, hold = await _running_task(admin_client, install_fake_agent)
    r = await _submit(admin_client, task_id, BROKEN)
    assert r.status_code == 400, r.text
    r = await _submit(
        admin_client, task_id, BROKEN + 'Still cannot fence it.\n'
    )
    assert r.status_code == 200, r.text
    await _finish(admin_client, task_id, hold, ['completed'])
    task = (await admin_client.get(f'/api/tasks/{task_id}')).json()
    gaps = task.get('review_gaps')
    assert gaps, 'the dropped wait must be visible'
    assert 'wait-condition 未生效 / wait not applied' in gaps, gaps
    # The refusal's own reason is not shipped beside the caveat: the
    # round was spent, what is left is the user-approved note.
    assert "can't read" not in gaps, gaps


async def test_no_wait_signal_is_never_touched(
    admin_client, install_fake_agent
):
    """e — no marker, no gate: completed on the first submission."""
    task_id, hold = await _running_task(admin_client, install_fake_agent)
    r = await _submit(
        admin_client, task_id, 'All orders shipped. Nothing to wait for.'
    )
    assert r.status_code == 200, r.text
    await _finish(admin_client, task_id, hold, ['completed'])
    task = (await admin_client.get(f'/api/tasks/{task_id}')).json()
    assert not task.get('review_gaps'), task.get('review_gaps')
    assert 'wait' not in json.dumps(task.get('wait_condition') or {})
