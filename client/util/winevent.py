"""系统级窗口事件监听（前台变化 / 窗口显示），供悬浮窗“事件驱动夺顶”使用。

Windows 会把钩子事件投递到安装钩子的线程，因此本模块用独立 daemon 线程 +
GetMessage 循环承载钩子；回调里只做轻量过滤，命中后再回调上层（上层应自行
转投到 UI 线程）。调用失败一律静默降级，不影响主流程。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import threading
from typing import Callable, Optional

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_SHOW = 0x8002

WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
OBJID_WINDOW = 0
WM_QUIT = 0x0012

WinEventProc = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,   # hWinEventHook
    wintypes.DWORD,    # event
    wintypes.HWND,     # hwnd
    wintypes.LONG,     # idObject
    wintypes.LONG,     # idChild
    wintypes.DWORD,    # dwEventThread
    wintypes.DWORD,    # dwmsEventTime
)

try:
    _user32.SetWinEventHook.restype = wintypes.HANDLE
    _user32.SetWinEventHook.argtypes = [
        wintypes.DWORD, wintypes.DWORD, wintypes.HWND, WinEventProc,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    ]
    _user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    _user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
except Exception:
    pass


def is_fullscreen(hwnd: int) -> bool:
    """窗口是否可见且铺满其所在显示器。"""
    if not hwnd:
        return False
    try:
        import win32api
        import win32con
        import win32gui

        if not win32gui.IsWindowVisible(hwnd):
            return False
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        info = win32api.GetMonitorInfo(monitor)
        ml, mt, mr, mb = info["Monitor"]
        return (left <= ml + 1 and top <= mt + 1
                and right >= mr - 1 and bottom >= mb - 1)
    except Exception:
        return False


def is_topmost(hwnd: int) -> bool:
    """窗口是否带 WS_EX_TOPMOST（置顶）。"""
    if not hwnd:
        return False
    try:
        import win32con
        import win32gui

        ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        return bool(ex & win32con.WS_EX_TOPMOST)
    except Exception:
        return False


def is_foreign_fullscreen_topmost(hwnd: int, self_hwnd: int = 0) -> bool:
    """hwnd 是否为“非本窗口、可见、置顶、铺满显示器”的窗口（如缩放器输出）。"""
    if not hwnd or hwnd == self_hwnd:
        return False
    return is_topmost(hwnd) and is_fullscreen(hwnd)


class WinEventWatcher:
    """在独立线程上安装 WinEvent 钩子，把命中事件回调给上层。

    relevant(event, hwnd, id_object) -> bool: 轻量过滤，在监听线程执行。
    on_event(event, hwnd): 命中后调用，同样在监听线程执行（上层应转投 UI 线程）。
    """

    def __init__(self,
                 on_event: Callable[[int, int], None],
                 relevant: Optional[Callable[[int, int, int], bool]] = None):
        self._on_event = on_event
        self._relevant = relevant or (lambda e, h, o: True)
        self._thread: Optional[threading.Thread] = None
        self._thread_id = 0
        self._hooks: list = []
        # 必须持有引用，否则回调被 GC 后钩子会崩溃
        self._proc = WinEventProc(self._callback)

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="win-event-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        if self._thread is None:
            return
        try:
            if self._thread_id:
                _user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        try:
            self._thread.join(timeout=2.0)
        except Exception:
            pass
        self._thread = None
        self._thread_id = 0
        self._hooks = []

    def _run(self):
        try:
            self._thread_id = _kernel32.GetCurrentThreadId()
            flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            for ev in (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_SHOW):
                hook = _user32.SetWinEventHook(ev, ev, 0, self._proc, 0, 0, flags)
                if hook:
                    self._hooks.append(hook)
            msg = wintypes.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass
        finally:
            for hook in self._hooks:
                try:
                    _user32.UnhookWinEvent(hook)
                except Exception:
                    pass
            self._hooks = []

    def _callback(self, hook, event, hwnd, id_object, id_child, thread, time):
        try:
            if not self._relevant(event, hwnd or 0, id_object):
                return
            self._on_event(event, hwnd or 0)
        except Exception:
            pass
