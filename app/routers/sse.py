import asyncio

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.auth import get_current_user
from app.database import get_db
from app.events.bus import event_bus
from app.models.user import User

router = APIRouter(prefix='/api/sse', tags=['sse'])


@router.get('')
async def sse_events(
    _user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The event stream every open page (and every listener) keeps open.

    The stream never touches the database, so it gives its connection
    back before it starts. ``get_db`` is one session per request, the
    one the auth lookup above just used, and a request's session is
    closed only after its response is fully sent — which for this
    response is when the client goes away. Held that long, each open
    tab would keep one database connection open for as long as it
    stayed open.
    """
    await db.close()
    queue = event_bus.subscribe()

    async def stream():
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=30)
                    yield {'data': msg}
                except TimeoutError:
                    yield {'data': '{"type":"ping"}'}
        except asyncio.CancelledError:
            pass
        finally:
            event_bus.unsubscribe(queue)

    return EventSourceResponse(stream())
