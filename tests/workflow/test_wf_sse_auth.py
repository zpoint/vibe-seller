"""SSE follows the same session authentication boundary as private APIs."""

from datetime import UTC, datetime

from fastapi import Response
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import DEFAULT_USER_ID
from app.database import get_db
from app.main import app
from app.models.app_settings import AppSettings
from app.models.base import Base
from app.models.user import User
from app.routers import sse

pytestmark = pytest.mark.workflow


@pytest.fixture(autouse=True)
def immediate_event_source(monkeypatch):
    """Exercise routing/auth without waiting on the infinite event stream."""
    monkeypatch.setattr(
        sse,
        'EventSourceResponse',
        lambda _stream: Response(status_code=200),
    )


async def _require_auth(db) -> None:
    await db.merge(AppSettings(key='auth_required', value='true'))
    await db.commit()


async def test_sse_rejects_anonymous_when_auth_is_required(
    async_client, async_db_session
):
    await _require_auth(async_db_session)

    response = await async_client.get('/api/sse')

    assert response.status_code == 401


async def test_sse_accepts_authorized_user(
    authenticated_client, async_db_session
):
    await _require_auth(async_db_session)

    response = await authenticated_client.get('/api/sse')

    assert response.status_code == 200


async def test_sse_preserves_auth_disabled_mode(async_client, async_db_session):
    await db_default_admin(async_db_session)

    response = await async_client.get('/api/sse')

    assert response.status_code == 200


async def db_default_admin(db) -> None:
    db.add(
        User(
            id=DEFAULT_USER_ID,
            username='admin',
            email='admin@example.com',
            password_hash='$2b$12$test_hash',
            role='admin',
            is_active=True,
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    await db.commit()


async def test_an_open_stream_holds_no_database_connection(
    tmp_path, monkeypatch
):
    """Every open page keeps one stream open for as long as it is open;
    the pool is a fixed size, so a stream that keeps its connection
    lets open tabs starve every other request of the database."""
    # A file database with the server's own kind of pool — the shared
    # in-memory test engine would hand every session the same
    # connection and could not show one being held.
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path}/sse.db')
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        await db_default_admin(db)

    async def _get_db():
        async with maker() as session:
            yield session

    held_while_streaming: list[int] = []

    class _Stream(Response):
        async def __call__(self, scope, receive, send):
            held_while_streaming.append(engine.pool.checkedout())
            await super().__call__(scope, receive, send)

    monkeypatch.setattr(sse, 'EventSourceResponse', lambda _s: _Stream())
    app.dependency_overrides[get_db] = _get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url='http://test'
        ) as client:
            response = await client.get('/api/sse')
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()

    assert response.status_code == 200
    assert held_while_streaming == [0]
