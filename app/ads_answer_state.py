"""What every answer from the ads service says about our stores.

The service puts two things on its answers that are not the answer
itself (documented with its API):

- ``X-Stores-State``: a digest of this installation's stores'
  authorization. The one the last store read answered with is held
  here; any other answer carrying a different one means a store lapsed,
  or was authorized again, since — and the stores are read again
  (:func:`on_stale`, which :mod:`app.ads_stores` registers).
- ``X-Error-Code`` (read with the envelope's, app/ads_envelope.py):
  :data:`AUTHORIZATION_LAPSED` is a store whose authorization no longer
  works.

:func:`app.ads_client.call` hands every answer here, the agent's calls
included, like the skill version — so the stores follow the service on
whatever call was being made anyway.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

STORES_STATE_HEADER = 'X-Stores-State'
AUTHORIZATION_LAPSED = 'authorization_lapsed'

#: The answers that ARE the store read: their digest is the one the
#: caller is about to record, never news.
_STORE_READ_PATH = '/me/stores'

#: What the stores' digest was when they were last read, and who to
#: tell when an answer says otherwise.
_state: dict[str, Any] = {'seen': None, 'on_stale': []}


def on_stale(handler: Callable[[], None]) -> None:
    """Have *handler* called when an answer says the stores changed.

    The handler only schedules work and must not raise.
    """
    _state['on_stale'].append(handler)


def forget() -> None:
    """No digest seen yet: the next answer that carries one is news."""
    _state['seen'] = None


def note(path: str, headers: Any) -> None:
    """Read the stores' digest off an answer.

    An answer to the store read itself is recorded (its caller applies
    the rows it carried). Any other answer with a different digest has
    the stores read again. No header, no information.
    """
    value = headers.get(STORES_STATE_HEADER, '')
    if not value:
        return
    if path == _STORE_READ_PATH or path.startswith(_STORE_READ_PATH + '/'):
        _state['seen'] = value
        return
    if value == _state['seen']:
        return
    for handler in list(_state['on_stale']):
        handler()
