"""Vibe Seller's additions to browser-harness's helpers.

NOT imported by the server. :func:`app.browser.wrapper_files.
ensure_agent_helpers` copies this file to ``$BH_AGENT_WORKSPACE/
agent_helpers.py``, which every wrapper exports. browser-harness loads
that file at the end of its own ``helpers`` module and every public name
here REPLACES the harness's own, so an agent's heredoc gets these
versions under the names the skill documents.

**A click that submits a form must be read once, after the page it
opened.** The harness's ``wait_for_load()`` polls
``document.readyState`` — and right after such a click the OLD page is
still ``complete``, so it returns at once and the next read shows the
page from BEFORE the submit. An agent then concludes the click was lost
and clicks again: the form is submitted twice (observed: an order's
shipping option was selected twice in one run). Here a click or key
press first marks the page; ``wait_for_load()`` reads the mark and waits
for the page the click opened, and only then checks ``readyState``:

* the page is leaving (``beforeunload`` fired) → wait for the new
  document, or for the main frame to stop loading with the old one still
  in place (the response was a download, or the navigation was
  cancelled);
* the page is still the marked one after a short settle window → the
  click changed nothing outside the page; return as before.
"""

import time

from browser_harness import helpers as _bh

#: The harness helpers this module wraps or calls. If a harness release
#: renamed one, the overrides are dropped at the end of this file and
#: the harness runs with its own helpers: an exception here would break
#: every heredoc, since the harness loads this file inside its own
#: ``helpers`` import.
_WRAPS = ('click_at_xy', 'press_key', 'wait_for_load', 'drain_events')
_CALLS = ('js', 'cdp')
_COMPATIBLE = all(
    callable(getattr(_bh, name, None)) for name in _WRAPS + _CALLS
)

# The harness's own versions, captured BEFORE the loader replaces the
# public names in its module with the ones below (which would make a
# call through ``_bh`` recurse).
_harness_click_at_xy = getattr(_bh, 'click_at_xy', None)
_harness_press_key = getattr(_bh, 'press_key', None)
_harness_wait_for_load = getattr(_bh, 'wait_for_load', None)
_harness_drain_events = getattr(_bh, 'drain_events', None)

#: How long a marked page may stay put before the click counts as one
#: that did not navigate. A navigation's ``beforeunload`` fires within
#: milliseconds of the click.
_SETTLE_SECONDS = 0.5

_POLL_SECONDS = 0.05

_MARK = (
    '(() => { window.__vsMarked = 1; window.__vsLeaving = 0;'
    " addEventListener('beforeunload', () => { window.__vsLeaving = 1; },"
    ' {once: true}); return 1; })()'
)
_STATE = (
    "window.__vsMarked === 1 ? (window.__vsLeaving ? 'leaving' : 'stay')"
    " : 'new'"
)

#: Whether a click in THIS run marked the page and nothing has waited on
#: it yet (a heredoc is one process; the mark itself lives in the page).
_marked = False

#: Events this module drained while waiting, handed back by
#: ``drain_events`` — so ``wait_for_network_idle`` and an agent's own
#: drain still see everything the browser sent.
_held: list = []


def drain_events():
    global _held
    events, _held = _held + _harness_drain_events(), []
    return events


def _mark_page() -> None:
    global _marked
    # Everything the browser sent BEFORE this click is history (the
    # page's own earlier load stopped loading too): keep it for later
    # readers, but out of the wait's view.
    _held.extend(_harness_drain_events())
    try:
        _bh.js(_MARK)
        _marked = True
    except Exception:  # a native dialog, a closed tab: click unmarked
        _marked = False


def click_at_xy(x, y, button='left', clicks=1):
    _mark_page()
    return _harness_click_at_xy(x, y, button=button, clicks=clicks)


def press_key(key, modifiers=0):
    # Enter in a form submits it, exactly like its button.
    _mark_page()
    return _harness_press_key(key, modifiers=modifiers)


def _state() -> str:
    try:
        return _bh.js(_STATE) or 'new'
    except Exception:
        # The old page's context is being torn down mid-navigation.
        return 'leaving'


def _main_frame_stopped_in_place(main_frame: str | None) -> bool:
    """Whether the main frame stopped loading since the last look."""
    events = _harness_drain_events()
    _held.extend(events)
    return any(
        event.get('method') == 'Page.frameStoppedLoading'
        and (
            main_frame is None
            or (event.get('params') or {}).get('frameId') == main_frame
        )
        for event in events
    )


def _main_frame_id() -> str | None:
    try:
        return _bh.cdp('Page.getFrameTree')['frameTree']['frame']['id']
    except Exception:
        return None


def wait_for_load(timeout=15.0):
    """Wait for the page a click opened, then ``readyState == complete``.

    See the module docstring. Returns what the harness's own wait
    returns: ``True`` once the page is complete, ``False`` on timeout.
    """
    global _marked
    deadline = time.time() + timeout
    armed, _marked = _marked, False
    state = _state()
    if armed and state == 'stay':
        settle = min(deadline, time.time() + _SETTLE_SECONDS)
        while state == 'stay' and time.time() < settle:
            time.sleep(_POLL_SECONDS)
            state = _state()
    if state == 'leaving':
        main_frame = _main_frame_id()
        while time.time() < deadline:
            state = _state()
            if state != 'leaving':
                break
            if _main_frame_stopped_in_place(main_frame) and (
                _state() == 'leaving'
            ):
                # The load ended and the old page is still the page:
                # a download, or a cancelled navigation.
                break
            time.sleep(_POLL_SECONDS)
    # At least one readyState check, even when the wait used the budget.
    return _harness_wait_for_load(
        timeout=max(_POLL_SECONDS * 2, deadline - time.time())
    )


if not _COMPATIBLE:
    # Leave the harness exactly as it ships (see _WRAPS).
    del click_at_xy, press_key, wait_for_load, drain_events
