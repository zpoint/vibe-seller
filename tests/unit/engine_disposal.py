"""Close every database connection a unit test opens.

An aiosqlite connection runs on its own thread. An engine nobody
disposes leaves that thread alive after the test's event loop closes;
when the connection is finally collected the thread answers on the dead
loop, and pytest reports ``Event loop is closed`` against whichever test
happens to be running then. The same goes for the app's own engine,
used by the work a commit spawns in the background.
"""

from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncEngine

from app.database import engine as app_engine
from app.telemetry_tasks import drain_terminal_emits


@asynccontextmanager
async def disposing_engines(monkeypatch):
    """On exit: finish the commit-spawned work, then dispose the app's
    engine and each ``AsyncEngine`` created inside the block."""
    engines: list[AsyncEngine] = []
    init = AsyncEngine.__init__

    def record(self, *args, **kwargs):
        init(self, *args, **kwargs)
        engines.append(self)

    monkeypatch.setattr(AsyncEngine, '__init__', record)
    try:
        yield
    finally:
        await drain_terminal_emits()
        for engine in [*engines, app_engine]:
            await engine.dispose()
