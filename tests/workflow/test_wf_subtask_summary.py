"""A parent's final answer is written by its own agent, from its
sub-tasks' results.

Once every sub-task has ended, the parent is woken and its agent runs a
turn with each sub-task's outcome (``children_done_context``). The
server never assembles the answer itself: it used to overwrite the
parent's result with one ✓/✗ section per sub-task, which replaced a
report the parent had written in its own turn, and nothing ever
checked the sub-tasks' numbers against it.

Pinned here: the wake and its context, one wake for sub-tasks ending
together, sub-tasks that end while the parent is still in its own turn
(including one whose parent notice lands only after that turn ended),
a follow-up on the parent not summarising unchanged sub-tasks again,
and a server restart that kills a running sub-task.
"""

import asyncio
import json

import pytest

from app.database import get_db
from app.main import app as _app
from app.models.task import Task
from app.scheduler import waiting
from tests.workflow.conftest import real_sleep, wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = [pytest.mark.workflow, pytest.mark.usefixtures('live_queue')]

OWN_REPORT = '## Own report\n\n| store | estimate |\n|---|---|\n| a | 300 |'
SUMMARY = '## Final answer\n\nstore-a confirmed 300; store-b has no data.'


async def _store(client, name: str) -> str:
    r = await client.post('/api/stores', json={'name': name})
    assert r.status_code == 200, r.text
    return r.json()['id']


async def _parent(client, fake, **scenario) -> str:
    fake.default_scenario = FakeAgentScenario(**scenario)
    r = await client.post(
        '/api/tasks', json={'title': 'Compare stores', 'plan_mode': False}
    )
    assert r.status_code == 200, r.text
    return r.json()['id']


async def _child(
    client, fake, parent_id: str, store_id: str, title: str, **scenario
) -> str:
    fake.default_scenario = FakeAgentScenario(**scenario)
    r = await client.post(
        '/api/tasks',
        json={
            'title': title,
            'store_id': store_id,
            'parent_task_id': parent_id,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()['id']


def _runs(fake, task_id: str) -> list:
    return fake.get_calls(task_id=task_id, action='run')


async def _messages(client, task_id: str) -> list[dict]:
    r = await client.get(f'/api/tasks/{task_id}/messages')
    assert r.status_code == 200, r.text
    return r.json()


async def _edit(task_id: str, **fields) -> None:
    db_gen = _app.dependency_overrides[get_db]()
    db = await db_gen.__anext__()
    try:
        task = await db.get(Task, task_id)
        for k, v in fields.items():
            setattr(task, k, v)
        await db.commit()
    finally:
        await db_gen.aclose()


async def _pre_upgrade_parent(client, fake) -> tuple[str, int]:
    """A parent summarised before the snapshot column existed: the
    completed row a previous version leaves behind (snapshot NULL)."""
    parent_id = await _parent(client, fake, result=OWN_REPORT)
    await wait_for_task(client, parent_id, target='completed')
    kid = await _child(
        client,
        fake,
        parent_id,
        await _store(client, 'pre-upgrade'),
        'work',
        result='done',
    )
    await wait_for_task(client, kid, target='completed')
    fake.scenarios[parent_id] = FakeAgentScenario(result=SUMMARY)
    await wait_for_task(client, parent_id, target='completed')
    before = len(_runs(fake, parent_id))
    assert before == 2
    await _edit(parent_id, children_snapshot=None)
    return parent_id, before


async def _wait_for_result(client, task_id: str, expected: str) -> dict:
    """Poll a reopened task to completion, leaving room for a wrongly
    queued summary turn to run and show up in its call count."""
    for _ in range(200):
        await real_sleep(0.05)
        task = (await client.get(f'/api/tasks/{task_id}')).json()
        if task['status'] == 'completed' and task['result'] == expected:
            break
    await real_sleep(0.3)
    return (await client.get(f'/api/tasks/{task_id}')).json()


class TestTheParentWritesTheAnswer:
    async def test_woken_with_every_outcome_and_its_report_kept(
        self, admin_client, install_fake_agent
    ):
        fake = install_fake_agent
        parent_id = await _parent(admin_client, fake, result=OWN_REPORT)
        await wait_for_task(admin_client, parent_id, target='completed')

        sa = await _store(admin_client, 'summary-a')
        sb = await _store(admin_client, 'summary-b')
        gate = asyncio.Event()
        answers: dict[str, str] = {}
        a = await _child(
            admin_client,
            fake,
            parent_id,
            sa,
            'Orders store-a',
            gate=gate,
            result_fn=answers.__getitem__,
        )
        b = await _child(
            admin_client,
            fake,
            parent_id,
            sb,
            'Orders store-b',
            gate=gate,
            result_fn=answers.__getitem__,
        )
        answers.update({a: 'store-a: 300', b: 'store-b: no data'})
        fake.scenarios[parent_id] = FakeAgentScenario(result=SUMMARY)
        gate.set()
        await wait_for_task(admin_client, a, target='completed')
        await wait_for_task(admin_client, b, target='completed')

        parent = await wait_for_task(
            admin_client, parent_id, target='completed'
        )
        # The agent's own answer, not a server-assembled ✓/✗ list.
        assert parent['result'] == SUMMARY
        runs = _runs(fake, parent_id)
        assert len(runs) == 2
        woken = runs[-1].prompt
        # Imported here: on pre-fix code this test must fail on the
        # behaviour, not stop the module from collecting.
        from app.subtask_results import (  # noqa: PLC0415
            CHILDREN_DONE_INSTRUCTION,
        )

        assert CHILDREN_DONE_INSTRUCTION in woken
        assert '### ✓ Orders store-a\n\nstore-a: 300' in woken
        assert '### ✓ Orders store-b\n\nstore-b: no data' in woken
        # Its earlier report is what it builds on, and it stays in the
        # transcript as that turn's answer.
        assert OWN_REPORT in woken
        results = [
            m['content']
            for m in await _messages(admin_client, parent_id)
            if m['role'] == 'result'
        ]
        assert results == [OWN_REPORT, SUMMARY]

    async def test_subtasks_ending_together_wake_it_once(
        self, admin_client, install_fake_agent
    ):
        fake = install_fake_agent
        parent_id = await _parent(admin_client, fake)
        await wait_for_task(admin_client, parent_id, target='completed')

        gate = asyncio.Event()
        kids = [
            await _child(
                admin_client,
                fake,
                parent_id,
                await _store(admin_client, f'together-{n}'),
                f'work {n}',
                gate=gate,
            )
            for n in range(3)
        ]
        gate.set()
        for kid in kids:
            await wait_for_task(admin_client, kid, target='completed')
        await wait_for_task(admin_client, parent_id, target='completed')

        assert len(_runs(fake, parent_id)) == 2

    async def test_a_followup_on_the_parent_does_not_summarise_again(
        self, admin_client, install_fake_agent
    ):
        """The parent's last summary is remembered: a user follow-up
        turn on the parent completes with its own answer, never
        another summary of unchanged sub-tasks."""
        fake = install_fake_agent
        parent_id = await _parent(admin_client, fake, result=OWN_REPORT)
        await wait_for_task(admin_client, parent_id, target='completed')
        kid = await _child(
            admin_client,
            fake,
            parent_id,
            await _store(admin_client, 'followup-parent'),
            'work',
            result='done',
        )
        await wait_for_task(admin_client, kid, target='completed')
        fake.scenarios[parent_id] = FakeAgentScenario(result=SUMMARY)
        await wait_for_task(admin_client, parent_id, target='completed')
        before = len(_runs(fake, parent_id))
        assert before == 2

        fake.scenarios[parent_id] = FakeAgentScenario(result='FOLLOW-UP ANSWER')
        r = await admin_client.post(
            f'/api/tasks/{parent_id}/messages',
            json={'content': 'explain more'},
        )
        assert r.status_code == 200, r.text
        parent = {}
        for _ in range(200):
            await real_sleep(0.05)
            parent = (await admin_client.get(f'/api/tasks/{parent_id}')).json()
            if (
                parent['status'] == 'completed'
                and parent['result'] == 'FOLLOW-UP ANSWER'
            ):
                break
        assert parent.get('result') == 'FOLLOW-UP ANSWER', parent
        runs = _runs(fake, parent_id)
        assert len(runs) == before + 1
        assert '### ✓ work' not in runs[-1].prompt


class TestSubtasksThatEndDuringTheParentsTurn:
    async def test_the_turns_end_queues_the_summary(
        self, admin_client, install_fake_agent
    ):
        """Sub-tasks can end before the turn that created them does (a
        browser that fails to start ends one in seconds). The parent
        was busy, so nothing woke it; its run's end must — and the
        summary turn starts once that run has let go of the task,
        without waiting for the periodic reconciler."""
        fake = install_fake_agent
        hold = asyncio.Event()
        parent_id = await _parent(admin_client, fake, gate=hold)
        await fake.wait_started(parent_id)

        kid = await _child(
            admin_client,
            fake,
            parent_id,
            await _store(admin_client, 'early-end'),
            'quick work',
            result='done early',
        )
        await wait_for_task(admin_client, kid, target='completed')
        assert len(_runs(fake, parent_id)) == 1

        hold.set()
        await wait_for_task(admin_client, parent_id, target='completed')

        runs = _runs(fake, parent_id)
        assert len(runs) == 2
        assert '### ✓ quick work\n\ndone early' in runs[-1].prompt

    async def test_a_subtask_noticed_after_the_parent_turn_ends(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """A sub-task's end is committed before its parent is told.
        The parent's turn can end in that gap: its finalise reads the
        sub-task terminal, the parent has not been told yet. The
        parent must not complete with its own text — its run's end has
        to queue the summary turn anyway."""
        fake = install_fake_agent
        hold = asyncio.Event()
        parent_id = await _parent(
            admin_client, fake, gate=hold, result='OWN ANSWER'
        )
        await fake.wait_started(parent_id)
        fake.scenarios[parent_id] = FakeAgentScenario(result=SUMMARY)

        # Hold the sub-task's "your parent's children are done" notice
        # back until the parent's own turn has ended.
        from app import task_finalize  # noqa: PLC0415
        from app.task_finalize import (  # noqa: PLC0415
            check_parent_completion,
        )

        notice = asyncio.Event()
        real = check_parent_completion

        async def delayed(task, db):
            if task.parent_task_id:
                await notice.wait()
            await real(task, db)

        monkeypatch.setattr(task_finalize, 'check_parent_completion', delayed)
        kid = await _child(
            admin_client,
            fake,
            parent_id,
            await _store(admin_client, 'slow-notice'),
            'quick work',
            result='done early',
        )
        await wait_for_task(admin_client, kid, target='completed')
        try:
            hold.set()
            parent = await wait_for_task(
                admin_client, parent_id, target='completed', timeout=10
            )
        finally:
            notice.set()
        assert parent['result'] == SUMMARY
        runs = _runs(fake, parent_id)
        assert len(runs) == 2
        assert '### ✓ quick work\n\ndone early' in runs[-1].prompt


class TestAParentSummarisedBeforeTheUpgrade:
    async def test_followup_on_a_pre_upgrade_parent_does_not_resummarise(
        self, admin_client, install_fake_agent
    ):
        """A parent completed before children_snapshot existed carries
        a NULL snapshot. A follow-up turn on it must complete with its
        own answer — not queue another summary of outcomes it already
        summarised before the upgrade."""
        fake = install_fake_agent
        parent_id, before = await _pre_upgrade_parent(admin_client, fake)
        fake.scenarios[parent_id] = FakeAgentScenario(result='FOLLOW-UP ANSWER')
        r = await admin_client.post(
            f'/api/tasks/{parent_id}/messages',
            json={'content': 'explain more'},
        )
        assert r.status_code == 200, r.text
        parent = await _wait_for_result(
            admin_client, parent_id, 'FOLLOW-UP ANSWER'
        )
        assert parent['status'] == 'completed'
        assert parent['result'] == 'FOLLOW-UP ANSWER'
        runs = _runs(fake, parent_id)
        assert len(runs) == before + 1
        assert '### ✓ work' not in runs[-1].prompt

    async def test_retry_of_a_pre_upgrade_parent_does_not_resummarise(
        self, admin_client, install_fake_agent
    ):
        """Same row reached through Retry: the fresh run answers the
        original request itself, with no extra summary turn."""
        fake = install_fake_agent
        parent_id, before = await _pre_upgrade_parent(admin_client, fake)
        fake.scenarios[parent_id] = FakeAgentScenario(result='RETRY ANSWER')
        r = await admin_client.post(f'/api/tasks/{parent_id}/retry')
        assert r.status_code == 200, r.text
        parent = await _wait_for_result(admin_client, parent_id, 'RETRY ANSWER')
        assert parent['status'] == 'completed'
        assert parent['result'] == 'RETRY ANSWER'
        runs = _runs(fake, parent_id)
        assert len(runs) == before + 1
        assert '### ✓ work' not in runs[-1].prompt


class TestARestartMidSubtask:
    async def test_the_killed_subtask_still_wakes_the_parent(
        self, admin_client, install_fake_agent, live_queue
    ):
        """The server restarts while a sub-task runs: boot marks it
        failed, and the waiting checker wakes its parent, whose agent
        is told the sub-task was cut off."""
        fake = install_fake_agent
        parent_id = await _parent(admin_client, fake)
        await wait_for_task(admin_client, parent_id, target='completed')
        kid = await _child(
            admin_client,
            fake,
            parent_id,
            await _store(admin_client, 'restarted'),
            'long work',
        )
        await wait_for_task(admin_client, kid, target='completed')
        await wait_for_task(admin_client, parent_id, target='completed')
        # Put the tree back as a restart finds it: the sub-task
        # mid-run, the parent waiting on it.
        await _edit(kid, status='running', result=None)
        await _edit(
            parent_id,
            status='waiting',
            wait_condition=json.dumps({'strategy': 'children'}),
        )
        before = len(_runs(fake, parent_id))

        await live_queue._recover_from_db()
        killed = await wait_for_task(admin_client, kid, target='failed')
        assert killed['error_category'] == 'server_restart'

        await waiting.check_waiting_tasks()
        await wait_for_task(admin_client, parent_id, target='completed')
        runs = _runs(fake, parent_id)
        assert len(runs) == before + 1
        assert (
            '### ✗ long work\n\nServer restarted while task was active'
            in runs[-1].prompt
        )
