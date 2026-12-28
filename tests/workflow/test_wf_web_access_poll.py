"""Workflow tests for the Remote Control web-access poll.

Each user account is asked once; the first answer is kept on the
server and reported as one event, and a repeat or a tab-close beacon
changes nothing. With telemetry off the poll is hidden and nothing is
recorded.
"""

import pytest
from sqlalchemy import select

from app import telemetry
from app.models.app_settings import AppSettings
from app.models.user import User
from app.routers.web_access_poll import (
    ANSWER_NO,
    ANSWER_YES_NOT_WILLING,
    ANSWER_YES_UNKNOWN,
    ANSWER_YES_WILLING,
)
from app.telemetry_events import TelemetryEvent

pytestmark = pytest.mark.workflow


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        telemetry,
        'send',
        lambda name, props=None: events.append((name, props)),
    )
    monkeypatch.setattr(telemetry, 'is_enabled', lambda: True)
    return events


async def _stored_answer(override_async_session, user_id: str):
    async with override_async_session() as db:
        return (
            await db.execute(
                select(User.web_access_poll_answer).where(User.id == user_id)
            )
        ).scalar_one()


async def test_each_user_is_asked_once(
    admin_client,
    member_client,
    admin_user,
    member_user,
    sent,
    override_async_session,
):
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }
    assert (await member_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }

    r = await admin_client.post(
        '/api/web-access-poll', json={'wants': True, 'pay': True}
    )
    assert r.status_code == 200
    assert r.json() == {'ok': True}

    # The admin is done; the member on the same install is still asked.
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }
    assert (await member_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }

    r = await member_client.post('/api/web-access-poll', json={'wants': False})
    assert r.status_code == 200
    assert (await member_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }

    assert (
        await _stored_answer(override_async_session, admin_user.id)
        == ANSWER_YES_WILLING
    )
    assert (
        await _stored_answer(override_async_session, member_user.id)
        == ANSWER_NO
    )
    assert sent == [
        (
            TelemetryEvent.WEB_ACCESS_POLL_ANSWERED,
            {
                'wants_access': True,
                'willing_to_pay': 'yes',
                'user_hash': telemetry.user_hash(admin_user.id),
            },
        ),
        (
            TelemetryEvent.WEB_ACCESS_POLL_ANSWERED,
            {
                'wants_access': False,
                'willing_to_pay': 'not_asked',
                'user_hash': telemetry.user_hash(member_user.id),
            },
        ),
    ]


async def test_a_repeat_answer_changes_nothing_and_sends_no_event(
    admin_client, admin_user, sent, override_async_session
):
    await admin_client.post(
        '/api/web-access-poll', json={'wants': True, 'pay': False}
    )
    assert len(sent) == 1

    # The countdown's own request racing a tab-close beacon, or a second
    # tab: the first answer stands and nothing more is reported.
    r = await admin_client.post('/api/web-access-poll', json={'wants': False})
    assert r.status_code == 200
    assert len(sent) == 1
    assert (
        await _stored_answer(override_async_session, admin_user.id)
        == ANSWER_YES_NOT_WILLING
    )


async def test_an_unanswered_second_level_is_still_recorded(
    admin_client, admin_user, sent, override_async_session
):
    r = await admin_client.post('/api/web-access-poll', json={'wants': True})
    assert r.status_code == 200
    assert (
        await _stored_answer(override_async_session, admin_user.id)
        == ANSWER_YES_UNKNOWN
    )
    assert sent[0][1]['wants_access'] is True
    assert sent[0][1]['willing_to_pay'] == 'unknown'


async def test_telemetry_off_hides_the_poll_and_records_nothing(
    admin_client,
    admin_user,
    sent,
    override_async_session,
    monkeypatch,
):
    monkeypatch.setattr(telemetry, 'is_enabled', lambda: False)

    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }
    r = await admin_client.post('/api/web-access-poll', json={'wants': False})
    assert r.status_code == 200
    assert await _stored_answer(override_async_session, admin_user.id) is None
    assert sent == []

    # Telemetry comes back on later: the user was never asked, so the
    # poll appears and their answer can be collected then.
    monkeypatch.setattr(telemetry, 'is_enabled', lambda: True)
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }


async def test_a_signed_out_caller_is_refused_when_login_is_required(
    unauthed_client, override_async_session
):
    async with override_async_session() as db:
        await db.merge(AppSettings(key='auth_required', value='true'))
        await db.commit()

    assert (
        await unauthed_client.get('/api/web-access-poll')
    ).status_code == 401
    assert (
        await unauthed_client.post(
            '/api/web-access-poll', json={'wants': False}
        )
    ).status_code == 401
