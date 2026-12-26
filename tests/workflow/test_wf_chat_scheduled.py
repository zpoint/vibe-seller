"""A chat's scheduled jobs on the server side: who they may run for, what
the chat is told when they cannot, and how their tasks come back."""

import pytest
from sqlalchemy import select

from app.chat_channels import (
    conversation as conversation_module,
    follow,
    resume,
    texts,
)
from app.chat_channels.manager import chat_manager
from app.models.api_token import ApiToken
from app.models.chat_channel import ChatBinding, ChatSession, ChatWatch
from tests.workflow.test_wf_chat_channels import (  # noqa: F401
    ScriptedSession,
    _drain,
    _message,
    _sweep,
    _task,
    chat,
    events,
)

pytestmark = pytest.mark.workflow

_PROMPT = 'check support case CASE-100001 for acme'


class JobSession(ScriptedSession):
    """A session that schedules a job when asked to."""

    live: list['JobSession'] = []
    say = 'they replied'

    def __init__(self, key, *, on_task, jobs=None, resume='', **kwargs):
        super().__init__(key, on_task=on_task)
        self.jobs = jobs
        self.cli_session_id = resume or 'sess-1'
        self.resumed_only = False
        self.kwargs = kwargs
        self.stopped = self.listening = False
        JobSession.live.append(self)

    async def ask(self, prompt: str) -> str:
        said = prompt.rsplit('\n\n', 1)[-1]
        if said == 'follow it':
            self.jobs.apply(
                'CronCreate', {'id': 'j1', 'recurring': True}, _PROMPT
            )
            await self.jobs.save()
        if 'your scheduled check started' in prompt:
            ScriptedSession.prompts.append(prompt)
            return JobSession.say
        return await super().ask(prompt)

    async def listen(self):
        self.listening = True

    async def stop(self):
        self.stopped = True
        self.running = False


@pytest.fixture
def jobs_chat(chat, monkeypatch):  # noqa: F811
    monkeypatch.setattr(conversation_module, 'new_session', JobSession)
    monkeypatch.setattr(follow, 'new_session', JobSession)
    JobSession.live = []
    JobSession.say = 'they replied'
    return chat


async def _follow(adapter):
    await chat_manager.handle(adapter, _message('follow it'))
    await _drain()
    adapter.sent.clear()
    [conversation] = chat_manager._conversations.values()
    assert list(conversation.jobs) == ['j1']
    return conversation


async def _tick():
    """One pass of the watcher's job upkeep."""
    await follow.sweep(chat_manager)
    await follow.rearm(chat_manager)
    await _drain()


async def _stored_jobs():
    async with chat_manager.sessions() as db:
        return (await db.scalars(select(ChatSession.jobs))).all()


async def test_a_deactivated_users_jobs_stop_and_return_with_them(
    jobs_chat,
    test_user,
    async_db_session,
):
    conversation = await _follow(jobs_chat)
    [session] = JobSession.live
    test_user.is_active = False
    await async_db_session.commit()
    await _tick()
    await _tick()
    assert session.stopped and conversation.session is None
    assert len(JobSession.live) == 1  # nothing started for them
    assert jobs_chat.sent == []
    test_user.is_active = True
    await async_db_session.commit()
    await _tick()
    assert JobSession.live[-1].listening
    assert list(conversation.jobs) == ['j1']


async def test_a_revoked_link_ends_the_process(jobs_chat, async_db_session):
    await _follow(jobs_chat)
    [session] = JobSession.live
    binding = await async_db_session.scalar(select(ChatBinding))
    token = await async_db_session.get(ApiToken, binding.token_id)
    token.revoked_at = '2026-01-01T00:00:00+00:00'
    await async_db_session.commit()
    await _tick()
    assert session.stopped
    assert chat_manager._conversations == {}
    assert await _stored_jobs() == []
    assert len(JobSession.live) == 1


async def test_an_unlinked_users_jobs_end(jobs_chat, async_db_session):
    conversation = await _follow(jobs_chat)
    await chat_manager.unbind(conversation.binding_id)
    await _tick()
    assert JobSession.live[0].stopped and len(JobSession.live) == 1


async def _set_model(monkeypatch, model):
    async def launch_key(profile_id):
        return f'{profile_id}|{model}'

    monkeypatch.setattr(resume, 'launch_key', launch_key)


async def test_a_model_change_ends_jobs_out_loud(jobs_chat, monkeypatch):
    conversation = await _follow(jobs_chat)
    conversation.jobs.told['billing_error'] = 1.0
    await _set_model(monkeypatch, 'another-model')
    await _tick()
    [line] = jobs_chat.texts()
    assert texts.JOBS_SETTINGS.en in line and _PROMPT in line
    assert not conversation.jobs and not conversation.jobs.told
    assert await _stored_jobs() == [None]
    # The next turn knows what stopped, to set it up again.
    await chat_manager.handle(jobs_chat, _message('keep following'))
    await _drain()
    assert f'Prompt of a stopped job: {_PROMPT}' in ScriptedSession.prompts[-1]


async def test_a_message_after_a_model_change_is_told_too(
    jobs_chat, monkeypatch
):
    await _follow(jobs_chat)
    await _set_model(monkeypatch, 'another-model')
    await chat_manager.handle(jobs_chat, _message('and now?'))
    await _drain()
    assert JobSession.live[0].stopped and len(JobSession.live) == 2
    assert any(texts.JOBS_SETTINGS.en in t for t in jobs_chat.texts())
    assert _PROMPT in ScriptedSession.prompts[-1]


async def test_a_restart_under_another_model_says_so(jobs_chat, monkeypatch):
    conversation = await _follow(jobs_chat)
    await conversation.close()
    chat_manager._conversations.clear()  # as after a restart
    await _set_model(monkeypatch, 'another-model')
    await _tick()
    [line] = jobs_chat.texts()
    assert texts.JOBS_SETTINGS.en in line
    assert len(JobSession.live) == 1


async def test_new_bot_credentials_end_jobs_out_loud(
    jobs_chat,
    authenticated_client,
):
    await _follow(jobs_chat)
    saved = await authenticated_client.put(
        '/api/chat-channels/fake', json={'credentials': {'secret': 'other'}}
    )
    assert saved.status_code == 200, saved.text
    await _drain()
    adapter = chat_manager._channels['fake'].adapter
    assert JobSession.live[0].stopped
    assert any(texts.JOBS_SETTINGS.en in t for t in adapter.texts())


async def test_new_credentials_tell_a_chat_not_yet_in_memory(
    jobs_chat,
    authenticated_client,
):
    conversation = await _follow(jobs_chat)
    await conversation.close()
    chat_manager._conversations.clear()  # as after a restart, before rearm
    saved = await authenticated_client.put(
        '/api/chat-channels/fake', json={'credentials': {'secret': 'other'}}
    )
    assert saved.status_code == 200, saved.text
    await _drain()
    adapter = chat_manager._channels['fake'].adapter
    [line] = adapter.texts()
    assert texts.JOBS_SETTINGS.en in line and _PROMPT in line
    assert await _stored_jobs() == [None]


async def test_a_failing_scheduled_turn_is_told_once(jobs_chat):
    conversation = await _follow(jobs_chat)
    for _ in range(3):
        await conversation.on_wake_failed(
            'billing_error', 'API Error: 402 Insufficient balance'
        )
    await _drain()
    [line] = jobs_chat.texts()
    assert 'out of credit' in line
    # Not again after a restart either.
    await conversation.close()
    chat_manager._conversations.clear()
    await _tick()
    [restored] = chat_manager._conversations.values()
    await restored.on_wake_failed('billing_error', 'API Error: 402')
    await _drain()
    assert jobs_chat.texts() == [line]


@pytest.mark.parametrize('said', ['they replied', follow.SILENT])
async def test_a_scheduled_checks_task_is_read_back_at_once(
    jobs_chat,
    async_db_session,
    test_user,
    said,
):
    conversation = await _follow(jobs_chat)
    JobSession.say = said
    task = await _task(async_db_session, test_user.id)
    await conversation.on_own_task(task.id)
    await _sweep()
    assert jobs_chat.sent == []  # nothing while it runs, not even progress
    assert chat_manager._timers == {}
    task.status = 'completed'
    await async_db_session.commit()
    await _sweep()
    assert f'task_id {task.id}' in ScriptedSession.prompts[-1]
    assert jobs_chat.texts() == ([] if said == follow.SILENT else [said])
    async with chat_manager.sessions() as db:
        assert (await db.scalars(select(ChatWatch))).all() == []
