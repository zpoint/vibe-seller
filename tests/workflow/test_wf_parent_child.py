"""Workflow tests for parent-child task lifecycle.

Covers:
- Parent waits for children (WAITING with strategy=children)
- Once all children are terminal, the parent's own agent is woken with
  their outcomes and writes the answer
- Parent reopens (WAITING) when a completed child gets follow-up
- Parent reopens when a failed child is retried
- Mixed child statuses (some complete, some fail)
"""

import asyncio

import pytest

from app import task_children, task_finalize, task_runner_exec
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = [pytest.mark.workflow, pytest.mark.usefixtures('live_queue')]


async def _create_store(client, name='Parent-Child Store'):
    r = await client.post('/api/stores', json={'name': name})
    assert r.status_code == 200
    return r.json()['id']


async def _create_parent_and_execute(client):
    """Create a no-store parent task in Auto and wait for completion."""
    r = await client.post(
        '/api/tasks',
        json={'title': 'Parent task', 'plan_mode': False},
    )
    assert r.status_code == 200
    parent_id = r.json()['id']
    data = await wait_for_task(
        client, parent_id, target='completed', timeout=10
    )
    assert data['status'] == 'completed'
    return parent_id


class TestParentWaitsForChildren:
    """Parent stays WAITING until all children are terminal."""

    async def test_parent_waits_then_completes(
        self, admin_client, install_fake_agent
    ):
        """Parent completed → create children → parent WAITING →
        children complete → parent auto-completes."""
        store_id = await _create_store(admin_client)
        parent_id = await _create_parent_and_execute(admin_client)

        # Create two children linked to parent
        r1 = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Child 1',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        child1_id = r1.json()['id']
        r2 = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Child 2',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        child2_id = r2.json()['id']

        # Parent should revert to WAITING (children are non-terminal)
        resp = await admin_client.get(f'/api/tasks/{parent_id}')
        assert resp.json()['status'] == 'waiting'

        # Wait for children to complete
        await wait_for_task(admin_client, child1_id, timeout=10)
        await wait_for_task(admin_client, child2_id, timeout=10)

        # The parent's agent writes the answer from their results
        parent = await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )
        assert parent['result'] is not None
        woken = install_fake_agent.get_calls(task_id=parent_id, action='run')
        assert '### ✓ Child 1' in woken[-1].prompt
        assert '### ✓ Child 2' in woken[-1].prompt

    async def test_parent_waits_mixed_success_fail(
        self, admin_client, install_fake_agent
    ):
        """Parent is woken when all children are terminal, even if
        some failed, and its agent is told which."""
        store_id = await _create_store(admin_client, 'Mixed Store')
        parent_id = await _create_parent_and_execute(admin_client)

        # Child 1 succeeds (default scenario) — wait for it first
        r1 = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Success child',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        child1_id = r1.json()['id']
        await wait_for_task(admin_client, child1_id, timeout=10)

        # Now change scenario for Child 2 to fail
        install_fake_agent.default_scenario = FakeAgentScenario(
            should_fail=True
        )
        r2 = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Fail child',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        child2_id = r2.json()['id']
        await wait_for_task(
            admin_client, child2_id, target='failed', timeout=10
        )

        # Parent should complete (all children terminal); its agent
        # was told which sub-task succeeded and which failed.
        await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )
        woken = install_fake_agent.get_calls(task_id=parent_id, action='run')
        assert '### \u2713 Success child' in woken[-1].prompt
        assert '### \u2717 Fail child' in woken[-1].prompt

    async def test_a_subtask_added_as_the_parent_finishes_is_waited_for(
        self, admin_client, install_fake_agent, monkeypatch
    ):
        """A sub-task added after the parent's run decided it may
        complete, and before it did, is not left behind."""
        store_id = await _create_store(admin_client, 'Late Store')
        parent_id = await _create_parent_and_execute(admin_client)
        added = []
        late_child_added = asyncio.Event()

        async def add_late_child():
            r = await admin_client.post(
                '/api/tasks',
                json={
                    'title': 'Late child',
                    'store_id': store_id,
                    'parent_task_id': parent_id,
                    'plan_mode': False,
                },
            )
            added.append(r.json()['id'])
            late_child_added.set()

        decide = task_children.maybe_wait_for_children

        async def decide_then_add(task, task_id, db):
            outcome = await decide(task, task_id, db)
            may_complete = outcome is not None and outcome is not True
            if may_complete and task_id == parent_id and not added:
                await add_late_child()
            return outcome

        for module in (task_children, task_finalize, task_runner_exec):
            if hasattr(module, 'maybe_wait_for_children'):
                monkeypatch.setattr(
                    module, 'maybe_wait_for_children', decide_then_add
                )

        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'First child',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        await wait_for_task(admin_client, r.json()['id'], timeout=10)
        await asyncio.wait_for(late_child_added.wait(), 10)
        await wait_for_task(admin_client, added[0], timeout=10)
        await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )
        woken = install_fake_agent.get_calls(task_id=parent_id, action='run')
        assert '### \u2713 Late child' in woken[-1].prompt


class TestParentReopensOnChildResume:
    """Parent reverts to WAITING when a child resumes."""

    async def test_child_followup_reopens_parent(
        self, admin_client, install_fake_agent
    ):
        """Child completes → parent completes → child gets
        follow-up → parent goes back to WAITING."""
        store_id = await _create_store(admin_client, 'Followup Store')
        parent_id = await _create_parent_and_execute(admin_client)

        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Followup child',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        child_id = r.json()['id']
        await wait_for_task(admin_client, child_id, timeout=10)

        # Parent should be completed. A finished child wakes the parent,
        # which queues and runs its wrap-up before it completes — so this
        # waits for it, as the second completion below does; reading the
        # status at once raced the wrap-up and saw "queued" on a loaded CI
        # runner.
        await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )

        # Send follow-up to child → child goes RUNNING
        await admin_client.post(
            f'/api/tasks/{child_id}/messages',
            json={'content': 'Do more work'},
        )

        # Parent should revert to WAITING
        resp = await admin_client.get(f'/api/tasks/{parent_id}')
        assert resp.json()['status'] == 'waiting'

        # Child completes again
        await wait_for_task(admin_client, child_id, timeout=10)

        # Parent should auto-complete again
        await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )

    async def test_child_retry_reopens_parent(
        self, admin_client, install_fake_agent
    ):
        """Child fails → parent completes → child retried →
        parent goes back to WAITING."""
        store_id = await _create_store(admin_client, 'Retry Store')
        parent_id = await _create_parent_and_execute(admin_client)

        # Child fails
        install_fake_agent.default_scenario = FakeAgentScenario(
            should_fail=True
        )
        r = await admin_client.post(
            '/api/tasks',
            json={
                'title': 'Retry child',
                'store_id': store_id,
                'parent_task_id': parent_id,
                'plan_mode': False,
            },
        )
        child_id = r.json()['id']
        await wait_for_task(admin_client, child_id, target='failed', timeout=10)

        # Parent completed (all children terminal) — after its wrap-up
        # runs, so waited for rather than read at once.
        await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )

        # Retry the failed child — now succeeds
        install_fake_agent.default_scenario = FakeAgentScenario()
        await admin_client.post(f'/api/tasks/{child_id}/retry')

        # Parent should revert to WAITING
        resp = await admin_client.get(f'/api/tasks/{parent_id}')
        assert resp.json()['status'] == 'waiting'

        # Child completes
        await wait_for_task(admin_client, child_id, timeout=10)

        # Parent auto-completes
        await wait_for_task(
            admin_client, parent_id, target='completed', timeout=10
        )
