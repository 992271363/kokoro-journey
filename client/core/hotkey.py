"""Windows 全局热键：RegisterHotKey + Qt 原生消息过滤器。"""
import ctypes
from ctypes import wintypes
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal


WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

DEFAULT_CAPTURE_HOTKEY = "Ctrl+Alt+K"
DEFAULT_HOTKEY_ID = 0x4B4A


class HotkeyError(Exception):
    pass


def parse_hotkey(sequence: str) -> Tuple[int, int]:
    parts = [p.strip() for p in str(sequence or "").split("+") if p.strip()]
    if not parts:
        raise HotkeyError("热键为空")
    key = parts[-1].upper()
    mods = 0
    for part in parts[:-1]:
        name = part.lower()
        if name in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif name == "alt":
            mods |= MOD_ALT
        elif name == "shift":
            mods |= MOD_SHIFT
        elif name in ("win", "windows", "meta"):
            mods |= MOD_WIN
        else:
            raise HotkeyError(f"不支持的修饰键: {part}")

    if len(key) == 1 and key.isalnum():
        vk = ord(key)
    elif key == "SPACE":
        vk = 0x20
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    else:
        raise HotkeyError(f"不支持的按键: {key}")
    if mods == 0:
        raise HotkeyError("全局热键至少需要一个修饰键")
    return mods, vk


def _register_hotkey(hotkey_id: int, mods: int, vk: int) -> bool:
    return bool(ctypes.windll.user32.RegisterHotKey(None, hotkey_id, mods, vk))


def _unregister_hotkey(hotkey_id: int) -> bool:
    return bool(ctypes.windll.user32.UnregisterHotKey(None, hotkey_id))


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback: Callable[[], None]):
        super().__init__()
        self._id = hotkey_id
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY and int(msg.wParam) == self._id:
                    self._callback()
                    return True, 0
        except Exception:
            pass
        return False, 0


class GlobalHotkey(QObject):
    activated = Signal()

    def __init__(self, app, sequence: str = DEFAULT_CAPTURE_HOTKEY,
                 hotkey_id: int = DEFAULT_HOTKEY_ID, parent=None,
                 registrar: Optional[Callable[[int, int, int], bool]] = None,
                 unregistrar: Optional[Callable[[int], bool]] = None):
        super().__init__(parent)
        self._app = app
        self._sequence = sequence
        self._id = hotkey_id
        self._mods, self._vk = parse_hotkey(sequence)
        self._registrar = registrar or _register_hotkey
        self._unregistrar = unregistrar or _unregister_hotkey
        self._filter = None
        self._registered = False

    @property
    def sequence(self) -> str:
        return self._sequence

    def register(self) -> None:
        if self._registered:
            return
        if not self._registrar(self._id, self._mods, self._vk):
            raise HotkeyError(f"无法注册全局热键 {self._sequence}（可能已被占用）")
        self._filter = _HotkeyFilter(self._id, self.activated.emit)
        self._app.installNativeEventFilter(self._filter)
        self._registered = True

    def unregister(self) -> None:
        if not self._registered:
            return
        if self._filter is not None:
            self._app.removeNativeEventFilter(self._filter)
            self._filter = None
        self._unregistrar(self._id)
        self._registered = False
