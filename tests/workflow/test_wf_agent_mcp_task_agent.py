"""An agent run by this server may not call ``/api/mcp``.

It holds the AI bot's JWT (from its own launch config); the endpoint is
for agents outside. Everyone else keeps the access they had.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.agent_mcp.protocol import FORBIDDEN
from app.auth import create_token
from app.config import AI_BOT_ROLE, AI_BOT_USER_ID, DEFAULT_USER_ID
from app.models.app_settings import AppSettings
from app.models.task import Task
from app.models.user import User

pytestmark = pytest.mark.workflow

CREATE = {
    'jsonrpc': '2.0',
    'id': 1,
    'method': 'tools/call',
    'params': {'name': 'create_task', 'arguments': {'title': 'from-mcp'}},
}


def _bot_token(**kwargs) -> str:
    return create_token(AI_BOT_USER_ID, AI_BOT_ROLE, **kwargs)


async def _refused(client, **request) -> None:
    r = await client.post('/api/mcp', json=CREATE, **request)
    assert r.status_code == 403, r.text
    error = r.json()['error']
    assert error['code'] == FORBIDDEN
    message = error['message']
    assert 'ToolSearch' in message
    assert 'mcp__vibe-seller__vibe_seller_create_task' in message


async def _task_titles(sessions) -> list[str]:
    async with sessions() as db:
        return list((await db.execute(select(Task.title))).scalars())


async def _set_login(sessions, required: bool) -> None:
    async with sessions() as db:
        row = await db.get(AppSettings, 'auth_required')
        row.value = 'true' if required else 'false'
        # Who a server with login off serves a request as.
        if await db.get(User, DEFAULT_USER_ID) is None:
            db.add(
                User(
                    id=DEFAULT_USER_ID,
                    username='owner',
                    email='owner@example.com',
                    password_hash='disabled',
                    role='admin',
                    is_active=True,
                )
            )
        await db.commit()


@pytest.mark.parametrize('login', [True, False])
class TestTaskAgentRefused:
    async def test_bot_cookie(
        self, ai_bot_client, override_async_session, login
    ):
        await _set_login(override_async_session, login)
        await _refused(ai_bot_client)
        assert await _task_titles(override_async_session) == []

    async def test_bot_bearer(
        self, ai_bot_client, override_async_session, login
    ):
        await _set_login(override_async_session, login)
        ai_bot_client.cookies.clear()
        await _refused(
            ai_bot_client,
            headers={'Authorization': f'Bearer {_bot_token()}'},
        )
        assert await _task_titles(override_async_session) == []


async def test_bot_bearer_beside_an_unusable_cookie(
    ai_bot_client, override_async_session
):
    await _set_login(override_async_session, False)
    ai_bot_client.cookies.set('auth_token', 'junk')
    await _refused(
        ai_bot_client, headers={'Authorization': f'Bearer {_bot_token()}'}
    )


async def test_lapsed_bot_token_with_login_off(
    ai_bot_client, override_async_session
):
    await _set_login(override_async_session, False)
    ai_bot_client.cookies.clear()
    lapsed = _bot_token(expires_delta=timedelta(minutes=-1))
    await _refused(ai_bot_client, headers={'Authorization': f'Bearer {lapsed}'})


async def test_bot_bearer_beside_a_person_session_cookie(
    admin_client, override_async_session
):
    """The bot's Bearer header is refused even when the cookie is a
    person's session and the request authenticated as that person."""
    await _set_login(override_async_session, True)
    await _refused(
        admin_client,
        headers={'Authorization': f'Bearer {_bot_token()}'},
    )
    assert await _task_titles(override_async_session) == []


async def test_bot_identity_outside_its_role_claim(
    ai_bot_client, override_async_session
):
    """The refusal follows the AI-bot user itself, not only its role."""
    await _set_login(override_async_session, True)
    async with override_async_session() as db:
        bot = await db.get(User, AI_BOT_USER_ID)
        bot.role = 'admin'
        await db.commit()
    ai_bot_client.cookies.clear()
    await _refused(
        ai_bot_client,
        headers={
            'Authorization': (f'Bearer {create_token(AI_BOT_USER_ID, "admin")}')
        },
    )
    assert await _task_titles(override_async_session) == []


async def test_the_owner_and_their_external_agent_are_served(
    admin_client, override_async_session
):
    minted = await admin_client.post('/api/auth/tokens', json={'name': 'x'})
    for headers in (
        {},  # the signed-in web session
        {'Authorization': f'Bearer {minted.json()["token"]}'},
        {'Authorization': f'Bearer {create_token(DEFAULT_USER_ID, "admin")}'},
    ):
        r = await admin_client.post('/api/mcp', json=CREATE, headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()['result']['isError'] is False
