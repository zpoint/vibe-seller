"""Files a schedule hands every run (app/schedule_attachments.py).

Pins: a file the form stages is attached when the schedule is saved, in
the same commit, and a bad id creates nothing; an edit adds and drops
files; deleting the schedule removes them; a chat draft stages the
files the agent names in its workspace and refuses anything else; the
form saves only the draft files the user kept; and every run gets its
own copy in uploads/ with an attachment row, listed in its prompt — the
same as a file the user attaches to a task — exactly once.
"""

import json
from pathlib import Path
import uuid

import pytest
from sqlalchemy import func, select

from app import database as _db
from app.models.schedule import Schedule
from app.models.task import Task
from app.models.task_attachment import TaskAttachment
from app.models.task_message import TaskMessage
from app.routers.schedule_drafts import DRAFT_ROLE
from app.schedule_attachments import ATTACHMENTS_DIR
from app.task_runner import build_system_extra
from app.task_states import TaskStatus
from app.workspace.manager import VIBE_SELLER_DIR
from tests.workflow.conftest import real_sleep

pytestmark = pytest.mark.workflow

SKUS = b'sku,threshold\nwidget-006,20\nwidget-007,5\n'


async def _stage(client, name='skus.csv', data=SKUS) -> dict:
    r = await client.post(
        '/api/schedule-attachments/staged',
        files={'file': (name, data, 'text/csv')},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _create(client, **extra) -> dict:
    r = await client.post(
        '/api/schedules',
        json={
            'description': 'Check stock against the attached list.',
            'schedule_type': 'days',
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _schedule_count() -> int:
    async with _db.async_session() as db:
        return await db.scalar(select(func.count()).select_from(Schedule))


async def _chat_task(admin_user) -> str:
    task_id = str(uuid.uuid4())
    async with _db.async_session() as db:
        db.add(
            Task(
                id=task_id,
                created_by=admin_user.id,
                title='chat',
                status=TaskStatus.COMPLETED,
            )
        )
        await db.commit()
    return task_id


def _write(task_id: str, rel: str, data: bytes) -> Path:
    path = VIBE_SELLER_DIR / 'tasks' / task_id / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


async def _run_task(admin_user, schedule_id: str) -> Task:
    task = Task(
        id=str(uuid.uuid4()),
        schedule_id=schedule_id,
        created_by=admin_user.id,
        title='run',
        description='Check stock against the attached list.',
        status=TaskStatus.PENDING,
    )
    async with _db.async_session() as db:
        db.add(task)
        await db.commit()
        await db.refresh(task)
    return task


async def _task_attachments(task_id: str) -> list[TaskAttachment]:
    async with _db.async_session() as db:
        return list(
            (
                await db.execute(
                    select(TaskAttachment).where(
                        TaskAttachment.task_id == task_id
                    )
                )
            ).scalars()
        )


class TestFormAndApi:
    async def test_a_staged_file_is_saved_with_the_schedule(self, admin_client):
        staged = await _stage(admin_client)
        assert staged['file_name'] == 'skus.csv'
        assert staged['file_size'] == len(SKUS)
        sched = await _create(admin_client, attachment_ids=[staged['id']])
        [att] = sched['attachments']
        assert (att['file_name'], att['file_size']) == ('skus.csv', len(SKUS))
        r = await admin_client.get(f'/api/schedule-attachments/{att["id"]}')
        assert r.status_code == 200 and r.content == SKUS
        # The staged copy is used up: saving it again is refused.
        gone = await admin_client.get(
            f'/api/schedule-attachments/staged/{staged["id"]}'
        )
        assert gone.status_code == 404
        r = await admin_client.get(f'/api/schedules/{sched["id"]}')
        assert r.json()['attachments'] == sched['attachments']

    async def test_an_unknown_staged_id_creates_nothing(self, admin_client):
        before = await _schedule_count()
        r = await admin_client.post(
            '/api/schedules',
            json={
                'description': 'x',
                'schedule_type': 'days',
                'attachment_ids': [uuid.uuid4().hex],
            },
        )
        assert r.status_code == 400
        assert 'Upload it again' in r.json()['detail']
        assert await _schedule_count() == before

    async def test_a_schedule_without_files_is_unchanged(self, admin_client):
        sched = await _create(admin_client)
        assert sched['attachments'] == []

    async def test_an_edit_adds_and_drops_files(self, admin_client):
        first = await _stage(admin_client, 'a.csv', b'a')
        sched = await _create(admin_client, attachment_ids=[first['id']])
        [old] = sched['attachments']
        old_path = ATTACHMENTS_DIR / sched['id'] / 'a.csv'
        assert old_path.read_bytes() == b'a'

        second = await _stage(admin_client, 'b.csv', b'b')
        r = await admin_client.put(
            f'/api/schedules/{sched["id"]}',
            json={
                'attachment_ids': [second['id']],
                'remove_attachment_ids': [old['id']],
            },
        )
        assert r.status_code == 200, r.text
        assert [a['file_name'] for a in r.json()['attachments']] == ['b.csv']
        assert not old_path.exists()

        # Dropping a file this schedule does not have changes nothing.
        third = await _stage(admin_client, 'c.csv', b'c')
        r = await admin_client.put(
            f'/api/schedules/{sched["id"]}',
            json={
                'attachment_ids': [third['id']],
                'remove_attachment_ids': [str(uuid.uuid4())],
            },
        )
        assert r.status_code == 404
        r = await admin_client.get(f'/api/schedules/{sched["id"]}')
        assert [a['file_name'] for a in r.json()['attachments']] == ['b.csv']

    async def test_an_edit_without_file_fields_keeps_the_files(
        self, admin_client
    ):
        staged = await _stage(admin_client)
        sched = await _create(admin_client, attachment_ids=[staged['id']])
        r = await admin_client.put(
            f'/api/schedules/{sched["id"]}', json={'title': 'Renamed'}
        )
        assert r.status_code == 200, r.text
        assert r.json()['attachments'] == sched['attachments']

    async def test_deleting_the_schedule_removes_its_files(self, admin_client):
        staged = await _stage(admin_client)
        sched = await _create(admin_client, attachment_ids=[staged['id']])
        folder = ATTACHMENTS_DIR / sched['id']
        assert folder.is_dir()
        r = await admin_client.delete(f'/api/schedules/{sched["id"]}')
        assert r.status_code == 200
        assert not folder.exists()


class TestDraftFiles:
    async def test_a_draft_stages_the_files_the_agent_names(
        self, admin_client, admin_user
    ):
        task_id = await _chat_task(admin_user)
        _write(task_id, 'uploads/skus.csv', SKUS)
        _write(task_id, 'out/template.txt', b'template')
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft',
            json={
                'title': 'Low stock',
                'prompt': 'Check stock against the attached list.',
                'scope': 'all_stores',
                'files': ['uploads/skus.csv', './out/template.txt'],
            },
        )
        assert r.status_code == 200, r.text
        draft_id = r.json()['draft_id']
        r = await admin_client.get(f'/api/tasks/{task_id}/messages')
        files = next(
            d for d in await _drafts_of(task_id) if d['draft_id'] == draft_id
        )['files']
        assert [f['file_name'] for f in files] == ['skus.csv', 'template.txt']
        r = await admin_client.get(
            f'/api/schedule-attachments/staged/{files[0]["id"]}'
        )
        assert r.status_code == 200 and r.content == SKUS

        # The user removed template.txt in the form: only skus.csv saves.
        r = await admin_client.post(
            '/api/schedules',
            json={
                'description': 'Check stock against the attached list.',
                'schedule_type': 'days',
                'attachment_ids': [files[0]['id']],
                'draft': {'task_id': task_id, 'draft_id': draft_id},
            },
        )
        assert r.status_code == 201, r.text
        assert [a['file_name'] for a in r.json()['attachments']] == ['skus.csv']

    @pytest.mark.parametrize(
        'path',
        [
            'missing.csv',
            '../../data/vibe_seller.db',
            '/etc/hosts',
            '.mcp.json',
            'uploads',
        ],
    )
    async def test_a_file_it_cannot_attach_is_refused(
        self, admin_client, admin_user, path
    ):
        task_id = await _chat_task(admin_user)
        _write(task_id, '.mcp.json', b'{}')
        _write(task_id, 'uploads/skus.csv', SKUS)
        r = await admin_client.post(
            f'/api/tasks/{task_id}/schedule-draft',
            json={
                'title': 'Low stock',
                'prompt': 'Check stock.',
                'scope': 'all_stores',
                'files': [path],
            },
        )
        assert r.status_code == 400, r.text
        assert 'cannot be attached' in r.json()['detail']
        assert await _drafts_of(task_id) == []


async def _drafts_of(task_id: str) -> list[dict]:
    async with _db.async_session() as db:
        rows = (
            await db.execute(
                select(TaskMessage).where(
                    TaskMessage.task_id == task_id,
                    TaskMessage.role == DRAFT_ROLE,
                )
            )
        ).scalars()
        return [json.loads(r.content) for r in rows]


class TestRunsGetTheFiles:
    async def test_a_run_gets_its_own_copy_listed_in_its_prompt(
        self, admin_client, admin_user
    ):
        staged = await _stage(admin_client)
        sched = await _create(admin_client, attachment_ids=[staged['id']])
        task = await _run_task(admin_user, sched['id'])

        bundle = await build_system_extra(task, None)

        copy = VIBE_SELLER_DIR / 'tasks' / task.id / 'uploads' / 'skus.csv'
        assert copy.read_bytes() == SKUS
        assert str(copy) in bundle.system_extra
        [row] = await _task_attachments(task.id)
        assert (row.file_name, row.file_path) == ('skus.csv', str(copy))
        # The run's copy is its own: the schedule's file is untouched.
        copy.write_bytes(b'edited by the run')
        r = await admin_client.get(
            f'/api/schedule-attachments/{sched["attachments"][0]["id"]}'
        )
        assert r.content == SKUS

        # A follow-up turn builds the prompt again: no second copy.
        await build_system_extra(task, None)
        assert len(await _task_attachments(task.id)) == 1

    async def test_a_file_the_user_put_there_keeps_its_name(
        self, admin_client, admin_user
    ):
        staged = await _stage(admin_client)
        sched = await _create(admin_client, attachment_ids=[staged['id']])
        task = await _run_task(admin_user, sched['id'])
        mine = _write(task.id, 'uploads/skus.csv', b'mine')

        await build_system_extra(task, None)

        assert mine.read_bytes() == b'mine'
        [row] = await _task_attachments(task.id)
        assert Path(row.file_path).read_bytes() == SKUS
        assert Path(row.file_path).name.startswith('skus-')

    async def test_a_run_of_a_schedule_without_files_gets_none(
        self, admin_client, admin_user
    ):
        sched = await _create(admin_client)
        task = await _run_task(admin_user, sched['id'])
        bundle = await build_system_extra(task, None)
        assert await _task_attachments(task.id) == []
        assert 'attached the following file' not in bundle.system_extra

    async def test_a_fired_run_reads_the_file(
        self, admin_client, install_fake_agent, live_queue, monkeypatch
    ):
        """The real fire path: trigger → task → queue → agent launch."""
        for site in ('app.scheduler.cron', 'app.scheduler.fanout'):
            monkeypatch.setattr(f'{site}.task_queue_scheduler', live_queue)
        staged = await _stage(admin_client)
        sched = await _create(admin_client, attachment_ids=[staged['id']])
        r = await admin_client.post(f'/api/schedules/{sched["id"]}/trigger')
        assert r.status_code == 200, r.text

        run = None
        for _ in range(100):
            calls = [
                c
                for c in install_fake_agent.calls
                if c.action == 'run' and 'skus.csv' in (c.system_extra or '')
            ]
            if calls:
                run = calls[0]
                break
            # asyncio.sleep is shortened here, which would end the wait
            # after about a second.
            await real_sleep(0.05)
        assert run is not None, 'the fired run never saw the file'
        r = await admin_client.get(f'/api/attachments/{run.task_id}')
        assert [a['file_name'] for a in r.json()] == ['skus.csv']
        copy = VIBE_SELLER_DIR / 'tasks' / run.task_id / 'uploads' / 'skus.csv'
        assert copy.read_bytes() == SKUS
