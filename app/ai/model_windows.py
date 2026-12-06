"""A catalog model's ``window``: its valid range and the release floor.

``window`` is the context (tokens) a model-dropdown option runs with,
and it becomes ``CLAUDE_CODE_AUTO_COMPACT_WINDOW`` verbatim — so the
synced catalog may carry only a value Claude Code honours, and never
loses the window this release shipped for a model.
"""

from app.ai.provider_presets import PROVIDER_MODELS

#: Claude Code treats any smaller auto-compact window as this one.
MIN_WINDOW = 100_000
#: The largest window a catalog entry may declare.
MAX_WINDOW = 10_000_000


def valid_window(value: object) -> bool:
    """An int (never a bool) in the range Claude Code honours."""
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_WINDOW <= value <= MAX_WINDOW
    )


def with_bundled_windows(preset_id: str, entries: list) -> list:
    """``entries`` with each missing ``window`` taken from the release.

    A catalog fetched or cached before models carried a window (or one
    that omits it) must not erase the release's: the context-window
    upgrade fills stored profiles from it once, and a value filled
    from a guess is never revisited.
    """
    bundled = {
        m['id']: m['window']
        for m in PROVIDER_MODELS.get(preset_id, [])
        if 'window' in m
    }
    return [
        e
        if 'window' in e or e['id'] not in bundled
        else {**e, 'window': bundled[e['id']]}
        for e in entries
    ]
