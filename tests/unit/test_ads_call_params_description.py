"""The ``params`` argument of ``vibe_seller_ads_call`` says what it is.

2026-12-16..21, on the ads service: the most common customer mistake —
11 of the 21 refusals in that week's audit, from three installs — was
an agent holding the tool's own ``marketplace`` argument and putting it
in ``params`` instead, so it reached the service as a query parameter
the route refuses (the client, not the service, resolves the store and
marketplace to the ``store_key`` it fills). Every call recovered in one
round; the sentence pinned here is that round made unnecessary: the
schema's ``params`` description states where the store and the
marketplace are chosen, as knowledge — what ``params`` carries — rather
than a prohibition.
"""

from __future__ import annotations

import pytest

from app.mcp_tool_schemas import TOOLS

pytestmark = pytest.mark.unit


def test_params_says_where_the_store_is_chosen():
    tool = next(t for t in TOOLS if t['name'] == 'vibe_seller_ads_call')
    description = tool['inputSchema']['properties']['params']['description']
    assert 'store and marketplace are chosen' in description
    assert "tool's own fields" in description
    # Knowledge, not prohibition: it says what params carries.
    assert 'carries only what the path itself takes' in description
    assert 'never' not in description
