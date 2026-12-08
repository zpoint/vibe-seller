"""The shared page-size budget for list-shaped tool results.

Claude Code spills a tool result to disk (and makes the model grep
the file — M6b's observed workaround) once it passes its MCP
tool-output limit: **25,000 tokens by default**, read from the
2.1.337 binary (``x=25000; … MAX_MCP_OUTPUT_TOKENS … statsig
mcp_tool … return x``), overridable per install. 25 K tokens is
roughly 100 K characters, and the limit counts the WHOLE result —
envelope, guidance blocks, JSON punctuation — not just the payload.

Every list-shaped tool therefore bounds its page by PAYLOAD
characters as well as by item count: a page stops adding items once
its payload reaches the budget, the response says how to continue
(``next_offset``), and a single oversized item is still served —
trimmed and marked, never silently dropped — so paging always makes
progress.

The budget is roughly a quarter of the character equivalent of the
client limit: generous headroom for the envelope and the per-item
framing, while still ~3× a typical historical page.
"""

#: Payload characters one list page may carry.
MAX_PAGE_CHARS = 24_000


def budgeted_page(
    items: list,
    offset: int,
    limit: int,
    size,
    *,
    budget: int | None = None,
) -> tuple[list, int | None]:
    """The items of one size-bounded page, and how to continue.

    Takes at most ``limit`` items starting at ``offset``, stopping
    earlier once the cumulative ``size(item)`` crosses ``budget``
    (the item that crosses it is NOT included — pages are
    whole-item). Always returns at least one item when any is left,
    so paging always advances. ``budget`` defaults to
    :data:`MAX_PAGE_CHARS`, resolved per call so tests can tighten
    it.

    Returns ``(page, next_offset)``; ``next_offset`` is None exactly
    when the items are exhausted.
    """
    if budget is None:
        budget = MAX_PAGE_CHARS
    if offset >= len(items):
        return [], None
    page: list = []
    used = 0
    for item in items[offset : offset + limit]:
        item_size = size(item)
        if page and used + item_size > budget:
            break
        page.append(item)
        used += item_size
    next_offset = offset + len(page)
    return page, (None if next_offset >= len(items) else next_offset)
