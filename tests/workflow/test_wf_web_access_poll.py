"""Workflow tests for the Remote Control web-access poll.

Each user account is asked once; the first answer is kept on the
server and reported as one event, and a repeat or a tab-close beacon
changes nothing. With telemetry off (env var, Settings toggle, or the
built-in pytest/CI guards) the poll is hidden and nothing is recorded
or sent — the same ``telemetry.is_enabled()`` gate every other event
passes through.
"""

import asyncio
import json

import pytest
from sqlalchemy import select

from app import telemetry
from app.events.bus import event_bus
from app.models.app_settings import AppSettings
from app.models.user import User
from app.routers.app_settings import SETTINGS_CHANGED_EVENT
from app.routers.web_access_poll import (
    ANSWER_NO,
    ANSWER_YES_NOT_WILLING,
    ANSWER_YES_UNKNOWN,
    ANSWER_YES_WILLING,
)
from app.telemetry_events import TelemetryEvent

pytestmark = pytest.mark.workflow


class _RecordingClient:
    """Stands in for the posthog client: records every capture()."""

    def __init__(self):
        self.events: list[dict] = []

    def capture(self, **kwargs):
        self.events.append(kwargs)

    def set(self, **kwargs):
        pass


@pytest.fixture
def live_telemetry(monkeypatch) -> _RecordingClient:
    """A telemetry client as a running server would have after init().

    Bypasses only the pytest/env guards that keep the test suite from
    opening a real network client; every gate below (``is_enabled``,
    ``send``) runs its real code.
    """
    client = _RecordingClient()
    monkeypatch.setattr(telemetry, '_client', client)
    monkeypatch.setattr(telemetry, '_install_id', 'test-install-id')
    monkeypatch.setattr(telemetry, '_db_disabled', False)
    monkeypatch.setenv('VIBE_SELLER_TELEMETRY', '1')
    return client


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
    assert r.json() == {'ok': True, 'recorded': True}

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


async def test_a_real_send_reaches_the_telemetry_client(
    admin_client,
    admin_user,
    live_telemetry,
    override_async_session,
):
    """The poll's event goes through telemetry.send, not a side path."""
    assert telemetry.is_enabled() is True
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }

    r = await admin_client.post(
        '/api/web-access-poll', json={'wants': True, 'pay': True}
    )
    assert r.json() == {'ok': True, 'recorded': True}
    assert [e['event'] for e in live_telemetry.events] == [
        TelemetryEvent.WEB_ACCESS_POLL_ANSWERED
    ]
    event = live_telemetry.events[0]
    assert event['distinct_id'] == 'test-install-id'
    assert event['properties']['wants_access'] is True
    assert event['properties']['willing_to_pay'] == 'yes'
    assert event['properties']['user_hash'] == telemetry.user_hash(
        admin_user.id
    )


async def test_env_opt_out_hides_the_poll_and_stores_and_sends_nothing(
    admin_client,
    admin_user,
    live_telemetry,
    override_async_session,
    monkeypatch,
):
    monkeypatch.setenv('VIBE_SELLER_TELEMETRY', '0')
    assert telemetry.is_enabled() is False
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }
    r = await admin_client.post(
        '/api/web-access-poll', json={'wants': True, 'pay': False}
    )
    assert r.status_code == 200
    assert r.json() == {'ok': True, 'recorded': False}
    assert await _stored_answer(override_async_session, admin_user.id) is None
    # Every other event is dropped by the same gate.
    telemetry.send(TelemetryEvent.TASK_CREATED, {'source': 'ui'})
    assert live_telemetry.events == []

    # Removing the opt-out opens the same gate for the poll and for
    # every other event again.
    monkeypatch.setenv('VIBE_SELLER_TELEMETRY', '1')
    assert telemetry.is_enabled() is True
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }
    r = await admin_client.post('/api/web-access-poll', json={'wants': False})
    assert r.json() == {'ok': True, 'recorded': True}
    assert [e['event'] for e in live_telemetry.events] == [
        TelemetryEvent.WEB_ACCESS_POLL_ANSWERED
    ]


async def test_the_settings_toggle_hides_the_poll_and_stores_and_sends_nothing(
    admin_client,
    admin_user,
    live_telemetry,
    override_async_session,
):
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }

    r = await admin_client.put(
        '/api/settings', json={'telemetry_enabled': False}
    )
    assert r.status_code == 200
    assert telemetry.is_enabled() is False
    settings = (await admin_client.get('/api/settings')).json()
    assert settings['telemetry_enabled'] == 'false'
    # Turning telemetry off sends nothing, not even the toggle itself.
    assert live_telemetry.events == []
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }
    r = await admin_client.post('/api/web-access-poll', json={'wants': False})
    assert r.status_code == 200
    assert r.json() == {'ok': True, 'recorded': False}
    assert await _stored_answer(override_async_session, admin_user.id) is None
    telemetry.send(TelemetryEvent.TASK_CREATED, {'source': 'ui'})
    assert live_telemetry.events == []

    # Back on: the poll is asked again, the answer is kept, and both
    # the re-enable and the answer are reported.
    r = await admin_client.put(
        '/api/settings', json={'telemetry_enabled': True}
    )
    assert r.status_code == 200
    assert telemetry.is_enabled() is True
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': True,
    }
    r = await admin_client.post('/api/web-access-poll', json={'wants': False})
    assert r.json() == {'ok': True, 'recorded': True}
    assert await _stored_answer(override_async_session, admin_user.id) == (
        ANSWER_NO
    )
    assert [e['event'] for e in live_telemetry.events] == [
        TelemetryEvent.SETTING_CHANGED,
        TelemetryEvent.WEB_ACCESS_POLL_ANSWERED,
    ]


async def test_toggling_telemetry_broadcasts_settings_changed(
    admin_client, live_telemetry
):
    queue = event_bus.subscribe()
    try:
        await admin_client.put(
            '/api/settings', json={'telemetry_enabled': False}
        )
        off = json.loads(await asyncio.wait_for(queue.get(), timeout=1))
        await admin_client.put(
            '/api/settings', json={'telemetry_enabled': True}
        )
        on = json.loads(await asyncio.wait_for(queue.get(), timeout=1))
    finally:
        event_bus.unsubscribe(queue)
    assert off == {
        'type': SETTINGS_CHANGED_EVENT,
        'key': 'telemetry_enabled',
        'value': 'false',
    }
    assert on == {
        'type': SETTINGS_CHANGED_EVENT,
        'key': 'telemetry_enabled',
        'value': 'true',
    }


async def test_builtin_guards_leave_no_client_and_block_the_poll(
    admin_client,
    admin_user,
    override_async_session,
    monkeypatch,
):
    # No env opt-out: only the pytest / CI guards keep init() from
    # opening a client.
    monkeypatch.delenv('VIBE_SELLER_TELEMETRY', raising=False)
    monkeypatch.setattr(telemetry, '_client', None)
    monkeypatch.setattr(telemetry, '_install_id', None)
    monkeypatch.setattr(telemetry, '_db_disabled', False)

    assert telemetry._running_under_pytest() is True
    telemetry.init()
    assert telemetry._client is None
    assert telemetry.is_enabled() is False
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }
    r = await admin_client.post('/api/web-access-poll', json={'wants': True})
    assert r.json() == {'ok': True, 'recorded': False}
    assert await _stored_answer(override_async_session, admin_user.id) is None
    telemetry.send(TelemetryEvent.TASK_CREATED, {'source': 'ui'})

    # A CI runner's fresh server: the CI guard alone refuses init().
    monkeypatch.setattr(telemetry, '_running_under_pytest', lambda: False)
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    telemetry.init()
    assert telemetry._client is None
    assert telemetry.is_enabled() is False
    assert (await admin_client.get('/api/web-access-poll')).json() == {
        'eligible': False,
    }
    r = await admin_client.post('/api/web-access-poll', json={'wants': True})
    assert r.json() == {'ok': True, 'recorded': False}
    assert await _stored_answer(override_async_session, admin_user.id) is None
