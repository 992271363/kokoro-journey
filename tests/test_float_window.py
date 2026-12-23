"""悬浮窗：严格前台显示 / 状态映射 / 名称解析 / 几何缩放 / 点击穿透 / 位置钳制。"""
import _common  # noqa: F401

import os
import sys

from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from util.config import Settings
from ui.float_window import FloatWindow

app = QApplication(sys.argv)

ok = True


def check(name, cond):
    global ok
    ok &= cond
    print(f"[{'PASS' if cond else 'FAIL'}] {name}")


def reset_prefs():
    for key in ("floatWindowEnabled", "floatWindowAlwaysOnTop", "floatWindowClickThrough",
                "floatWindowSnapToEdge", "floatWindowHideOnFullscreen", "floatWindowHideOnPick",
                "floatWindowAutoCollapse", "floatWindowScale", "floatWindowOpacity", "floatWindowPos"):
        Settings().set(key, None)
    Settings().set("floatWindowEnabled", True)
    Settings().set("floatWindowAlwaysOnTop", True)
    Settings().set("floatWindowClickThrough", False)
    Settings().set("floatWindowSnapToEdge", True)
    Settings().set("floatWindowHideOnFullscreen", False)   # 测试中不启动全屏定时器
    Settings().set("floatWindowHideOnPick", True)
    Settings().set("floatWindowAutoCollapse", True)
    Settings().set("floatWindowScale", 100)
    Settings().set("floatWindowOpacity", 100)


reset_prefs()
names = {"c:/g/a.exe": "老头环"}
fw = FloatWindow(None)
fw.set_app_name_provider(lambda p: names.get(p, ""))
fw.apply_settings()


def set_fg(path, title=""):
    """模拟前台程序（直接注入，不依赖 win32）。"""
    fw._fg_path = path
    fw._fg_title = title
    fw._fg_icon = fw._icon_for(None, path)
    fw._refresh_display()


# ---- 状态映射（严格前台）----
set_fg("")
fw.on_status({})
check("无焦点态", fw.current_state() == "none")

set_fg("c:/g/a.exe")
fw.on_status({"c:/g/a.exe": {"name": "a.exe", "focus": 65,
                             "runtime_seconds": 300, "is_focused": True}})
check("前台监控应用→focused", fw.current_state() == "focused")
check("应用显示名（自定义名优先）", fw.current_name() == "老头环")
check("本次焦点秒数", fw.current_focus() == 65)
check("本次运行秒数", fw.current_runtime() == 300)

fw.on_status({"c:/g/a.exe": {"name": "a.exe", "focus": 66,
                             "runtime_seconds": 301, "is_focused": True}})
check("时间每秒刷新", fw.current_focus() == 66 and fw.current_runtime() == 301)

set_fg("c:/x/b.exe", "B 窗口标题")
fw.on_status({})
check("非监控前台→running", fw.current_state() == "running")
check("非监控前台名称取窗口标题", fw.current_name() == "B 窗口标题")
check("非监控前台时间 --", fw.current_focus() == 0 and fw.current_runtime() == 0)

# 暂离 / 暂停
set_fg("c:/g/a.exe")
fw.on_status({"c:/g/a.exe": {"name": "a.exe", "focus": 10,
                             "runtime_seconds": 20, "is_focused": True}})
fw.on_idle(True)
check("暂离态", fw.current_state() == "idle")
fw.on_idle(False)
check("回来→按前台显示", fw.current_state() == "focused")

fw.on_paused(True)
check("暂停态", fw.current_state() == "paused")
fw.on_status({"c:/g/a.exe": {"name": "a.exe", "focus": 11,
                             "runtime_seconds": 21, "is_focused": True}})
check("暂停时忽略实时数据", fw.current_state() == "paused")
fw.on_status({})
set_fg("")
fw.on_paused(False)
check("恢复监控后无焦点", fw.current_state() == "none")

# 几何缩放
w1 = fw.width()
Settings().set("floatWindowScale", 200)
fw.apply_settings()
check("缩放后尺寸变大", fw.width() > w1)
Settings().set("floatWindowScale", 100)
fw.apply_settings()
check("恢复缩放尺寸", fw.width() == w1)

# ---- 主题 / 风格 ----
from ui.tokens import palette_for  # noqa: E402


def _same_color(color, value):
    expected = QColor(value)
    return (color.red(), color.green(), color.blue()) == (
        expected.red(), expected.green(), expected.blue())


Settings().set("uiStyle", "modern")
Settings().set("themeMode", "light")
fw._state = "focused"
_c = fw._theme_colors()
_p = palette_for(False)
check("极简浅色：背景使用 surface", _same_color(_c["bg"], _p["surface"]))
check("极简浅色：背景保持半透明", _c["bg"].alpha() == 246)
check("极简浅色：边框使用 border_strong",
      _same_color(_c["border"], _p["border_strong"]))
check("极简浅色：正文使用 text", _same_color(_c["text"], _p["text"]))
check("极简浅色：次要文字使用 muted", _same_color(_c["muted"], _p["muted"]))
check("极简浅色：focused 状态使用 success",
      _same_color(fw._state_color(), _p["success"]))
fw._state = "running"
check("极简浅色：running 状态使用 accent_text",
      _same_color(fw._state_color(), _p["accent_text"]))

Settings().set("themeMode", "dark")
_c = fw._theme_colors()
_p = palette_for(True)
check("极简深色：背景使用 surface", _same_color(_c["bg"], _p["surface"]))
check("极简深色：背景保持半透明", _c["bg"].alpha() == 235)
check("极简深色：正文使用 text", _same_color(_c["text"], _p["text"]))

Settings().set("uiStyle", "classic")
_c = fw._theme_colors()
check("经典深色：保留旧背景", _c["bg"].getRgb() == (30, 41, 59, 235))
check("经典深色：保留旧边框", _c["border"].getRgb() == (148, 163, 184, 90))
check("经典深色：保留旧正文", _c["text"].getRgb() == (226, 232, 240, 255))
fw._state = "focused"
check("经典深色：保留旧状态色",
      _same_color(fw._state_color(), QColor("#22c55e")))

Settings().set("themeMode", "light")
_c = fw._theme_colors()
check("经典浅色：保留旧背景", _c["bg"].getRgb() == (255, 255, 255, 246))
check("经典浅色：保留旧边框", _c["border"].getRgb() == (15, 23, 42, 40))

Settings().set("uiStyle", "modern")
_light_bg = fw._theme_colors()["bg"].getRgb()
Settings().set("themeMode", "dark")
check("切换明暗后悬浮窗颜色实时变化",
      fw._theme_colors()["bg"].getRgb() != _light_bg)
Settings().set("uiStyle", "classic")
check("切换风格后悬浮窗颜色实时变化",
      fw._theme_colors()["bg"].getRgb() == (30, 41, 59, 235))

Settings().set("uiStyle", "modern")
Settings().set("themeMode", "light")
fw._state = "none"

# 点击穿透
Settings().set("floatWindowClickThrough", True)
fw.apply_settings()
check("点击穿透属性已设置", fw.testAttribute(Qt.WA_TransparentForMouseEvents))
Settings().set("floatWindowClickThrough", False)
fw.apply_settings()
check("关闭点击穿透", not fw.testAttribute(Qt.WA_TransparentForMouseEvents))

# 置顶
Settings().set("floatWindowAlwaysOnTop", True)
fw.apply_settings()
check("置顶标志", bool(fw.windowFlags() & Qt.WindowStaysOnTopHint))
Settings().set("floatWindowAlwaysOnTop", False)
fw.apply_settings()
check("取消置顶标志", not bool(fw.windowFlags() & Qt.WindowStaysOnTopHint))

# 位置钳制
fw.show()
app.processEvents()
fw.move(99999, 99999)
fw._clamp_to_screen()
_r = fw._screen_available()
check("越界位置被钳制回屏幕",
      _r.left() <= fw.x() <= _r.right() and _r.top() <= fw.y() <= _r.bottom())
fw.hide()

# ---- 前台轮询：数据源 = 系统当前前台程序 ----
fw._enabled = True
fw.show()
app.processEvents()
fw._fg_timer.stop()   # 测试中手动驱动，避免定时器干扰

fw.on_status({"c:/g/a.exe": {"name": "a.exe", "focus": 12,
                             "runtime_seconds": 34, "is_focused": True}})
fw._resolve_foreground = lambda: {"hwnd": 0, "pid": 4242,
                                  "path": "c:/g/a.exe", "title": "白色相簿2"}
fw._poll_foreground()
check("轮询：前台监控应用→focused",
      fw.current_state() == "focused" and fw.current_name() == "老头环")

# 自身进程成为前台 → 忽略，保持上一个软件
fw._resolve_foreground = lambda: {"hwnd": 0, "pid": os.getpid(),
                                  "path": "", "title": "自己"}
fw._poll_foreground()
check("轮询：自身进程前台被忽略（保持上一个）",
      fw.current_state() == "focused" and fw.current_name() == "老头环")

# 前台=非监控软件 → running，取窗口标题，时间 --
fw.on_status({})
fw._resolve_foreground = lambda: {"hwnd": 0, "pid": 4242,
                                  "path": "c:/x/b.exe", "title": "B 窗口标题"}
fw._poll_foreground()
check("轮询：非监控前台→running",
      fw.current_state() == "running" and fw.current_name() == "B 窗口标题")

# 尺寸自适应：宽度落在上下限区间
_s = fw._scale
check("宽度自适应在范围内", 140 * _s <= fw.width() <= 250 * _s)

# 几何：容器比矩形高，且矩形左端插入容器内（容器中心处）
_m = fw._metrics()
_d, _rh, _rx, _mg = _m[1], _m[2], _m[3], _m[5]
check("容器边长大于矩形高", _d > _rh)
check("矩形左端插入容器内", _mg <= _rx < _mg + _d)

# 超长名称不撑爆窗口（宽度被上限钳制；+8px 为覆盖圆角的右侧留白）
fw._resolve_name = lambda p: "很长的应用名称" * 10
fw._poll_foreground()
check("超长名称宽度被钳制", fw.width() <= 260 * _s)

# ---- 圆角不裁字：右侧留白须覆盖矩形圆角半径，中文长时间末字“秒”不被裁 ----
import ui.float_window as _fwmod
from PySide6.QtGui import QFont, QFontMetrics


def _paint_text_area():
    _m = fw._metrics()
    _s = _m[0]
    _left = _m[5] + _m[1] + 6.0 * _s
    _w = (_m[3] + _m[4]) - _left - _fwmod._TEXT_RIGHT_PAD * _s
    return _s, _w


def _longest_sub_natural(_s):
    _sf = QFont(fw.font())
    _sf.setPointSizeF(max(6.5, 9.0 * _s))
    _fms = QFontMetrics(_sf)
    return max(_fms.horizontalAdvance("本次焦点 " + fw._lines[1]),
               _fms.horizontalAdvance("本次运行 " + fw._lines[2]))


_s_rc = fw._metrics()[0]
check("右侧留白覆盖圆角半径",
      _fwmod._TEXT_RIGHT_PAD * _s_rc >= _fwmod._RECT_CORNER * _s_rc)

Settings().set("timeFormat", "chinese")
set_fg("c:/g/a.exe")
fw.on_status({"c:/g/a.exe": {"name": "a.exe",
                             "focus": 12 * 3600 + 34 * 60 + 56,
                             "runtime_seconds": 12 * 3600 + 34 * 60 + 56,
                             "is_focused": True}})
check("中文长时间文本为 12小时34分56秒", fw._lines[2] == "12小时34分56秒")
_ss, _avail = _paint_text_area()
check("中文长时间：文本区容纳末字（含秒）", _avail >= _longest_sub_natural(_ss))
Settings().set("timeFormat", "english")

fw.hide()

# ---- 内置图标：仅“无焦点”状态放大铺满圆且居中 ----
_icon_pm = QPixmap(64, 64)
_icon_pm.fill(QColor(255, 0, 0))
fw._app_icon = QIcon(_icon_pm)
fw._icon = fw._app_icon
fw._state = "none"
fw._lines = ("无焦点", "--", "--")
fw._apply_geometry()
fw.show()
app.processEvents()
fw._fg_timer.stop()
_img = fw.grab().toImage()
_cx = _cy = _mg + _d / 2.0
_probe = _d / 2.0 - 6.0        # 圆内、状态环内侧


def _is_red(x, y):
    c = _img.pixelColor(int(x), int(y))
    return c.red() > 200 and c.green() < 80 and c.blue() < 80


check("无焦点：内置图标铺满容器（左）", _is_red(_cx - _probe, _cy))
check("无焦点：内置图标铺满容器（右）", _is_red(_cx + _probe, _cy))
check("无焦点：内置图标铺满容器（上）", _is_red(_cx, _cy - _probe))
check("无焦点：内置图标铺满容器（下）", _is_red(_cx, _cy + _probe))
check("无焦点：内置图标居中（容器中心为图标色）", _is_red(_cx, _cy))
check("左侧容器为圆角方形（对角比圆更满）",
      _img.pixelColor(int(_cx + 18), int(_cy + 18)).alpha() > 0)

# ---- 其他状态：程序图标放大到目标尺寸（不裁角、不铺满）----
_exe_ic = QIcon()
_exe_pm = QPixmap(16, 16)        # 模拟 get_exe_icon 的 16px 源图
_exe_pm.fill(QColor(0, 0, 255))
_exe_ic.addPixmap(_exe_pm)
fw._icon = _exe_ic
fw._state = "focused"
fw._lines = ("老头环", "00:10", "01:00")
fw._apply_geometry()
app.processEvents()
_img2 = fw.grab().toImage()


def _is_blue(x, y):
    c = _img2.pixelColor(int(x), int(y))
    return c.blue() > 200 and c.red() < 80 and c.green() < 80


check("其他状态：图标已放大（半径12处为图标色）",
      _is_blue(_cx + 12, _cy) and _is_blue(_cx, _cy - 12))
check("其他状态：未铺满容器（半径20处留白）", not _is_blue(_cx + 20, _cy))
check("其他状态：图标居中（容器中心为图标色）", _is_blue(_cx, _cy))
fw.hide()

# ---- 事件驱动夺顶：_ensure_topmost 门控 / 监听器启停 ----
import win32gui
import ui.float_window as _fwmod


class _FakeWatcher:
    last = None

    def __init__(self, on_event, relevant):
        self.started = False
        self.stopped = False
        _FakeWatcher.last = self

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


_real_watcher = _fwmod.WinEventWatcher
_fwmod.WinEventWatcher = _FakeWatcher

_swp_calls = []
_real_swp = win32gui.SetWindowPos
win32gui.SetWindowPos = lambda *a, **k: _swp_calls.append(a)

fw._enabled = True
fw._always_on_top = True
fw._pick_mode = False
fw.show()
app.processEvents()

_swp_calls.clear()
fw._ensure_topmost()
check("夺顶：置顶+可见时调用 SetWindowPos(HWND_TOPMOST)",
      len(_swp_calls) == 1 and _swp_calls[0][1] == -1)

fw._always_on_top = False
_swp_calls.clear()
fw._ensure_topmost()
check("夺顶：关闭置顶时不调用", len(_swp_calls) == 0)

fw._always_on_top = True
fw._enabled = False
_swp_calls.clear()
fw._ensure_topmost()
check("夺顶：未启用时不调用", len(_swp_calls) == 0)

fw._enabled = True
win32gui.SetWindowPos = _real_swp
fw.hide()
app.processEvents()

# 监听器启停（先清掉先前可能已建立的监听器）
fw._always_on_top = False
fw._sync_topmost()
check("监听器：关闭置顶时不启动", fw._watcher is None)

fw._always_on_top = True
fw._sync_topmost()
_w1 = _FakeWatcher.last
check("监听器：启用+置顶时启动", _w1 is not None and _w1.started)
check("兜底定时器：启用时运行", fw._topmost_timer.isActive())

fw._always_on_top = False
fw._sync_topmost()
check("监听器：关闭置顶时停止", _w1.stopped and fw._watcher is None)
check("兜底定时器：关闭时停止", not fw._topmost_timer.isActive())

_fwmod.WinEventWatcher = _real_watcher

# ---- 事件驱动夺顶：事件过滤 ----
_real_fft = _fwmod.is_foreign_fullscreen_topmost
_fwmod.is_foreign_fullscreen_topmost = lambda hwnd, self_hwnd=0: True
check("事件过滤：窗口显示命中全屏置顶窗",
      fw._win_event_relevant(0x8002, 111, 0))
_fwmod.is_foreign_fullscreen_topmost = lambda hwnd, self_hwnd=0: False
check("事件过滤：窗口显示忽略普通窗口",
      not fw._win_event_relevant(0x8002, 111, 0))
check("事件过滤：前台变化总是处理", fw._win_event_relevant(0x0003, 0, 0))
_fwmod.is_foreign_fullscreen_topmost = _real_fft

# ---- 全屏隐藏启发式：存在缩放器输出时不隐藏 ----
import win32api
import win32con

_real_fg = win32gui.GetForegroundWindow
_real_cls = win32gui.GetClassName
_real_rect = win32gui.GetWindowRect
_real_enum = win32gui.EnumWindows
_real_mfw = win32api.MonitorFromWindow
_real_mi = win32api.GetMonitorInfo

win32gui.GetForegroundWindow = lambda: 777
win32gui.GetClassName = lambda h: "GameWindowClass"
win32gui.GetWindowRect = lambda h: (0, 0, 1920, 1080)
win32api.MonitorFromWindow = lambda h, f: 1
win32api.GetMonitorInfo = lambda m: {"Monitor": (0, 0, 1920, 1080)}

win32gui.EnumWindows = lambda cb, extra: cb(888, None)
_fwmod.is_foreign_fullscreen_topmost = lambda hwnd, self_hwnd=0: hwnd == 888
check("全屏隐藏：存在缩放器全屏置顶窗时不隐藏",
      fw._foreground_is_fullscreen() is False)

win32gui.EnumWindows = lambda cb, extra: cb(int(fw.winId()), None)
check("全屏隐藏：无缩放器输出时按全屏隐藏",
      fw._foreground_is_fullscreen() is True)

_fwmod.is_foreign_fullscreen_topmost = _real_fft
win32gui.GetForegroundWindow = _real_fg
win32gui.GetClassName = _real_cls
win32gui.GetWindowRect = _real_rect
win32gui.EnumWindows = _real_enum
win32api.MonitorFromWindow = _real_mfw
win32api.GetMonitorInfo = _real_mi

# ---- 吸附后自动收起（贴边薄梯形 + 悬停展开）----
Settings().set("floatWindowAutoCollapse", True)
fw._auto_collapse = True
fw._always_on_top = False          # 避免启动真实置顶监听线程
fw._locked = False
fw.set_enabled(True)
app.processEvents()
check("轮询定时器随启用运行", fw._hover_timer.isActive())
fw._hover_timer.stop()             # 关掉真实轮询，改为手动驱动，保证确定性
fw._collapsed = False
fw._apply_geometry()
_s = fw._scale
_t, _l = fw._collapse_metrics()
check("收起厚度/长度随缩放", abs(_t - 12 * _s) < 1e-6 and abs(_l - 44 * _s) < 1e-6)

fw._collapse_edge = "left"
check("箭头：左边→向右（吸附反方向）", fw._arrow_dir() == "right")
fw._collapse_edge = "right"
check("箭头：右边→向左", fw._arrow_dir() == "left")
fw._collapse_edge = "top"
check("箭头：上边→向下", fw._arrow_dir() == "down")
fw._collapse_edge = "bottom"
check("箭头：下边→向上", fw._arrow_dir() == "up")

# 吸附→收起：放到左缘附近
_r = fw._screen_available()
fw._expanded_pos = QPoint(_r.left() + 5, _r.top() + 200)
fw.move(fw._expanded_pos)
edge = fw._snap_to_edge()
check("吸附返回左边缘", edge == "left")
fw._collapse(edge)
check("收起状态置位", fw._collapsed and fw._collapse_edge == "left")
check("收起为薄梯形（宽<高）", fw.width() < fw.height())
check("收起贴左缘", fw.x() == _r.left())
_w_full, _h_full = fw._expanded_w(), fw._expanded_h()
check("收起宽度=厚度", fw.width() == int(round(_t)))
check("收起高度=长度", fw.height() == int(round(_l)))

# 悬停（全局光标轮询驱动，不用 enter/leave）：光标在梯形内 → 展开
_collapsed_rect = fw.geometry()
fw._hover_update(_collapsed_rect.center())
check("悬停展开回到全尺寸",
      (not fw._collapsed) and fw.width() == _w_full and fw.height() == _h_full)
check("悬停展开标记置位", fw._hover_expanded is True)
check("展开后仍贴左缘", fw.x() == _r.left())

# 光标仍在展开窗内 → 保持展开（不抖动）
fw._hover_update(fw.geometry().center())
check("光标在窗内保持展开", not fw._collapsed)

# 光标移出展开窗 → 收起
fw._hover_update(QPoint(_r.right() - 1, _r.bottom() - 1))
check("移开后再次收起", fw._collapsed and fw.width() < fw.height())

# 菜单/设置期间抑制收起
fw._hover_update(_collapsed_rect.center())          # 先展开
fw._suppress_collapse = True
fw._hover_update(QPoint(_r.right() - 1, _r.bottom() - 1))
check("抑制期间不收起", not fw._collapsed)
fw._suppress_collapse = False

# 关闭自动收起时，移出也不收起
fw._auto_collapse = False
fw._hover_update(QPoint(_r.right() - 1, _r.bottom() - 1))
check("关闭自动收起时移出不收起", not fw._collapsed)
fw._auto_collapse = True

# 关闭自动收起：收起态立即展开，吸附不再收起
Settings().set("floatWindowAutoCollapse", False)
fw._collapsed = True
fw._collapse_edge = "left"
fw._apply_geometry()
fw.apply_settings()
check("关闭自动收起后立即展开", not fw._collapsed)
check("关闭自动收设置已读取", fw._auto_collapse is False)
fw.set_enabled(False)
check("轮询定时器随禁用停止", not fw._hover_timer.isActive())

# ---- 悬停动作圆钮 ----
from PySide6.QtTest import QTest
from PySide6.QtCore import QPointF

fw.set_enabled(True)
app.processEvents()
fw._hover_timer.stop()
fw._menu_timer.stop()
fw._hide_hover_actions()

check("圆钮延迟为 0.5 秒", fw._menu_timer.interval() == 500)
fw._hover_update(fw.geometry().center())
check("悬停启动圆钮计时", fw._menu_timer.isActive())
fw._hover_update(QPoint(fw.geometry().right() + 200, fw.geometry().bottom() + 200))
check("移出取消圆钮计时", not fw._menu_timer.isActive())

fw._hover_update(fw.geometry().center())
fw._show_hover_actions()
app.processEvents()
check("超过延迟显示 4 个圆钮",
      fw._actions_visible and len(fw._action_button_rects) == 4)
_main_h = fw._metrics()[7]
check("圆钮位于悬浮窗下方",
      all(rect.top() >= _main_h for _key, _label, rect in fw._action_button_rects))
check("圆钮都在窗口内",
      all(0 <= rect.left() and rect.right() <= fw.width()
          and 0 <= rect.top() and rect.bottom() <= fw.height()
          for _key, _label, rect in fw._action_button_rects))

_key, _label, _rect = fw._action_button_rects[0]
fw._hover_update(fw.mapToGlobal(_rect.center().toPoint()))
check("圆钮 hover 高亮", fw._hovered_action == _key)

_actions = []
_activated = []
fw.action_requested.connect(lambda key: _actions.append(key))
fw.activated.connect(lambda: _activated.append(True))
QTest.mouseClick(fw, Qt.LeftButton, Qt.NoModifier, _rect.center().toPoint())
app.processEvents()
check("点击圆钮发出占位动作", _actions == [_key])
check("点击圆钮不打开主窗口", _activated == [])

check("四个圆钮都有图标",
      all(fw._action_icon_name(k) for k, _l, _r in fw._action_button_rects))
check("暂停前第一个圆钮为暂停图标", fw._action_icon_name("pause") == "pause")
fw.on_paused(True)
check("暂停后第一个圆钮显示恢复",
      fw._action_button_rects[0][1] == "恢复")
check("暂停后第一个圆钮为播放图标", fw._action_icon_name("pause") == "play")
fw.on_paused(False)

_img_actions = fw.grab().toImage()
check("圆钮模式可正常绘制",
      not _img_actions.isNull() and _img_actions.height() == fw.height())

fw._hover_update(QPoint(fw.geometry().right() + 200, fw.geometry().bottom() + 200))
check("移出后隐藏圆钮", not fw._actions_visible)

# 贴底显示时临时上移，隐藏后恢复原位
_r = fw._screen_available()
fw._collapsed = False
fw._apply_geometry()
fw.move(_r.left() + 10, _r.bottom() - fw._metrics()[7] + 1)
_origin = fw.pos()
fw._show_hover_actions()
check("贴底时圆钮窗口上移", fw.y() < _origin.y())
fw._hide_hover_actions()
check("隐藏圆钮后位置恢复", fw.pos() == _origin)

fw.set_enabled(False)
check("禁用悬浮窗隐藏圆钮", not fw._actions_visible)

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
