"""界面风格切换：经典/极简两种壳层可即时互换，并保留常用状态。"""
import _common  # noqa: F401

import sys

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from ui.tokens import palette_for
from ui.window import Mywindow
from util.config import Settings

_common.patch_heavy(Mywindow)
_common.ensure_db()

app = QApplication(sys.argv)
settings = Settings()
settings.set("uiStyle", "classic")
settings.set("themeMode", "light")
settings.set("monitorEnabled", True)

win = Mywindow()
win.show()
app.processEvents()

ok = True


def check(name, cond):
    global ok
    ok &= bool(cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def same_rgb(color, value):
    expected = QColor(value)
    return (color.red(), color.green(), color.blue()) == (
        expected.red(), expected.green(), expected.blue())


check("启动为经典风格", win.is_classic_ui())
check("经典有工具栏", hasattr(win, "_toolbar"))
check("经典无侧边栏", not hasattr(win, "sidebar"))
check("经典显示菜单栏", win.menuBar().isVisible())
check("经典 chip 高 40", win._btn_group_all.height() == 40)
check("经典管理按钮宽 40", win._btn_manage.width() == 40)

win.search_edit.setText("alpha")
win.token = "token"
win.username = "alice"
win._restore_account_display()
win.monitor_controller.pause()
win._set_monitor_visual(True)
app.processEvents()

win.apply_ui_style("modern", "light")
app.processEvents()
check("切到极简", not win.is_classic_ui())
check("极简有侧边栏", hasattr(win, "sidebar"))
check("极简无工具栏", not hasattr(win, "_toolbar"))
check("极简隐藏菜单栏", not win.menuBar().isVisible())
check("搜索文本保留", win.search_edit.text() == "alpha")
check("账号显示保留", win.account_button.text().startswith("alice"))
check("暂停状态保留", win.btn_monitor_toggle.property("paused") is True)
check("极简 chip 高 30", win._btn_group_all.height() == 30)
check("极简管理按钮宽 32", win._btn_manage.width() == 32)
check("uiStyle 已保存", settings.get("uiStyle") == "modern")

_fc = win.float_window._theme_colors()
_light = palette_for(False)
check("极简浅色悬浮窗背景跟随主题", same_rgb(_fc["bg"], _light["surface"]))
check("极简浅色悬浮窗边框跟随主题",
      same_rgb(_fc["border"], _light["border_strong"]))

win.apply_ui_style("modern", "dark")
app.processEvents()
_fc = win.float_window._theme_colors()
_dark = palette_for(True)
check("仅切换明暗时悬浮窗跟随主题", same_rgb(_fc["bg"], _dark["surface"]))
check("仅切换明暗时悬浮窗正文跟随主题", same_rgb(_fc["text"], _dark["text"]))
win.apply_ui_style("modern", "light")
app.processEvents()

win.open_stats()
app.processEvents()
check("极简统计进入页面", win._pages.currentWidget() is win._stats_page)

win._on_nav_page("apps")
win.apply_ui_style("classic", "dark")
app.processEvents()
check("切回经典", win.is_classic_ui())
check("切回后有工具栏", hasattr(win, "_toolbar"))
check("切回后无侧边栏", not hasattr(win, "sidebar"))
check("切回后菜单栏可见", win.menuBar().isVisible())
check("深色已保存", settings.get("themeMode") == "dark")
check("搜索文本仍保留", win.search_edit.text() == "alpha")
check("账号显示仍保留", win.account_button.text().startswith("alice"))
check("暂停状态仍保留", win.btn_monitor_toggle.property("paused") is True)

_fc = win.float_window._theme_colors()
check("切回经典后悬浮窗恢复旧配色", _fc["bg"].getRgb() == (30, 41, 59, 235))
check("切回经典后悬浮窗边框恢复旧配色",
      _fc["border"].getRgb() == (148, 163, 184, 90))

import ui.stats as stats_mod  # noqa: E402
import ui.analysis as analysis_mod  # noqa: E402

calls = []
stats_mod.StatsDialog.exec = lambda self: calls.append("stats")
analysis_mod.AnalysisDialog.exec = lambda self: calls.append("analysis")
win.open_stats()
win.open_analysis()
check("经典统计打开对话框", calls == ["stats", "analysis"])

win._is_closing = True
win.close()
win.deleteLater()
app.processEvents()
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
