"""进程级 DPI 感知设置。

必须在创建 QApplication **之前**调用：一旦 QApplication 建立，
Windows 会忽略后续的 DPI 感知变更，拾取覆盖层/窗口缩放可能错位。
"""
import ctypes


def enable_dpi_awareness() -> bool:
    """依次尝试 PER_MONITOR_AWARE_V2 / shcore / 旧 API，返回是否成功。"""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return True
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return True
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        return True
    except Exception:
        return False
