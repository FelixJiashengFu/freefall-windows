"""Windows global Push-to-Talk hotkey via `RegisterHotKey` + release polling.

Defaults to `Ctrl+Alt+Space` so it never collides with Windows Chinese/Japanese
IME toggle (`Ctrl+Space`) or Win+Space keyboard layout switching.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import sys

from PySide6 import QtCore

log = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

VK_SPACE = 0x20
VK_F9 = 0x78
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_SHIFT = 0x10

HOTKEY_SPECS: dict[str, tuple[int, int, tuple[int, ...]]] = {
    "Ctrl+Alt+Space": (MOD_CONTROL | MOD_ALT, VK_SPACE, (VK_CONTROL, VK_MENU, VK_SPACE)),
    "Alt+Space": (MOD_ALT, VK_SPACE, (VK_MENU, VK_SPACE)),
    "F9": (0, VK_F9, (VK_F9,)),
    "Ctrl+Shift+Space": (MOD_CONTROL | MOD_SHIFT, VK_SPACE, (VK_CONTROL, VK_SHIFT, VK_SPACE)),
}


class _Msg(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class GlobalHotkeyFilter(QtCore.QAbstractNativeEventFilter):
    """Intercepts `WM_HOTKEY` on Windows and tracks hold/release state."""

    HOTKEY_ID = 0x4646  # 'FF'

    def __init__(self, on_press, on_release, parent_widget=None):
        super().__init__()
        self._on_press = on_press
        self._on_release = on_release
        self._widget = parent_widget
        self._registered = False
        self._active_vks: tuple[int, ...] = ()
        self._holding = False
        self._poll = QtCore.QTimer()
        self._poll.setInterval(30)
        self._poll.timeout.connect(self._check_release)

    def register(self, spec: str) -> bool:
        self.unregister()
        if sys.platform != "win32" or spec not in HOTKEY_SPECS:
            return False
        mods, vk, watch_vks = HOTKEY_SPECS[spec]
        hwnd = int(self._widget.winId()) if self._widget is not None else 0
        try:
            ok = ctypes.windll.user32.RegisterHotKey(hwnd, self.HOTKEY_ID, mods | MOD_NOREPEAT, vk)
            if ok:
                self._registered = True
                self._active_vks = watch_vks
                return True
        except (OSError, ValueError, RuntimeError) as exc:
            log.debug("RegisterHotKey failed for %s: %s", spec, exc)
        return False

    def unregister(self) -> None:
        self._poll.stop()
        self._holding = False
        if sys.platform == "win32" and self._registered:
            hwnd = int(self._widget.winId()) if self._widget is not None else 0
            try:
                ctypes.windll.user32.UnregisterHotKey(hwnd, self.HOTKEY_ID)
            except (OSError, ValueError, RuntimeError) as exc:
                log.debug("UnregisterHotKey failed: %s", exc)
        self._registered = False

    def nativeEventFilter(self, event_type, message):  # noqa: N802 (Qt override)
        if sys.platform != "win32" or event_type not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            msg = ctypes.cast(int(message), ctypes.POINTER(_Msg)).contents
        except Exception:
            return False, 0
        if msg.message == WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
            if not self._holding:
                self._holding = True
                self._poll.start()
                self._on_press()
            return True, 0
        return False, 0

    def _check_release(self) -> None:
        if not self._holding or sys.platform != "win32":
            self._poll.stop()
            return
        user32 = ctypes.windll.user32
        # Stop recording once the trigger key (last in tuple) or all modifiers are released.
        trigger_vk = self._active_vks[-1]
        if (user32.GetAsyncKeyState(trigger_vk) & 0x8000) == 0:
            self._holding = False
            self._poll.stop()
            self._on_release()
