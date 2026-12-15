"""界面风格：uiStyle 解析与经典/极简 QSS 选择。"""
import _common  # noqa: F401

import sys

from PySide6.QtWidgets import QApplication

from ui.styles import qss_for
from ui.theme import apply_theme, current_ui_style, resolve_ui_style
from util.config import Settings

app = QApplication(sys.argv)
settings = Settings()

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


settings.set("uiStyle", "modern")
check("默认极简", resolve_ui_style() == "modern")
check("显式经典", resolve_ui_style("classic") == "classic")
check("非法值回退极简", resolve_ui_style("unknown") == "modern")
check("current_ui_style 读取设置", current_ui_style() == "modern")

classic_light = qss_for("classic", False)
classic_dark = qss_for("classic", True)
modern_light = qss_for("modern", False)
modern_dark = qss_for("modern", True)

check("经典浅色保留旧蓝", "#20A4F3" in classic_light)
check("经典深色保留旧蓝", "#3b82f6" in classic_dark)
check("经典不混入暖玫瑰", "#B84C63" not in classic_light)
check("极简浅色重映射为暖玫瑰", "#B84C63" in modern_light)
check("极简深色重映射为暖玫瑰", "#B84C63" in modern_dark)
check("极简含新版外壳", "QWidget#filterBar" in modern_light)
check("经典不含新版外壳", "QWidget#filterBar" not in classic_light)

settings.set("uiStyle", "classic")
check("current_ui_style 跟随设置", current_ui_style() == "classic")

apply_theme("dark", "classic")
check("apply_theme 保存主题", settings.get("themeMode") == "dark")
check("apply_theme 保存风格", settings.get("uiStyle") == "classic")
check("apply_theme 使用经典深色 QSS", app.styleSheet() == classic_dark)

apply_theme("system", "modern")
check("切回极简并保存", settings.get("uiStyle") == "modern")
check("跟随系统使用极简 QSS", app.styleSheet() in (modern_light, modern_dark))

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
