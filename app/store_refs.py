"""One way to name a store: its id, its exact name, or its slug.

The task prompt and ``list_stores`` show stores by name. A caller that
passes a name (preferred), a slug, or an id all land on the same store.
Every surface that takes a store reference — the REST routes the
in-task MCP server calls and the external MCP tools — resolves through
here, so the accepted spellings and the error wording cannot drift.

A value that names no store, or more than one, is refused with one
factual message naming what is known: never a silent fallback to
another store, and never a block on the id/slug spellings.
"""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.store import Store


class StoreRefError(Exception):
    """*value* names no single store.

    ``status_code`` is the HTTP status its route answers with: 404 when
    nothing matches, 400 when the value matches several stores.
    """

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def as_http_error(exc: StoreRefError) -> HTTPException:
    """The route-shaped error for a :class:`StoreRefError`."""
    return HTTPException(status_code=exc.status_code, detail=exc.message)


async def resolve_store_ref(db: AsyncSession, value: str) -> Store:
    """The store *value* names: an id, an exact name, or a slug.

    Raises :class:`StoreRefError` — one factual message naming the known
    stores (or the several a value matched) — when it names no single
    store.
    """
    needle = value.strip()
    store = await db.get(Store, needle)
    if store is not None:
        return store
    stores = (await db.execute(select(Store))).scalars().all()
    matches = [s for s in stores if s.name == needle or s.slug == needle]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        known = ', '.join(sorted(s.name for s in stores)) or 'none'
        raise StoreRefError(f'No store {needle!r}. Known stores: {known}.', 404)
    listed = ', '.join(f'{s.name} (id: {s.id})' for s in matches)
    raise StoreRefError(
        f'{needle!r} matches more than one store: {listed}. Pass the store id.',
        400,
    )


async def resolve_store_id(db: AsyncSession, value: str | None) -> str | None:
    """None/blank stays None; anything else resolves to a store id."""
    if value is None or not str(value).strip():
        return None
    return (await resolve_store_ref(db, str(value))).id


async def store_names_for(
    db: AsyncSession, store_ids: set[str]
) -> dict[str, str]:
    """Build ``{store_id: name}`` for the stores these ids name."""
    ids = {sid for sid in store_ids if sid}
    if not ids:
        return {}
    result = await db.execute(
        select(Store.id, Store.name).where(Store.id.in_(ids))
    )
    return {sid: name for sid, name in result.all()}
