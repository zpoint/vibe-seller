"""A run workspace on its task: the card, the 执行 return, plan tasks.

The ads service is the e2e stand-in served over real HTTP
(``tests/e2e/fake_ads_service.py``, its run-workspace section), so the
whole client path runs. The agent is the workflow FakeAgent.

- An agent that opens a workspace through ``vibe_seller_ads_call``
  names its task by header; the task page shows the service's card,
  and the link is minted on the click, never stored.
- The workspace's 执行 returns to the task with a one-time token; the
  service answers it once with the go-ahead the task posts.
- A plan the service says needs a task gets one, unless an agent is at
  work on a task the service names.
- A task started to apply an approved plan executes on the person's
  approval, held to the plan's lines as the service words them.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app import (
    ads_client,
    ads_plan_schedule,
    ads_plan_tasks,
    ads_skill,
    ads_stores,
    ads_workspace_state,
)
from app.builtin_plugin import BuiltinPlugin
import app.database as _db
from app.models.app_settings import AppSettings
from app.models.schedule import Schedule
from app.models.schedule_constants import SYSTEM_ADS_PLANS_ID
from app.models.store import Store
from app.models.task import Task
from app.models.task_message import TaskMessage
from app.models.user import User
from app.plugins import ExtensionContext, PluginContext
from app.routers.tasks_ad_declaration import PLAN_APPROVAL_CAVEAT
from app.scheduler import cron
from app.task_states import TaskStatus
from app.telemetry_events import TaskSource
from app.utils.crypto import encrypt_password
from tests.e2e import fake_ads_service
from tests.workflow.conftest import wait_for_task
from tests.workflow.fake_agent import FakeAgentScenario

pytestmark = pytest.mark.workflow

STORE_KEY = 'sk_acme_sa'


@pytest.fixture(autouse=True)
def skill_home(tmp_path, monkeypatch):
    """Never touch the developer's real installed skill."""
    root = tmp_path / 'skills' / ads_skill.SKILL_NAME
    monkeypatch.setattr(ads_skill, 'skill_dir', lambda: root)
    return root


@pytest.fixture
async def service(monkeypatch, override_async_session):
    # The scheduler is one per process: start without a workspace job.
    while cron.scheduler.get_job(JOB_ID):
        cron.scheduler.remove_job(JOB_ID)
    server = fake_ads_service.serve(port=0)
    monkeypatch.setattr(
        ads_client, 'SERVICE_URL', fake_ads_service.url_of(server)
    )
    async with override_async_session() as db:
        db.add(
            AppSettings(
                key=ads_client.KEY_KEY,
                value=encrypt_password(fake_ads_service.INSTALLATION_KEY),
            )
        )
        await db.commit()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
async def store(override_async_session, service) -> Store:
    """Authorized on the stand-in (its name carries the mark), synced."""
    async with override_async_session() as db:
        row = Store(
            id=str(uuid.uuid4()),
            name=f'acme{fake_ads_service.AUTHORIZED_MARK}sa',
            slug='acme',
            browser_backend='chrome',
            browser_config='{}',
            platforms='["amazon"]',
            countries='["SA"]',
        )
        db.add(row)
        await ads_workspace_state.set_enabled(db, True)
        await db.commit()
    async with override_async_session() as db:
        await ads_stores.refresh(db)
        return await db.get(Store, row.id)


async def _task(admin_user, store, status=TaskStatus.COMPLETED) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                store_id=store.id,
                created_by=admin_user.id,
                title='review last week ads',
                status=status,
                result='done',
            )
        )
        await db.commit()
    return task_id


async def _switch(client, on: bool) -> None:
    r = await client.put('/api/ads/workspace', json={'enabled': on})
    assert r.status_code == 200, r.text


async def _open_workspace(client, task_id, store) -> str:
    """The agent opens a workspace through its one door to the service."""
    r = await client.post(
        '/api/ads/workspace-call',
        json={
            'path': '/stand-in/reviews',
            'method': 'POST',
            'body': {
                'store_id': store.id,
                'platform': 'amazon',
                'marketplaces': ['SA'],
                'from': '2026-12-01',
                'to': '2026-12-07',
                'title': 'SA last week',
            },
            'task_id': task_id,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()['result']['workspace']['id']


async def _messages(task_id) -> list[TaskMessage]:
    async with _db.async_session() as db:
        rows = await db.execute(
            select(TaskMessage)
            .where(TaskMessage.task_id == task_id, TaskMessage.role == 'user')
            .order_by(TaskMessage.seq)
        )
        return list(rows.scalars().all())


class TestCard:
    async def test_an_opened_workspace_shows_the_services_card(
        self, admin_client, admin_user, store, service
    ):
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)

        r = await admin_client.get(
            f'/api/tasks/{task_id}/ads-workspaces?lang=zh'
        )

        assert r.status_code == 200, r.text
        [card] = r.json()['workspaces']
        # The service recorded the task from the call's header, and its
        # card is passed on as it came (in the page's language).
        assert service.runs.get(ws_id)['origin_task'] == task_id
        ws = service.runs.get(ws_id)
        assert card == {
            **fake_ads_service.card(_Handler(service), ws, 'zh'),
            'opened_at': ws['created_at'],
        }
        assert card['status_label'] == '待你审阅'
        assert fake_ads_service.INSTALLATION_KEY not in r.text

    async def test_an_unregistered_install_asks_nothing(
        self, admin_client, admin_user, store, service
    ):
        """A task page is never what registers the installation."""
        task_id = await _task(admin_user, store)
        async with _db.async_session() as db:
            await db.delete(await db.get(AppSettings, ads_client.KEY_KEY))
            await db.commit()
        index = service.log_index()

        r = await admin_client.get(f'/api/tasks/{task_id}/ads-workspaces')

        assert r.json() == {'workspaces': []}
        assert service.calls_since(index) == []

    async def test_reading_a_workspace_does_not_claim_it(
        self, admin_client, admin_user, store, service
    ):
        """Only the call that opens it names its task."""
        opener = await _task(admin_user, store)
        reader = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, opener, store)

        r = await admin_client.post(
            '/api/ads/call',
            json={'path': f'/stand-in/reviews/{ws_id}', 'task_id': reader},
        )
        assert r.status_code == 200, r.text

        r = await admin_client.get(f'/api/tasks/{reader}/ads-workspaces')
        assert r.json()['workspaces'] == []

    async def test_the_agent_cannot_name_another_task(
        self, admin_client, admin_user, store, service
    ):
        """The task header is the client's: an agent's own is replaced."""
        task_id = await _task(admin_user, store)
        r = await admin_client.post(
            '/api/ads/call',
            json={
                'path': '/stand-in/reviews',
                'method': 'POST',
                'body': {'title': 'x'},
                'params': {'origin_task': 'someone-else'},
                'task_id': task_id,
            },
        )
        ws = r.json()['result']['workspace']
        assert ws['origin_task'] == task_id


class TestLink:
    async def test_the_link_is_minted_on_click_and_the_task_becomes_origin(
        self, admin_client, admin_user, store, service
    ):
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)
        origin = (
            f'http://seller-pc.example:7777/stores/{store.id}/tasks/{task_id}'
        )

        r = await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/link',
            json={'origin_task_url': origin},
        )

        assert r.status_code == 200, r.text
        url = r.json()['url']
        [link] = service.runs.links
        assert link['token'] in url
        assert service.runs.get(ws_id)['origin_task_url'] == origin
        # A second click is a second link.
        await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/link', json={}
        )
        assert len(service.runs.links) == 2

    @pytest.mark.parametrize('lang', ['zh', 'en'])
    async def test_the_workspace_page_opens_in_the_pages_language(
        self, admin_client, admin_user, store, service, lang
    ):
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)

        r = await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/link',
            json={'lang': lang},
        )

        assert r.status_code == 200, r.text
        assert service.runs.links[-1]['query'].get('lang') == lang

    async def test_without_the_page_language_the_users_last_is_used(
        self, admin_client, admin_user, store, service
    ):
        r = await admin_client.patch(
            '/api/auth/me/language', json={'language': 'zh-CN'}
        )
        # Kept as the page sent it: the service reads the tag.
        assert r.json() == {'ok': True, 'language': 'zh-CN'}
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)

        await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/link', json={}
        )

        assert service.runs.links[-1]['query'].get('lang') == 'zh-CN'

    async def test_the_origin_must_be_this_tasks_page(
        self, admin_client, admin_user, store, service
    ):
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)

        r = await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/link',
            json={'origin_task_url': 'https://elsewhere.example/phish'},
        )

        assert r.status_code == 400
        assert r.json()['detail']['code'] == 'invalid_origin_task_url'
        assert service.runs.patches == []

    async def test_another_tasks_workspace_is_not_linked_here(
        self, admin_client, admin_user, store, service
    ):
        opener = await _task(admin_user, store)
        other = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, opener, store)

        r = await admin_client.post(
            f'/api/tasks/{other}/ads-workspaces/{ws_id}/link', json={}
        )

        assert r.status_code == 404
        assert r.json()['detail']['code'] == 'ads_workspace_not_for_task'
        assert service.runs.links == []


class TestExecuteReturn:
    async def test_the_services_go_ahead_is_posted_once(
        self, admin_client, admin_user, store, service, install_fake_agent
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)
        token = service.runs.press_execute(ws_id)
        url = f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/execute'

        first = await admin_client.post(
            url, json={'token': token, 'lang': 'zh'}
        )
        again = await admin_client.post(
            url, json={'token': token, 'lang': 'zh'}
        )

        assert first.status_code == 200, first.text
        assert first.json()['posted'] is True
        assert again.json() == {'posted': False, 'reason': 'used'}
        # The service's words, not the page's.
        assert [m.content for m in await _messages(task_id)] == [
            fake_ads_service.GO_AHEAD['zh']
        ]

    async def test_a_finished_task_resumes_on_the_go_ahead(
        self, admin_client, admin_user, store, service, install_fake_agent
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)
        token = service.runs.press_execute(ws_id)

        r = await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/execute',
            json={'token': token, 'lang': 'en'},
        )

        assert r.status_code == 200, r.text
        await wait_for_task(admin_client, task_id, 'completed')
        [call] = install_fake_agent.get_calls(task_id=task_id, action='run')
        assert fake_ads_service.GO_AHEAD['en'] in call.prompt

    async def test_a_workspace_this_task_did_not_open_posts_nothing(
        self, admin_client, admin_user, store, service
    ):
        opener = await _task(admin_user, store)
        other = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, opener, store)
        token = service.runs.press_execute(ws_id)

        r = await admin_client.post(
            f'/api/tasks/{other}/ads-workspaces/{ws_id}/execute',
            json={'token': token},
        )

        assert r.status_code == 404
        assert r.json()['detail']['code'] == 'ads_workspace_not_for_task'
        assert await _messages(other) == []

    async def test_an_unknown_token_posts_nothing(
        self, admin_client, admin_user, store, service
    ):
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)

        r = await admin_client.post(
            f'/api/tasks/{task_id}/ads-workspaces/{ws_id}/execute',
            json={'token': 'not-one'},
        )

        assert r.status_code == 404
        assert await _messages(task_id) == []


# ── plan tasks ────────────────────────────────────────────────────


async def _tasks_for(store) -> list[Task]:
    async with _db.async_session() as db:
        rows = await db.execute(select(Task).where(Task.store_id == store.id))
        return list(rows.scalars().all())


async def _run(override_async_session) -> dict:
    async with override_async_session() as db:
        return await ads_plan_tasks.run_once(db)


async def _plan_task(
    admin_client, admin_user, store, service, override_async_session
) -> Task:
    """A plan the person approved on the workspace page, and the store
    task the launcher started for it."""
    task_id = await _task(admin_user, store)
    ws_id = await _open_workspace(admin_client, task_id, store)
    service.runs.press_execute(ws_id)
    await _run(override_async_session)
    [task] = [t for t in await _tasks_for(store) if t.id != task_id]
    return task


class TestLauncher:
    """Which plan gets a task is the service's; this side starts it."""

    async def test_a_due_plan_gets_its_store_task_worded_as_served(
        self,
        admin_client,
        admin_user,
        store,
        service,
        install_fake_agent,
        override_async_session,
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        task = await _plan_task(
            admin_client, admin_user, store, service, override_async_session
        )
        [plan] = service.runs.plans
        served = fake_ads_service._launch_block(
            _Handler(service), plan, {'lang': 'en'}
        )

        assert (task.store_id, task.title, task.description) == (
            store.id,
            served['task_title'],
            served['task_prompt'],
        )
        # Recorded with the service first, under the task's own id.
        assert service.runs.launches == {plan['id']: task.id}
        async with _db.async_session() as db:
            assert await ads_plan_tasks.launched_plans(db, task.id) == [
                plan['id']
            ]

    async def test_a_taken_launch_starts_nothing(
        self, admin_client, admin_user, store, service, override_async_session
    ):
        task_id = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, task_id, store)
        service.runs.press_execute(ws_id)
        [plan] = service.runs.plans
        service.runs.launches[plan['id']] = 'another-client-task'
        plan_row = {
            **plan,
            'launch': fake_ads_service._launch_block(
                _Handler(service), plan, {}
            ),
        }

        async with override_async_session() as db:
            outcome = await ads_plan_tasks.launch(db, plan_row)

        assert outcome == 'refused'
        assert [t.id for t in await _tasks_for(store)] == [task_id]

    @pytest.mark.parametrize(
        ('status', 'launched'),
        [
            (TaskStatus.RUNNING, False),
            (TaskStatus.QUEUED, False),
            (TaskStatus.PENDING, False),
            # Idle, waiting for the person, or ended: nobody is on it.
            (TaskStatus.COMPLETED, True),
            (TaskStatus.WAITING, True),
            (TaskStatus.PLANNED, True),
            (TaskStatus.FAILED, True),
        ],
    )
    async def test_only_a_task_at_work_holds_the_launch(
        self,
        admin_client,
        admin_user,
        store,
        service,
        install_fake_agent,
        override_async_session,
        status,
        launched,
    ):
        """The person pressed 执行 and never came back to the origin
        task: unless an agent is on it, the plan gets its own task."""
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        origin = await _task(admin_user, store, status=status)
        ws_id = await _open_workspace(admin_client, origin, store)
        service.runs.press_execute(ws_id)

        outcome = await _run(override_async_session)

        [plan] = service.runs.plans
        assert outcome == {plan['id']: 'launched' if launched else 'task_open'}

    async def test_the_launch_is_a_client_call_not_a_tasks(
        self, admin_client, admin_user, store, service, override_async_session
    ):
        """Sent with no task or store header: the service refuses a
        launch an agent's call would make."""
        await _plan_task(
            admin_client, admin_user, store, service, override_async_session
        )
        [plan] = service.runs.plans
        assert [
            (p, q)
            for _m, p, q in service.calls_since(0)
            if p.endswith('/launched')
        ] == [(f'/stand-in/changes/{plan["id"]}/launched', {})]
        assert all(
            path != f'/stand-in/changes/{plan["id"]}/launched'
            for path, _store, _key in service.runs.acting
        )


class TestPlanTaskExecutes:
    """The person approved the plan on the workspace page: that is the
    confirmation its apply task's ``execute`` needs — for that task
    only."""

    async def _declare_execute(self, client, task_id):
        return await client.post(
            f'/api/tasks/{task_id}/ad-declaration',
            json={'kind': 'execute', 'scope': {}},
        )

    async def test_the_plan_task_executes_on_the_workspace_approval(
        self,
        admin_client,
        admin_user,
        store,
        service,
        install_fake_agent,
        override_async_session,
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        async with _db.async_session() as db:
            (await db.get(User, admin_user.id)).ui_language = 'zh-CN'
            await db.commit()
        task = await _plan_task(
            admin_client, admin_user, store, service, override_async_session
        )
        [plan] = service.runs.plans
        served = fake_ads_service.approval_lines(plan, store.name, 'zh')

        r = await self._declare_execute(admin_client, task.id)

        assert r.status_code == 200, r.text
        # The service's lines in the owner's language, as they came.
        assert r.json()['approved'] == served
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        shown = [m['content'] for m in msgs if 'ad changes' in m['content']]
        assert shown and 'NOT confirmed' not in shown[-1]
        assert served[0] in shown[-1]

    async def test_no_answer_is_refused_once_then_recorded_with_a_caveat(
        self,
        admin_client,
        admin_user,
        store,
        service,
        install_fake_agent,
        override_async_session,
    ):
        """One round: the missing lines are named once; the declaration
        after that is recorded, with a caveat and no client wording."""
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        task = await _plan_task(
            admin_client, admin_user, store, service, override_async_session
        )
        # A run that ends drops its rounds; both declarations come after it.
        await wait_for_task(admin_client, task.id, {'completed'})
        service.runs.serve_new_fields = False  # no plan.approval

        first = await self._declare_execute(admin_client, task.id)
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        assert not [m for m in msgs if 'ad changes' in m['content']]
        second = await self._declare_execute(admin_client, task.id)

        assert first.status_code == 503, first.text
        assert 'plan.approval.lines' in first.json()['detail']
        assert second.status_code == 200, second.text
        body = second.json()
        assert body['approved'] == []
        assert body['caveat'] == PLAN_APPROVAL_CAVEAT
        msgs = (await admin_client.get(f'/api/tasks/{task.id}/messages')).json()
        [shown] = [m['content'] for m in msgs if 'ad changes' in m['content']]
        assert PLAN_APPROVAL_CAVEAT in shown
        assert 'NOT confirmed' not in shown

    async def test_an_ordinary_task_still_needs_a_reply(
        self, admin_client, admin_user, store, service
    ):
        """Negative control: no plan launch, no proposal reply — refused
        once, then recorded as not confirmed by the user."""
        task_id = await _task(admin_user, store, status=TaskStatus.RUNNING)

        first = await self._declare_execute(admin_client, task_id)
        second = await self._declare_execute(admin_client, task_id)

        assert first.status_code == 409, first.text
        assert second.status_code == 200, second.text
        msgs = (await admin_client.get(f'/api/tasks/{task_id}/messages')).json()
        shown = [m['content'] for m in msgs if 'ad changes' in m['content']]
        assert 'NOT confirmed' in shown[-1]


class _Handler:
    """Enough of a request handler for the fake's card/launch helpers."""

    def __init__(self, server):
        self.server = server


JOB_ID = f'schedule_{SYSTEM_ADS_PLANS_ID}'


class TestTheSystemSchedule:
    """The launcher is a system schedule: shown, every 10 minutes, only
    while the ads workspace is on; a fire with nothing due
    starts no task."""

    async def _sync(self, admin_client) -> None:
        r = await admin_client.post('/api/ads/stores/sync')
        assert r.status_code == 200, r.text

    async def _schedule(self):
        async with _db.async_session() as db:
            return await db.get(Schedule, SYSTEM_ADS_PLANS_ID)

    async def test_it_follows_the_workspace(self, admin_client, service):
        """Created with the workspace, disabled (still listed, never
        firing) without it, enabled again with it."""
        await self._sync(admin_client)
        assert await self._schedule() is None  # not turned on yet

        await _switch(admin_client, True)
        sched = await self._schedule()
        assert (sched.is_system, sched.store_id, sched.phase_mode) == (
            True,
            None,
            'ads_plans',
        )
        assert (sched.schedule_type, sched.interval_value) == ('minutes', 10)
        assert sched.is_active and cron.scheduler.get_job(JOB_ID)

        await _switch(admin_client, False)
        sched = await self._schedule()
        assert sched is not None and not sched.is_active
        assert cron.scheduler.get_job(JOB_ID) is None
        listed = (await admin_client.get('/api/schedules')).json()
        assert [
            s['is_active'] for s in listed if s['id'] == SYSTEM_ADS_PLANS_ID
        ] == [False]

        await _switch(admin_client, True)
        assert (await self._schedule()).is_active
        assert cron.scheduler.get_job(JOB_ID)

    async def test_turning_the_workspace_off_stops_what_it_started(
        self, admin_client, admin_user, store, service
    ):
        """Nothing keeps running out of sight: the schedule goes, and
        every live task it started is stopped (a finished one stays)."""
        await _switch(admin_client, True)
        ids = {}
        async with _db.async_session() as db:
            for status in (
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,
                TaskStatus.COMPLETED,
            ):
                task = Task(
                    store_id=store.id,
                    created_by=admin_user.id,
                    title='apply plan',
                    status=status,
                    schedule_id=SYSTEM_ADS_PLANS_ID,
                )
                db.add(task)
                await db.flush()
                ids[status] = task.id
            await db.commit()

        ws_id = await _open_workspace(
            admin_client, await _task(admin_user, store), store
        )
        await _switch(admin_client, False)

        assert not (await self._schedule()).is_active
        async with _db.async_session() as db:
            got = {s: await db.get(Task, i) for s, i in ids.items()}
        for status in (TaskStatus.QUEUED, TaskStatus.RUNNING):
            assert got[status].status == TaskStatus.FAILED
            assert got[status].error == ads_plan_schedule.STOPPED
        assert got[TaskStatus.COMPLETED].status == TaskStatus.COMPLETED
        # And a fire while disabled launches nothing, even with a plan due.
        service.runs.press_execute(ws_id)
        index = service.log_index()
        await ads_plan_tasks.run_schedule_fire(SYSTEM_ADS_PLANS_ID)
        assert service.calls_since(index) == []

    async def test_its_words_are_current_when_turned_on(
        self, admin_client, store, service
    ):
        await _switch(admin_client, True)
        async with _db.async_session() as db:
            row = await db.get(Schedule, SYSTEM_ADS_PLANS_ID)
            row.title, row.description = 'old name', 'old words'
            await db.commit()

        await _switch(admin_client, True)

        row = await self._schedule()
        assert (row.title, row.description) == (
            ads_plan_schedule.TITLE,
            ads_plan_schedule.DESCRIPTION,
        )

    async def test_an_empty_fire_starts_no_task(
        self, admin_client, admin_user, store, service
    ):
        await _switch(admin_client, True)
        before = await _tasks_for(store)

        await ads_plan_tasks.run_schedule_fire(SYSTEM_ADS_PLANS_ID)

        assert await _tasks_for(store) == before
        assert (await self._schedule()).last_checked_at
        listed = (await admin_client.get('/api/schedules')).json()
        [shown] = [s for s in listed if s['id'] == SYSTEM_ADS_PLANS_ID]
        assert shown['last_checked_at'] and shown['child_task_count'] == 0

    async def test_a_due_plan_gets_one_task_as_the_schedules_run(
        self,
        admin_client,
        admin_user,
        store,
        service,
        install_fake_agent,
    ):
        install_fake_agent.default_scenario = FakeAgentScenario(result='ok')
        await _switch(admin_client, True)
        origin = await _task(admin_user, store)
        ws_id = await _open_workspace(admin_client, origin, store)
        service.runs.press_execute(ws_id)

        await ads_plan_tasks.run_schedule_fire(SYSTEM_ADS_PLANS_ID)
        await ads_plan_tasks.run_schedule_fire(SYSTEM_ADS_PLANS_ID)

        [task] = [t for t in await _tasks_for(store) if t.id != origin]
        assert (task.schedule_id, task.source) == (
            SYSTEM_ADS_PLANS_ID,
            TaskSource.SCHEDULE,
        )
        runs = (
            await admin_client.get(
                f'/api/schedules/{SYSTEM_ADS_PLANS_ID}/tasks'
            )
        ).json()
        assert [r['id'] for r in runs] == [task.id]

    async def test_a_manual_run_is_the_same_check(
        self, admin_client, store, service
    ):
        await _switch(admin_client, True)

        r = await admin_client.post(
            f'/api/schedules/{SYSTEM_ADS_PLANS_ID}/trigger'
        )

        assert r.json() == {'ok': True, 'mode': 'ads_plans'}


def test_the_hidden_sync_job_is_gone():
    """The schedule replaces it: nothing else asks for plans."""
    ctx = ExtensionContext(context=PluginContext.UVICORN)
    BuiltinPlugin().install(ctx)

    assert [j for j in ctx.sync_jobs if j.name == 'ads_plans'] == []
