import winreg
from PySide6.QtWidgets import QApplication
from ui.styles import MODERN_LIGHT_QSS, MODERN_DARK_QSS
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
    """把 themeMode（light/dark/system）解析成实际生效的 light/dark。"""
    if mode is None:
        mode = Settings().get("themeMode", "system")
    if mode == "system":
        return get_system_theme()
    return mode


def is_dark_theme(mode: str = None) -> bool:
    return resolve_theme_mode(mode) == "dark"


def apply_theme(mode: str):
    resolved = resolve_theme_mode(mode)

    app = QApplication.instance()
    target = MODERN_DARK_QSS if resolved == "dark" else MODERN_LIGHT_QSS
    if app.styleSheet() != target:
        app.setStyleSheet(target)

    Settings().set("themeMode", mode)
