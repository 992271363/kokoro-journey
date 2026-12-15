import ctypes
import sys
import winreg

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow

from ui.styles import qss_for
from util.config import Settings


def get_system_theme() -> str:
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            0,
            winreg.KEY_READ,
        )
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return "light" if value == 1 else "dark"
    except Exception:
        return "light"


def resolve_theme_mode(mode: str = None) -> str:
    if mode is None:
        mode = Settings().get("themeMode", "system")
    if mode == "system":
        return get_system_theme()
    return mode


def is_dark_theme(mode: str = None) -> bool:
    return resolve_theme_mode(mode) == "dark"


def resolve_ui_style(style: str = None) -> str:
    if style is None:
        style = Settings().get("uiStyle", "modern")
    return "classic" if style == "classic" else "modern"


def current_ui_style() -> str:
    return resolve_ui_style()


def set_dark_titlebar(widget, dark: bool) -> None:
    if sys.platform != "win32" or widget is None:
        return
    try:
        hwnd = int(widget.winId())
        value = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


class _TitleBarFilter(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, (QMainWindow, QDialog)):
            dark = is_dark_theme()
            QTimer.singleShot(0, lambda w=obj: set_dark_titlebar(w, dark))
        return False


def _install_titlebar_filter(app) -> None:
    if getattr(app, "_kokoro_titlebar_filter", None) is not None:
        return
    flt = _TitleBarFilter(app)
    app._kokoro_titlebar_filter = flt
    app.installEventFilter(flt)


def apply_theme(mode: str, style: str = None):
    resolved = resolve_theme_mode(mode)
    dark = resolved == "dark"
    resolved_style = resolve_ui_style(style)

    app = QApplication.instance()
    target = qss_for(resolved_style, dark)
    if app.styleSheet() != target:
        app.setStyleSheet(target)

    _install_titlebar_filter(app)
    for widget in app.topLevelWidgets():
        if widget.isVisible() and isinstance(widget, (QMainWindow, QDialog)):
            set_dark_titlebar(widget, dark)

    Settings().set("themeMode", mode)
    Settings().set("uiStyle", resolved_style)
