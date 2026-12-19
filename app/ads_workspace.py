"""Opening the hosted ads workspace (the vibe-ads console).

The workspace covers every authorized store of this installation, so
the one-time link names no store and asks for ``chrome="none"`` — the
core pages without the product sidebar. It is minted with the
installation's key on this side; the key never reaches the browser.
"""

from __future__ import annotations

from app import ads_client


async def request_link(session) -> dict:
    """Mint a one-time workspace link with the installation's key.

    The link is single-use and short-lived: mint it from the click that
    opens it, never ahead of time.
    """
    return await ads_client.call(
        session,
        '/console/session',
        method='POST',
        json_body={'store_id': None, 'chrome': 'none'},
    )
