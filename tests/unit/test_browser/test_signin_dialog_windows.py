"""Feikua's own passkey window is pressed on Windows.

That window paints itself and is no part of the page, so nothing but the
window's class and its button's place can be used. A real window of the
same class and size stands in for it here.
"""

import ctypes
import os
import sys
import threading

import pytest

from app.browser.adapters.feikua_passkey_window import press

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(sys.platform != 'win32', reason='Windows windows'),
]

# The dialog at 100 % scaling: its size, and the blue button in it.
_SIZE = (378, 244)
_BUTTON = (36, 180, 341, 211)


class _Dialog:
    """A window that closes when its button gets a whole click."""

    def __init__(self, name):
        self.name, self.clicks, self.ready = name, [], threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self.thread.start()
        assert self.ready.wait(10)
        return self

    def __exit__(self, *_):
        self.user.PostMessageW(ctypes.c_void_p(self.window), 0x10, 0, 0)
        self.thread.join(10)

    def _run(self):
        handle, number = ctypes.c_void_p, ctypes.c_ssize_t
        self.user = user = ctypes.WinDLL('user32')
        user.SetThreadDpiAwarenessContext.argtypes = [handle]
        user.SetThreadDpiAwarenessContext(-4)
        user.DefWindowProcW.argtypes = [handle, ctypes.c_uint, number, number]
        user.DefWindowProcW.restype = number
        user.DestroyWindow.argtypes = [handle]
        user.GetDpiForWindow.argtypes = [handle]
        user.CreateWindowExW.restype = handle
        user.CreateWindowExW.argtypes = [
            ctypes.c_ulong,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_ulong,
            *[ctypes.c_int] * 4,
            *[handle] * 4,
        ]
        kind = ctypes.WINFUNCTYPE(number, handle, ctypes.c_uint, number, number)
        down = []

        def answer(window, message, extra, place):
            scale = user.GetDpiForWindow(window) / 96
            x, y = (place & 0xFFFF) / scale, (place >> 16) / scale
            left, top, right, bottom = _BUTTON
            on_button = left < x < right and top < y < bottom
            if message == 0x201 and on_button:
                down.append(1)
            elif message == 0x202:
                self.clicks.append(on_button and bool(down))
                if self.clicks[-1]:
                    user.DestroyWindow(window)
            elif message == 2:
                user.PostQuitMessage(0)
            return user.DefWindowProcW(window, message, extra, place)

        class WindowClass(ctypes.Structure):
            _fields_ = [
                ('style', ctypes.c_uint),
                ('answer', kind),
                ('class_extra', ctypes.c_int),
                ('window_extra', ctypes.c_int),
                *[(n, handle) for n in ('instance', 'icon', 'cursor', 'brush')],
                ('menu', ctypes.c_wchar_p),
                ('name', ctypes.c_wchar_p),
            ]

        self.keep = WindowClass(answer=kind(answer), name=self.name)
        user.RegisterClassW(ctypes.byref(self.keep))
        scale = user.GetDpiForSystem() / 96
        # Popup, visible, never activated.
        self.window = user.CreateWindowExW(
            0x08000080,
            self.name,
            '',
            0x90000000,
            40,
            40,
            *(round(side * scale) for side in _SIZE),
            *[None] * 4,
        )
        self.ready.set()
        message = ctypes.create_string_buffer(64)
        while user.GetMessageW(message, None, 0, 0) > 0:
            user.DispatchMessageW(message)
        user.UnregisterClassW(self.name, None)


def test_the_button_of_the_sign_in_window_is_pressed_once():
    with _Dialog('FeikuaPasskeyLoginDialog') as dialog:
        assert press(os.getpid()) is True
    assert dialog.clicks == [True]


def test_the_window_of_another_store_is_left_alone():
    with _Dialog('FeikuaPasskeyLoginDialog') as dialog:
        assert press(os.getppid()) is False
    assert dialog.clicks == []


def test_the_window_that_offers_to_save_a_passkey_is_left_alone():
    with _Dialog('FeikuaPasskeyMakeCredentialDialog') as dialog:
        assert press(os.getpid()) is False
    assert dialog.clicks == []
