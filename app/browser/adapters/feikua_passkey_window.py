"""Press 「使用该Passkey登录」 in Feikua's own window on Windows.

NOT imported by the server. :func:`app.browser.wrapper_files.
ensure_agent_helpers` copies every ``*_passkey_window.py`` of this folder to
``$BH_AGENT_WORKSPACE``, and the sign-in script (``bh_signin.py``) runs them
from there, when the page itself offers no hosted passkey.

The window is not in the page and paints itself: no child window, no text
another program can read. So its class tells what it asks, and the button
is found by its place. The click is posted to that window; it needs no
focus and moves no mouse.
"""

import ctypes
import sys
import time

_CLASS = 'FeikuaPasskeyLoginDialog'
#: The button's middle above the window's lower edge, at 100 % scaling.
_BUTTON_UP = 48


def press(pid: int) -> bool:
    """Whether the button was pressed and the window has closed.

    Only in the browser with the process ``pid``: another store's can show
    such a window too.
    """
    if sys.platform != 'win32':
        return False
    user, handle = ctypes.WinDLL('user32'), ctypes.c_void_p
    user.FindWindowExW.restype = handle
    user.SetThreadDpiAwarenessContext(handle(-4))  # sizes in real pixels
    window, owner = handle(), ctypes.c_ulong()
    while owner.value != pid or not user.IsWindowVisible(window):
        window = handle(user.FindWindowExW(None, window, _CLASS, None))
        if not window:
            return False
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
    box = (ctypes.c_long * 4)()
    user.GetClientRect(window, box)
    up = _BUTTON_UP * user.GetDpiForWindow(window) // 96
    place = (box[3] - up) << 16 | box[2] // 2
    # Mouse move, left button down, left button up.
    for message, held in ((0x200, 0), (0x201, 1), (0x202, 0)):
        user.PostMessageW(window, message, held, place)
    end = time.time() + 2
    while user.IsWindowVisible(window) and time.time() < end:
        time.sleep(0.1)
    return not user.IsWindowVisible(window)
