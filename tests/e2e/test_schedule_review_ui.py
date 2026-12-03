"""E2E browser test for schedules: auto by default, review on request.

What the user sees, end to end, on a real server with the mock CLI as
the agent (no model credits):

  - the create form's Auto / Review switch (the same one as a task's
    footer) starts on Auto; an auto schedule runs its instructions on
    Run now;
  - an all-stores schedule is one task unless "One task for each store"
    is ticked under Advanced, and only then is "Run in order" offered;
  - a review schedule's plan comes back for approval: a banner at the
    very top of the app says so, one click opens the plan, Approve makes
    it ready;
  - Request changes sends the plan back and a new plan is written.

**This module owns its server** (``MOCK_CLI`` + its own ``VIBE_HOME``):
the banner counts every plan waiting on the server, so a shared server
with someone else's pending plan would make the count meaningless.

Run:
  .venv/bin/python -m pytest --e2e tests/e2e/test_schedule_review_ui.py
"""

from pathlib import Path
import time

import httpx
from playwright.sync_api import expect
import pytest

from tests.e2e import e2e_helpers
from tests.e2e.own_server import owned_agent_stack

pytestmark = [pytest.mark.e2e]

MOCK_CLI = str(Path(__file__).with_name('mock_cli.py'))
PLAN = '## Weekly check\n1. Open the dashboard\n2. Report anything odd'


@pytest.fixture(scope='module', autouse=True)
def own_stack(tmp_path_factory):
    with owned_agent_stack(
        tmp_path_factory,
        'schedule-review-ui',
        env={
            'MOCK_CLI': MOCK_CLI,
            'MOCK_CLI_SCENARIO': (
                '{"plan": "## Weekly check\\n1. Open the dashboard\\n'
                '2. Report anything odd", "result": "Checked."}'
            ),
        },
    ) as server:
        yield server


@pytest.fixture
def api():
    client = httpx.Client(base_url=e2e_helpers.BASE_URL, timeout=30)
    r = client.post('/api/auth/login', json=e2e_helpers.admin_credentials())
    r.raise_for_status()
    yield client
    for s in client.get('/api/schedules').json():
        if not s.get('is_system'):
            client.delete(f'/api/schedules/{s["id"]}')
    client.close()


def _wait_status(api, schedule_id, target, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        s = api.get(f'/api/schedules/{schedule_id}').json()
        if s['plan_status'] == target:
            return s
        time.sleep(0.5)
    raise AssertionError(
        f'{schedule_id} stuck at {s["plan_status"]!r}, wanted {target!r}'
    )


def _planners_ended_clean(api, schedule_id):
    """Every planner of the schedule handed its plan over and ended
    ``completed`` — none was failed as "replaced" afterwards.

    The mock CLI answers the hand-off's deny with a second ExitPlanMode
    (it reads every deny as "revise"), so this is the late-ExitPlanMode
    path on every run: the plan save must not reopen the finished
    planner (``task_status_cas.save_agent_plan``).
    """
    history = api.get(f'/api/schedules/{schedule_id}/plan').json()[
        'planning_task_history'
    ]
    assert history, 'no planner recorded for the schedule'
    assert [(h['status'], h['error']) for h in history] == [
        ('completed', None)
    ] * len(history), history


def _store(api, name):
    return e2e_helpers.create_store(api, name)['id']


def _open_schedule(page, store_id, schedule_id):
    page.goto(
        f'{e2e_helpers.BASE_URL}/stores/{store_id}/schedules/{schedule_id}'
    )


class TestCreateForm:
    def test_review_is_off_by_default_and_auto_runs(
        self, authenticated_page, api
    ):
        page = authenticated_page
        store_id = _store(api, 'UI Auto Store')
        page.goto(f'{e2e_helpers.BASE_URL}/stores/{store_id}/schedules')
        page.get_by_role('button', name='New Schedule').first.click()
        switch = page.get_by_test_id('schedule-review-plan')
        expect(switch).to_be_visible()
        expect(switch.get_by_role('button', name='Auto')).to_have_attribute(
            'aria-pressed', 'true'
        )
        expect(switch.get_by_role('button', name='Review')).to_have_attribute(
            'aria-pressed', 'false'
        )
        # A store's schedule has no all-stores options.
        expect(page.get_by_test_id('schedule-advanced')).to_have_count(0)
        # One prompt box; the title is derived from it.
        page.locator('#schedule-prompt').fill('Auto daily check.')
        page.get_by_role('button', name='Create').click()

        deadline = time.time() + 30
        created = None
        while time.time() < deadline and created is None:
            created = next(
                (
                    s
                    for s in api.get('/api/schedules').json()
                    if s['store_id'] == store_id
                    and s['description'] == 'Auto daily check.'
                ),
                None,
            )
            time.sleep(0.3)
        assert created, 'the form did not create the schedule'
        assert created['plan_mode'] is False
        assert created['plan_status'] == 'none'

        # No plan panel for an auto schedule; Run now works at once.
        _open_schedule(page, store_id, created['id'])
        expect(page.get_by_test_id('schedule-plan-panel')).to_have_count(0)
        page.get_by_role('button', name='Run Now').click()
        deadline = time.time() + 60
        runs = []
        while time.time() < deadline and not runs:
            runs = api.get(f'/api/schedules/{created["id"]}/tasks').json()
            time.sleep(0.5)
        assert runs, 'Run now created no task'
        assert runs[0]['plan_mode'] is False

    def test_all_stores_is_one_task_unless_advanced_says_otherwise(
        self, authenticated_page, api
    ):
        page = authenticated_page
        page.goto(f'{e2e_helpers.BASE_URL}/schedules')
        page.get_by_role('button', name='New Schedule').first.click()
        page.locator('#schedule-prompt').fill('Weekly stock check.')

        # Folded away: nothing to choose for the common case.
        expect(page.get_by_test_id('schedule-fanout-toggle')).to_have_count(0)
        page.get_by_role('button', name='Advanced').click()
        fanout = page.get_by_test_id('schedule-fanout-toggle').locator('input')
        expect(fanout).not_to_be_checked()
        expect(page.get_by_test_id('fanout-serial-toggle')).to_have_count(0)
        fanout.check()
        serial = page.get_by_test_id('fanout-serial-toggle').locator('input')
        serial.check()
        fanout.uncheck()
        expect(page.get_by_test_id('fanout-serial-toggle')).to_have_count(0)

        with page.expect_response(
            lambda r: r.url.endswith('/api/schedules')
            and r.request.method == 'POST'
        ) as created:
            page.get_by_role('button', name='Create').click()
        assert created.value.ok, created.value.text()
        sent = created.value.request.post_data_json
        assert sent['phase_mode'] == 'single'
        assert 'fanout_serial' not in sent
        schedule = created.value.json()
        assert schedule['store_id'] is None
        assert schedule['phase_mode'] == 'single'


class TestReviewFlow:
    def test_banner_open_approve(self, authenticated_page, api):
        page = authenticated_page
        store_id = _store(api, 'UI Review Store')
        r = api.post(
            '/api/schedules',
            json={
                'title': 'Weekly review check',
                'description': 'Open the dashboard and report anything odd.',
                'store_id': store_id,
                'schedule_type': 'weekly',
                'schedule_time': '09:00',
                'schedule_day': 1,
                'plan_mode': True,
            },
        )
        assert r.status_code == 201, r.text
        schedule_id = r.json()['id']
        _wait_status(api, schedule_id, 'pending_approval')

        page.goto(e2e_helpers.BASE_URL)
        banner = page.get_by_test_id('plan-approval-banner')
        expect(banner).to_be_visible()
        expect(banner).to_contain_text('waiting for your approval')
        banner.click()

        panel = page.get_by_test_id('schedule-plan-panel')
        expect(panel).to_be_visible()
        expect(page.get_by_test_id('plan-proposed-markdown')).to_contain_text(
            'Open the dashboard'
        )
        page.get_by_test_id('plan-approve').click()
        expect(page.get_by_test_id('schedule-plan-status')).to_have_text(
            'Ready'
        )
        expect(banner).to_have_count(0)
        assert api.get(f'/api/schedules/{schedule_id}').json()['plan'] == PLAN
        _planners_ended_clean(api, schedule_id)

    def test_request_changes_replans(self, authenticated_page, api):
        page = authenticated_page
        store_id = _store(api, 'UI Changes Store')
        r = api.post(
            '/api/schedules',
            json={
                'title': 'Send-back check',
                'description': 'Open the dashboard.',
                'store_id': store_id,
                'schedule_type': 'days',
                'schedule_time': '09:00',
                'plan_mode': True,
            },
        )
        schedule_id = r.json()['id']
        first = _wait_status(api, schedule_id, 'pending_approval')

        _open_schedule(page, store_id, schedule_id)
        page.get_by_test_id('plan-request-changes').click()
        page.get_by_test_id('plan-feedback-input').fill('Also check the ads.')
        page.get_by_test_id('plan-feedback-send').click()

        # A new planning round runs and comes back for approval.
        deadline = time.time() + 60
        while time.time() < deadline:
            s = api.get(f'/api/schedules/{schedule_id}').json()
            if (
                s['plan_status'] == 'pending_approval'
                and s['plan_version'] > first['plan_version']
            ):
                break
            time.sleep(0.5)
        assert s['plan_feedback'] == 'Also check the ads.'
        assert s['plan_version'] > first['plan_version']
        expect(page.get_by_test_id('plan-approve')).to_be_visible()
        _planners_ended_clean(api, schedule_id)


class TestOneBox:
    """The schedule dialogs are one prompt box, like the task dialog."""

    FIRST = 'Download yesterday orders for widget-006 every morning.'
    PROMPT = f'{FIRST} Then summarize the returns by reason.'
    EDITED = 'Check the coupons for widget-006 and list any that expired.'

    def test_create_and_edit_derive_the_title_from_the_prompt(
        self, authenticated_page, api
    ):
        page = authenticated_page
        store_id = _store(api, 'UI One Box Store')
        page.goto(f'{e2e_helpers.BASE_URL}/stores/{store_id}/schedules')
        page.get_by_role('button', name='New Schedule').first.click()
        prompt = page.locator('#schedule-prompt')
        expect(prompt).to_be_visible()
        expect(page.get_by_placeholder('Enter task title')).to_have_count(0)

        prompt.fill(self.PROMPT)
        with page.expect_response(
            lambda r: r.url.endswith('/api/schedules')
            and r.request.method == 'POST'
        ) as created:
            page.get_by_role('button', name='Create').click()
        assert created.value.ok, created.value.text()
        sent = created.value.request.post_data_json
        assert 'title' not in sent, 'the dialog sends no title'
        assert sent['description'] == self.PROMPT
        schedule = created.value.json()
        # Capped first sentence (the mock CLI makes no AI title).
        assert schedule['title'] == self.FIRST[:49] + '…'

        _open_schedule(page, store_id, schedule['id'])
        expect(
            page.get_by_role('heading', name=schedule['title'])
        ).to_be_visible()
        page.get_by_role('button', name='Edit').click()
        prompt = page.locator('#schedule-prompt')
        expect(prompt).to_have_value(self.PROMPT)
        prompt.fill(self.EDITED)
        with page.expect_response(
            lambda r: r.url.endswith(f'/api/schedules/{schedule["id"]}')
            and r.request.method == 'PUT'
        ) as saved:
            page.get_by_role('button', name='Save').click()
        assert saved.value.ok, saved.value.text()
        assert saved.value.request.post_data_json['title'] == ''
        edited = saved.value.json()
        assert edited['description'] == self.EDITED
        assert edited['title'] == self.EDITED[:49] + '…'
        expect(
            page.get_by_role('heading', name=edited['title'])
        ).to_be_visible()
