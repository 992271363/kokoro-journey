"""桌面悬浮窗：左侧圆角方形（焦点应用图标 + 状态环）+ 右侧圆角矩形（名称/本次焦点/本次运行）。

设计要点：
- 无边框、置顶（可关）、Qt.Tool（不进任务栏）、半透明、不抢焦点。
- 可拖动、贴边吸附、记住位置；可选“点击穿透”“锁定位置”。
- 贴边吸附后自动收起为很薄的梯形标签（箭头指向屏幕内侧，与吸附方向相反），
  鼠标悬停自动展开、移开再收起；可用设置项/右键菜单开关。悬停/移开用全局光标
  轮询判定（而非 enter/leave 事件），避免窗口缩放触发系统鼠标跟踪重置造成的闪烁。
- 真置顶：除创建时设 WS_EX_TOPMOST 外，监听系统窗口事件（前台变化 /
  新出现的全屏置顶窗口）即时重新夺顶，另有低速兜底；以压在缩放器
  （Magpie / Lossless Scaling）输出之上。
- 前台为全屏应用（通常是游戏）时自动隐藏；但屏幕存在缩放器输出
  （非本窗的全屏置顶窗口）时不隐藏，改为在最上层显示。拾取窗口时自动隐藏。
- 数据来源：monitor.status_updated（1Hz）；暂离/暂停由主窗口转发。
"""
from __future__ import annotations

import math
import os
from typing import Callable, Optional

import psutil
from PySide6.QtCore import Qt, QPoint, QRectF, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QIcon, QImage,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from util.config import Settings
from util.format import format_seconds_to_text
from util.icon import get_exe_icon
from util.path import normalize_exe_path
from util.winevent import (EVENT_OBJECT_SHOW, EVENT_SYSTEM_FOREGROUND,
                           WinEventWatcher, is_foreign_fullscreen_topmost)
from ui.icons import line_icon
from ui.theme import is_dark_theme, resolve_ui_style
from ui.tokens import palette_for


_STATE_COLORS = {
    "focused": "#22c55e",
    "running": "#3b82f6",
    "idle": "#94a3b8",
    "paused": "#94a3b8",
    "none": "#64748b",
}

# 右侧圆角矩形的圆角半径（× scale）。文本右侧留白必须不小于它，
# 否则末行（“本次运行 …秒”）最后一个字符会被圆角切掉。
_RECT_CORNER = 12.0
_TEXT_RIGHT_PAD = _RECT_CORNER + 4.0   # 圆角半径 + 4px 余量

_ACTION_ITEMS = (
    ("pause", "暂停"),
    ("sync", "同步"),
    ("record", "记录"),
    ("stats", "统计"),
)
_ACTION_DIAMETER = 30.0
_ACTION_GAP = 6.0
_ACTION_TOP_GAP = 6.0
_ACTION_ICONS = {
    "pause": "pause",
    "sync": "refresh",
    "record": "plus",
    "stats": "chart",
}
_HOVER_ACTION_DELAY_MS = 500


class FloatWindow(QWidget):
    """悬浮信息窗（左圆角方形 + 右矩形）。"""

    activated = Signal()          # 左键单击
    request_settings = Signal()   # 右键“悬浮窗设置...”
    action_requested = Signal(str)  # 悬浮圆钮占位动作
    _topmost_trigger = Signal()   # 系统窗口事件命中后，转投 UI 线程重新夺顶

    def __init__(self, parent=None, app_icon: Optional[QIcon] = None):
        super().__init__(parent)
        self._app_icon = app_icon or QIcon()

        self.setObjectName("float_window")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        # 阻止全局 QSS 给本窗口画不透明底
        self.setStyleSheet("#float_window { background: transparent; }")

        # ---- 外部配置 ----
        self._scale = 1.0
        self._opacity = 1.0
        self._enabled = False
        self._always_on_top = True
        self._click_through = False
        self._snap = True
        self._hide_on_fullscreen = True
        self._pick_mode = False
        self._locked = False
        self._auto_collapse = True

        # ---- 收起（贴边薄梯形）----
        self._collapsed = False
        self._collapse_edge = ""       # left / right / top / bottom
        self._hover_expanded = False   # 当前展开是否由鼠标悬停触发
        self._suppress_collapse = False
        self._expanded_pos = QPoint()

        # ---- 运行状态 ----
        self._name_provider: Optional[Callable[[str], str]] = None
        self._cur_path = ""
        self._cur_name = ""
        self._cur_focus = 0
        self._cur_runtime = 0
        self._state = "none"
        self._idle = False
        self._paused = False
        self._icon = QIcon(app_icon) if app_icon is not None else QIcon()
        self._lines = ("无焦点", "--", "--")

        # ---- 悬停动作圆钮 ----
        self._actions_visible = False
        self._action_button_rects = []
        self._hovered_action = None
        self._action_pressed = False
        self._actions_origin_pos = None

        # ---- 前台解析 & 监控数据缓存 ----
        self._latest_status: dict = {}
        self._fg_path = ""
        self._fg_title = ""
        self._fg_icon = QIcon()

        # ---- 拖动 ----
        self._dragging = False
        self._moved = False
        self._press_pos = QPoint()
        self._last_global = QPoint()

        self._apply_flags()
        self._apply_geometry()

        self._fs_timer = QTimer(self)
        self._fs_timer.setInterval(700)
        self._fs_timer.timeout.connect(self._update_visibility)

        self._fg_timer = QTimer(self)
        self._fg_timer.setInterval(300)
        self._fg_timer.timeout.connect(self._poll_foreground)

        # ---- 置顶补偿（事件驱动 + 低速兜底）----
        self._self_hwnd = 0
        self._watcher = None
        self._topmost_trigger.connect(self._ensure_topmost, Qt.QueuedConnection)
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(4000)
        self._topmost_timer.timeout.connect(self._ensure_topmost)

        # ---- 收起后的悬停展开/移开收起：用全局光标轮询，避免 enter/leave 抖动 ----
        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(100)
        self._hover_timer.timeout.connect(lambda: self._hover_update(QCursor.pos()))

        self._menu_timer = QTimer(self)
        self._menu_timer.setSingleShot(True)
        self._menu_timer.setInterval(_HOVER_ACTION_DELAY_MS)
        self._menu_timer.timeout.connect(self._show_hover_actions)

    # ------------------------------------------------------------------ API
    def set_app_name_provider(self, provider: Callable[[str], str]):
        self._name_provider = provider

    def on_status(self, status_data: dict):
        """接收 monitor.status_updated 的字典（exe_path -> {...}），仅更新缓存。"""
        self._latest_status = status_data or {}
        self._refresh_display()

    def on_idle(self, is_idle: bool):
        self._idle = bool(is_idle)
        self._refresh_display()

    def on_paused(self, is_paused: bool):
        self._paused = bool(is_paused)
        if self._actions_visible:
            self._action_button_rects = self._compute_action_rects()
        self._refresh_display()

    def apply_settings(self):
        if getattr(self, "_actions_visible", False):
            self._hide_hover_actions()
        s = Settings()
        self._scale = max(0.6, min(2.0, int(s.get("floatWindowScale", 100)) / 100.0))
        self._opacity = max(0.3, min(1.0, int(s.get("floatWindowOpacity", 100)) / 100.0))
        self._always_on_top = bool(s.get("floatWindowAlwaysOnTop", True))
        self._click_through = bool(s.get("floatWindowClickThrough", False))
        self._snap = bool(s.get("floatWindowSnapToEdge", True))
        self._hide_on_fullscreen = bool(s.get("floatWindowHideOnFullscreen", True))
        self._auto_collapse = bool(s.get("floatWindowAutoCollapse", True))
        if not self._auto_collapse and self._collapsed:
            self._expand()
        self._apply_flags()
        self._apply_geometry()
        self.setWindowOpacity(self._opacity)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, self._click_through)
        if self._hide_on_fullscreen and self._enabled:
            self._fs_timer.start()
        else:
            self._fs_timer.stop()
        self._sync_topmost()
        self._refresh_display()

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        if self._enabled:
            if self._collapsed:
                self._expand()
            self.apply_settings()
            self._restore_pos()
            self.show()
            self._fg_timer.start()
            self._hover_timer.start()
            self._sync_topmost()
        else:
            self._menu_timer.stop()
            self._hide_hover_actions()
            if self._collapsed:
                self._expand()
            self._fs_timer.stop()
            self._fg_timer.stop()
            self._hover_timer.stop()
            self._sync_topmost()
            self.hide()

    def set_pick_mode(self, on: bool):
        self._pick_mode = bool(on)
        if self._pick_mode:
            self._menu_timer.stop()
            self._hide_hover_actions()
            self.hide()
        else:
            self._update_visibility()
        self._sync_topmost()

    # ---- 供测试/主窗口读取 ----
    def current_state(self) -> str:
        return self._state

    def current_name(self) -> str:
        return self._cur_name

    def current_focus(self) -> int:
        return self._cur_focus

    def current_runtime(self) -> int:
        return self._cur_runtime

    # --------------------------------------------------------------- 内部
    def _resolve_name(self, exe_path: str) -> str:
        if self._name_provider is None:
            return ""
        try:
            return self._name_provider(exe_path) or ""
        except Exception:
            return ""

    # ---- 前台解析 & 显示刷新 ----
    def _match_monitored(self, path: str) -> str:
        """把前台路径匹配到 status 里的被监控键（容忍路径大小写/斜杠差异）。"""
        if not path:
            return ""
        if path in self._latest_status:
            return path
        key = normalize_exe_path(path)
        for candidate in self._latest_status:
            if normalize_exe_path(candidate) == key:
                return candidate
        return ""

    def _refresh_display(self):
        """严格按当前前台程序显示：暂停/暂离 > 前台监控应用 > 任意前台程序 > 无焦点。"""
        if self._paused:
            self._state, self._icon, self._lines = "paused", self._app_icon, ("已暂停", "--", "--")
            self._apply_geometry()
            self.update()
            return
        if self._idle:
            self._state, self._icon, self._lines = "idle", self._app_icon, ("暂离", "--", "--")
            self._apply_geometry()
            self.update()
            return

        status = self._latest_status
        monitored = self._match_monitored(self._fg_path)

        if monitored:
            data = status.get(monitored, {})
            name = (self._resolve_name(monitored)
                    or data.get("name")
                    or os.path.splitext(os.path.basename(monitored))[0])
            self._cur_path = monitored
            self._cur_name = name
            self._cur_focus = int(data.get("focus", 0))
            self._cur_runtime = int(data.get("runtime_seconds", 0))
            self._state = "focused"
            icon = self._icon_for(None, monitored)
            self._icon = icon if not icon.isNull() else self._app_icon
            self._lines = (name,
                           format_seconds_to_text(self._cur_focus),
                           format_seconds_to_text(self._cur_runtime))
        elif self._fg_path or self._fg_title:
            name = (self._resolve_name(self._fg_path)
                    or self._fg_title
                    or os.path.splitext(os.path.basename(self._fg_path))[0]
                    or "未知程序")
            self._cur_path = self._fg_path
            self._cur_name = name
            self._cur_focus = 0
            self._cur_runtime = 0
            self._state = "running"
            self._icon = self._fg_icon if not self._fg_icon.isNull() else self._app_icon
            self._lines = (name, "--", "--")
        else:
            self._cur_path = ""
            self._cur_name = ""
            self._cur_focus = 0
            self._cur_runtime = 0
            self._state = "none"
            self._icon = self._app_icon
            self._lines = ("无焦点", "--", "--")

        self._apply_geometry()
        self.update()

    def _poll_foreground(self):
        if not self._enabled or not self.isVisible() or self._paused:
            return
        info = self._resolve_foreground()
        if info is None:
            return
        pid = info.get("pid")
        if pid is not None and int(pid) == os.getpid():
            return  # 自己的窗口，保持上一个
        self._fg_path = info.get("path") or ""
        self._fg_title = info.get("title") or ""
        self._fg_icon = self._icon_for(info.get("hwnd"), self._fg_path)
        self._refresh_display()

    def _resolve_foreground(self):
        """返回当前前台顶层窗口信息；失败返回 None（保持上一个）。"""
        try:
            import win32gui
            import win32process

            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            root = win32gui.GetAncestor(hwnd, 2)  # GA_ROOT
            if root:
                hwnd = root
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            title = win32gui.GetWindowText(hwnd) or ""
            try:
                path = psutil.Process(pid).exe() or ""
            except Exception:
                path = ""
            return {"hwnd": int(hwnd), "pid": int(pid), "path": path, "title": title}
        except Exception:
            return None

    def _icon_for(self, hwnd, path: str) -> QIcon:
        if path:
            try:
                icon = get_exe_icon(path)
                if icon is not None and not icon.isNull():
                    return icon
            except Exception:
                pass
        if hwnd:
            icon = self._window_icon(hwnd)
            if not icon.isNull():
                return icon
        return QIcon()

    @staticmethod
    def _window_icon(hwnd) -> QIcon:
        try:
            import win32con
            import win32gui

            hicon = 0
            try:
                hicon = win32gui.SendMessage(hwnd, win32con.WM_GETICON, win32con.ICON_BIG, 0)
            except Exception:
                hicon = 0
            if not hicon:
                try:
                    hicon = win32gui.GetClassLongPtr(hwnd, win32con.GCLP_HICON)
                except Exception:
                    hicon = 0
            if not hicon:
                return QIcon()
            return QIcon(QPixmap.fromImage(QImage.fromHICON(hicon)))
        except Exception:
            return QIcon()

    def _metrics(self):
        s = self._scale
        d = 48.0 * s           # 左侧容器边长（圆角方形）
        rh = 40.0 * s          # 右侧矩形高度（略低于容器，容器盖住矩形左端）
        margin = 6.0 * s
        pad = _TEXT_RIGHT_PAD * s   # 文本右侧内边距（覆盖圆角，避免末字被裁）
        inset = 6.0 * s        # 文本与容器的间距

        name_font = QFont(self.font())
        name_font.setPointSizeF(max(7.0, 10.5 * s))
        name_font.setBold(True)
        sub_font = QFont(self.font())
        sub_font.setPointSizeF(max(6.5, 9.0 * s))
        fm_name = QFontMetrics(name_font)
        fm_sub = QFontMetrics(sub_font)

        name, focus_text, run_text = self._lines
        name_w = fm_name.horizontalAdvance(name or "")
        sub_w = max(
            fm_sub.horizontalAdvance("本次焦点 " + focus_text),
            fm_sub.horizontalAdvance("本次运行 " + run_text),
        )
        # 名称超出上限时靠省略号收敛（绘制时 elide），但两行秒级信息必须完整
        # 显示，否则窗口不够长，最后的“秒”会被圆角矩形右端裁掉。
        text_w = max(72.0 * s, min(170.0 * s, name_w), sub_w)

        rx = margin + d / 2.0            # 矩形左边界 = 容器中心（插入容器内）
        text_left = margin + d + inset   # 文本起点：容器右缘外
        rw = (text_left - rx) + text_w + pad
        rw = math.ceil(rw / 8.0) * 8.0   # 向上取整，保证文本区不被截短

        w = rx + rw + margin
        h = d + 2 * margin
        return s, d, rh, rx, rw, margin, int(round(w)), int(round(h))

    def _action_metrics(self):
        s = self._scale
        diameter = _ACTION_DIAMETER * s
        gap = _ACTION_GAP * s
        top_gap = _ACTION_TOP_GAP * s
        row_w = len(_ACTION_ITEMS) * diameter + (len(_ACTION_ITEMS) - 1) * gap
        return diameter, gap, top_gap, row_w

    def _action_row_rect(self) -> QRectF:
        diameter, _, top_gap, row_w = self._action_metrics()
        _, _, _, _, _, _, main_w, main_h = self._metrics()
        return QRectF((main_w - row_w) / 2.0, main_h + top_gap, row_w, diameter)

    def _action_icon_name(self, key: str) -> str:
        if key == "pause" and self._paused:
            return "play"
        return _ACTION_ICONS.get(key, "")

    def _compute_action_rects(self):
        diameter, gap, _, _ = self._action_metrics()
        row = self._action_row_rect()
        rects = []
        for i, (key, label) in enumerate(_ACTION_ITEMS):
            if key == "pause" and self._paused:
                label = "恢复"
            rect = QRectF(row.x() + i * (diameter + gap), row.y(), diameter, diameter)
            rects.append((key, label, rect))
        return rects

    def _apply_geometry(self):
        if self._collapsed:
            t, l = self._collapse_metrics()
            w, h = (t, l) if self._collapse_edge in ("left", "right") else (l, t)
            self.setFixedSize(int(round(w)), int(round(h)))
            return
        _, _, _, _, _, _, w, h = self._metrics()
        if self._actions_visible:
            diameter, _, top_gap, _ = self._action_metrics()
            h += int(round(top_gap + diameter))
        self.setFixedSize(w, h)

    # ---- 悬停动作圆钮 ----
    def _show_hover_actions(self):
        if (not self._enabled or self._pick_mode or self._dragging
                or self._suppress_collapse or self._collapsed or self._actions_visible):
            return
        self._actions_visible = True
        self._actions_origin_pos = QPoint(self.x(), self.y())
        self._action_button_rects = self._compute_action_rects()
        self._apply_geometry()
        self._ensure_actions_on_screen()
        self.update()

    def _hide_hover_actions(self, restore_pos: bool = True):
        if not self._actions_visible:
            self._hovered_action = None
            self._action_pressed = False
            return
        self._actions_visible = False
        self._hovered_action = None
        self._action_pressed = False
        self._action_button_rects = []
        self._apply_geometry()
        if restore_pos and self._actions_origin_pos is not None:
            self.move(self._actions_origin_pos)
        self._actions_origin_pos = None
        self._clamp_to_screen()
        self.update()

    def dismiss_actions(self):
        self._menu_timer.stop()
        self._hide_hover_actions()

    def _ensure_actions_on_screen(self):
        if not self._actions_visible:
            return
        r = self._screen_available()
        overflow = self.y() + self.height() - (r.bottom() + 1)
        if overflow > 0:
            self.move(self.x(), self.y() - overflow)
        if self.x() + self.width() > r.right() + 1:
            self.move(r.right() - self.width() + 1, self.y())
        if self.x() < r.left():
            self.move(r.left(), self.y())

    def _action_at(self, x: float, y: float):
        for key, label, rect in self._action_button_rects:
            if rect.contains(x, y):
                return key, label
        return None, None

    def _update_hovered_action(self, pos: QPoint):
        local = self.mapFromGlobal(pos)
        key, _ = self._action_at(local.x(), local.y())
        if key != self._hovered_action:
            self._hovered_action = key
            self.update()

    # ---- 收起：贴边薄梯形 ----
    def _collapse_metrics(self):
        s = self._scale
        return 12.0 * s, 44.0 * s   # 厚度 t / 长度 L

    def _collapsed_pos(self) -> QPoint:
        """收起时的贴边位置（以展开位姿为基准，沿边居中）。"""
        r = self._screen_available()
        t, l = self._collapse_metrics()
        base = self._expanded_pos
        edge = self._collapse_edge
        if edge == "left":
            x = r.left()
            y = base.y() + (self._expanded_h() - l) / 2.0
        elif edge == "right":
            x = r.right() - t + 1
            y = base.y() + (self._expanded_h() - l) / 2.0
        elif edge == "top":
            x = base.x() + (self._expanded_w() - l) / 2.0
            y = r.top()
        else:  # bottom
            x = base.x() + (self._expanded_w() - l) / 2.0
            y = r.bottom() - t + 1
        if edge in ("left", "right"):
            y = min(max(y, r.top()), r.bottom() - l + 1)
        else:
            x = min(max(x, r.left()), r.right() - l + 1)
        return QPoint(int(round(x)), int(round(y)))

    def _expanded_w(self) -> int:
        return self._metrics()[6]

    def _expanded_h(self) -> int:
        return self._metrics()[7]

    def _arrow_dir(self) -> str:
        """箭头方向 = 吸附方向的反向（指向屏幕内侧）。"""
        return {"left": "right", "right": "left",
                "top": "down", "bottom": "up"}.get(self._collapse_edge, "right")

    def _collapse(self, edge: str):
        if not edge:
            return
        self._menu_timer.stop()
        self._hide_hover_actions()
        if not self._collapsed:
            self._expanded_pos = self.pos()
        self._collapse_edge = edge
        self._collapsed = True
        self._hover_expanded = False
        self._apply_geometry()
        self.move(self._collapsed_pos())
        self.update()

    def _expand(self):
        if not self._collapsed:
            return
        edge = self._collapse_edge
        self._collapsed = False
        self._hover_expanded = False
        self._apply_geometry()
        r = self._screen_available()
        w, h = self.width(), self.height()
        x, y = self._expanded_pos.x(), self._expanded_pos.y()
        if edge == "left":
            x = r.left()
        elif edge == "right":
            x = r.right() - w + 1
        elif edge == "top":
            y = r.top()
        elif edge == "bottom":
            y = r.bottom() - h + 1
        self.move(x, y)
        self._clamp_to_screen()
        self._persist_pos()
        self.update()

    def _apply_flags(self):
        was_visible = self.isVisible()
        flags = Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        if self._always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible and self._enabled and not self._pick_mode:
            self.show()

    # ---- 置顶补偿（事件驱动夺顶）----
    def _ensure_topmost(self):
        """把窗口重新放到最顶层（不移动/不缩放/不抢焦点）。"""
        if not (self._enabled and self._always_on_top
                and self.isVisible() and not self._pick_mode):
            return
        try:
            import win32con
            import win32gui

            win32gui.SetWindowPos(
                int(self.winId()), win32con.HWND_TOPMOST, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
        except Exception:
            pass

    def _win_event_relevant(self, event, hwnd, id_object) -> bool:
        """在监听线程执行的轻量过滤：只有前台变化/新全屏置顶窗才值得夺顶。"""
        try:
            if event == EVENT_SYSTEM_FOREGROUND:
                return True
            if event == EVENT_OBJECT_SHOW and id_object == 0:  # OBJID_WINDOW
                return is_foreign_fullscreen_topmost(hwnd, self._self_hwnd)
        except Exception:
            pass
        return False

    def _on_win_event(self, event, hwnd):
        """监听线程回调：通过信号转投 UI 线程重新夺顶。"""
        try:
            self._topmost_trigger.emit()
        except Exception:
            pass

    def _sync_topmost(self):
        """按当前状态启停窗口事件监听与低速兜底定时器。"""
        active = self._enabled and self._always_on_top and not self._pick_mode
        if active:
            try:
                self._self_hwnd = int(self.winId())
            except Exception:
                self._self_hwnd = 0
            if self._watcher is None:
                self._watcher = WinEventWatcher(
                    self._on_win_event, self._win_event_relevant)
                self._watcher.start()
            if not self._topmost_timer.isActive():
                self._topmost_timer.start()
        else:
            if self._watcher is not None:
                self._watcher.stop()
                self._watcher = None
            self._topmost_timer.stop()

    def closeEvent(self, event):
        self._menu_timer.stop()
        self._hide_hover_actions()
        self._topmost_timer.stop()
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        self._fg_timer.stop()
        self._fs_timer.stop()
        self._hover_timer.stop()
        super().closeEvent(event)

    def _theme_colors(self):
        is_dark = is_dark_theme()
        if resolve_ui_style() == "modern":
            palette = palette_for(is_dark)
            bg = QColor(palette["surface"])
            bg.setAlpha(235 if is_dark else 246)
            return {
                "bg": bg,
                "border": QColor(palette["border_strong"]),
                "text": QColor(palette["text"]),
                "muted": QColor(palette["muted"]),
            }
        if is_dark:
            return {
                "bg": QColor(30, 41, 59, 235),
                "border": QColor(148, 163, 184, 90),
                "text": QColor(226, 232, 240),
                "muted": QColor(148, 163, 184),
            }
        return {
            "bg": QColor(255, 255, 255, 246),
            "border": QColor(15, 23, 42, 40),
            "text": QColor(15, 23, 42),
            "muted": QColor(100, 116, 139),
        }

    def _accent_color(self):
        if resolve_ui_style() == "modern":
            return QColor(palette_for(is_dark_theme())["accent"])
        return QColor("#3b82f6")

    def _state_color(self):
        state = self._state if self._state in _STATE_COLORS else "none"
        if resolve_ui_style() == "modern":
            palette = palette_for(is_dark_theme())
            key = {
                "focused": "success",
                "running": "accent_text",
                "idle": "muted",
                "paused": "muted",
                "none": "muted",
            }[state]
            return QColor(palette[key])
        return QColor(_STATE_COLORS[state])

    def showEvent(self, event):
        # 显示时启动前台轮询与全屏检测定时器，并立即夺顶
        if self._enabled:
            self._fg_timer.start()
            self._hover_timer.start()
        if self._hide_on_fullscreen and self._enabled:
            self._fs_timer.start()
        super().showEvent(event)
        try:
            self._self_hwnd = int(self.winId())
        except Exception:
            self._self_hwnd = 0
        self._sync_topmost()
        self._ensure_topmost()

    def paintEvent(self, event):
        if self._collapsed:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            self._paint_collapsed(p)
            p.end()
            return
        s, d, rh, rx, rw, margin, w, h = self._metrics()
        colors = self._theme_colors()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        cx = margin + d / 2.0
        cy = margin + d / 2.0
        ry = margin + (d - rh) / 2.0
        pad = _TEXT_RIGHT_PAD * s
        text_x = margin + d + 6.0 * s        # 文本起点：容器右缘外
        text_w = (rx + rw) - text_x - pad

        # 左侧容器：圆角方形（与方形图标契合，画在最上层盖住矩形左端）
        corner = 15.0 * s
        container = QPainterPath()
        container.addRoundedRect(QRectF(margin, margin, d, d), corner, corner)

        # 右侧圆角矩形：左端插入容器内，裁掉容器内部分（隐藏左圆角、消除缝隙）
        rect_path = QPainterPath()
        rect_path.addRoundedRect(QRectF(rx, ry, rw, rh), _RECT_CORNER * s, _RECT_CORNER * s)
        visible = rect_path.subtracted(container)
        p.fillPath(visible, colors["bg"])
        p.save()
        p.setClipPath(visible)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(colors["border"], 1))
        p.drawPath(rect_path)
        p.restore()

        # 左侧容器的底与边框
        p.setBrush(colors["bg"])
        p.setPen(QPen(colors["border"], 1))
        p.drawPath(container)

        # 应用图标（状态环随后画在图标上层；DPR 无关居中绘制）
        icon = self._icon if not self._icon.isNull() else self._app_icon
        if not icon.isNull():
            # 无焦点/刚启动：内置图标铺满容器；其他状态：程序图标放大居中、四周留白
            side = (d - 2.0) if self._state == "none" else 0.71 * d
            dpr = self.devicePixelRatioF() or 1.0
            px = max(1, int(round(side * dpr)))
            pm = icon.pixmap(px, px)
            if not pm.isNull():
                # 图标自身也按容器同样的圆角度裁圆角，避免方形硬角
                ico_r = side * (corner / d)
                icon_path = QPainterPath()
                icon_path.addRoundedRect(
                    QRectF(cx - side / 2.0, cy - side / 2.0, side, side),
                    ico_r,
                    ico_r,
                )
                p.save()
                p.setClipPath(icon_path)
                p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                p.drawPixmap(
                    QRectF(cx - side / 2.0, cy - side / 2.0, side, side),
                    pm,
                    QRectF(pm.rect()),
                )
                p.restore()

        # 状态环（跟随容器圆角形状；画在图标上层，保持可见）
        ring = self._state_color()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ring, 3 * s))
        p.drawRoundedRect(
            QRectF(margin + 2 * s, margin + 2 * s, d - 4 * s, d - 4 * s),
            max(1.0, corner - 2 * s),
            max(1.0, corner - 2 * s),
        )

        # 文本三行：名称 / 本次焦点 / 本次运行
        name_font = QFont(self.font())
        name_font.setPointSizeF(max(7.0, 10.5 * s))
        name_font.setBold(True)
        sub_font = QFont(self.font())
        sub_font.setPointSizeF(max(6.5, 9.0 * s))

        name, focus_text, run_text = self._lines
        if not name:
            name = "无焦点"

        line_h = rh / 3.0
        fm_name = QFontMetrics(name_font)
        fm_sub = QFontMetrics(sub_font)
        name = fm_name.elidedText(name, Qt.ElideRight, int(text_w))

        p.setFont(name_font)
        p.setPen(colors["text"])
        p.drawText(QRectF(text_x, ry, text_w, line_h), Qt.AlignLeft | Qt.AlignVCenter, name)

        p.setFont(sub_font)
        p.setPen(colors["muted"])
        p.drawText(QRectF(text_x, ry + line_h, text_w, line_h),
                   Qt.AlignLeft | Qt.AlignVCenter, "本次焦点 " + focus_text)
        p.drawText(QRectF(text_x, ry + 2 * line_h, text_w, line_h),
                   Qt.AlignLeft | Qt.AlignVCenter, "本次运行 " + run_text)
        if self._actions_visible:
            self._paint_actions(p, colors)
        p.end()

    def _paint_actions(self, p: QPainter, colors):
        if not self._action_button_rects:
            self._action_button_rects = self._compute_action_rects()
        s = self._scale
        for key, _label, rect in self._action_button_rects:
            hovered = key == self._hovered_action
            if hovered:
                accent = self._accent_color()
                fill = QColor(accent)
                fill.setAlpha(55)
                pen = QPen(accent, max(1.0, 1.4 * s))
                icon_color = colors["text"]
            else:
                fill = QColor(colors["bg"])
                fill.setAlpha(255)
                pen = QPen(colors["border"], max(1.0, 1.1 * s))
                icon_color = colors["muted"]
            p.setBrush(fill)
            p.setPen(pen)
            p.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))

            icon_name = self._action_icon_name(key)
            if not icon_name:
                continue
            icon_px = max(10, int(round(rect.width() * 0.52)))
            pm = line_icon(icon_name, icon_color.name(), icon_px).pixmap(icon_px, icon_px)
            if pm.isNull():
                continue
            target = QRectF(
                rect.center().x() - icon_px / 2.0,
                rect.center().y() - icon_px / 2.0,
                icon_px,
                icon_px,
            )
            p.drawPixmap(target, pm, QRectF(pm.rect()))

    def _paint_collapsed(self, p: QPainter):
        """收起态：贴边薄梯形 + 指向屏幕内侧（与吸附相反）的箭头。"""
        colors = self._theme_colors()
        w = float(self.width())
        h = float(self.height())
        t, _ = self._collapse_metrics()
        slant = min(t, min(w, h))   # 斜边内收量
        edge = self._collapse_edge

        path = QPainterPath()
        if edge == "left":          # 长边在左（屏幕边），向右侧收窄
            path.moveTo(0, 0)
            path.lineTo(w, slant)
            path.lineTo(w, h - slant)
            path.lineTo(0, h)
        elif edge == "right":
            path.moveTo(w, 0)
            path.lineTo(0, slant)
            path.lineTo(0, h - slant)
            path.lineTo(w, h)
        elif edge == "top":
            path.moveTo(0, 0)
            path.lineTo(w, 0)
            path.lineTo(w - slant, h)
            path.lineTo(slant, h)
        else:                       # bottom
            path.moveTo(0, h)
            path.lineTo(w, h)
            path.lineTo(w - slant, 0)
            path.lineTo(slant, 0)
        path.closeSubpath()

        p.setBrush(colors["bg"])
        p.setPen(QPen(colors["border"], 1))
        p.drawPath(path)

        # 箭头（参考吸附反方向）
        cx, cy = w / 2.0, h / 2.0
        a = max(2.5, t * 0.38)
        d = self._arrow_dir()
        arrow = QPainterPath()
        if d == "right":
            arrow.moveTo(cx - a, cy - a)
            arrow.lineTo(cx + a, cy)
            arrow.lineTo(cx - a, cy + a)
        elif d == "left":
            arrow.moveTo(cx + a, cy - a)
            arrow.lineTo(cx - a, cy)
            arrow.lineTo(cx + a, cy + a)
        elif d == "down":
            arrow.moveTo(cx - a, cy - a)
            arrow.lineTo(cx + a, cy - a)
            arrow.lineTo(cx, cy + a)
        else:                       # up
            arrow.moveTo(cx - a, cy + a)
            arrow.lineTo(cx + a, cy + a)
            arrow.lineTo(cx, cy - a)
        arrow.closeSubpath()
        p.setBrush(colors["text"])
        p.setPen(Qt.NoPen)
        p.drawPath(arrow)

    # ---- 交互 ----
    def enterEvent(self, event):
        # 进入即展开（重入/误触发均为空操作，_expand 内部已判空）
        if (self._collapsed and self._enabled and not self._pick_mode
                and self._auto_collapse):
            self._expand()
            self._hover_expanded = True
            self._ensure_topmost()

    def _hover_update(self, pos: QPoint):
        """按全局光标位置维护悬停展开、动作圆钮与收起。

        不用 enter/leave：窗口缩放会触发系统鼠标跟踪重置而误发 leave，
        导致“收起→标签回到光标下→展开→leave”的无限抖动。轮询基于光标
        坐标，稳定且不依赖鼠标事件（点击穿透时同样有效）。
        """
        if not self._enabled or self._pick_mode or self._dragging or self._suppress_collapse:
            return
        if not self.isVisible():
            return
        inside = self.geometry().contains(pos)
        if inside:
            if self._collapsed and self._auto_collapse:
                self._expand()
                self._hover_expanded = True
            if self._actions_visible:
                self._update_hovered_action(pos)
            elif not self._collapsed and not self._menu_timer.isActive():
                self._menu_timer.start()
        else:
            self._menu_timer.stop()
            if self._actions_visible:
                self._hide_hover_actions()
            if self._auto_collapse and self._hover_expanded and not self._collapsed:
                self._collapse(self._collapse_edge)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._actions_visible:
                pos = event.position()
                key, _ = self._action_at(pos.x(), pos.y())
                if key:
                    self._action_pressed = True
                    self.action_requested.emit(key)
                    event.accept()
                    return
                self._menu_timer.stop()
                self._hide_hover_actions(restore_pos=False)
            self._dragging = True
            self._moved = False
            self._press_pos = event.position().toPoint()
            self._last_global = event.globalPosition().toPoint()
            event.accept()
        elif event.button() == Qt.RightButton:
            self._menu_timer.stop()
            self._hide_hover_actions()
            self._show_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event):
        if self._dragging and not self._locked:
            gp = event.globalPosition().toPoint()
            delta = gp - self._last_global
            if delta.x() or delta.y():
                self._moved = True
            self.move(self.pos() + delta)
            self._last_global = gp
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        if self._action_pressed:
            self._action_pressed = False
            event.accept()
            return
        was_drag = self._moved
        self._dragging = False
        if was_drag:
            edge = self._snap_to_edge() if self._snap else ""
            if edge and self._auto_collapse:
                self._persist_pos()      # 记录展开位姿，供展开时回位
                self._collapse(edge)
            else:
                self._hover_expanded = False   # 拖离边缘后不再因悬停离开而自动收起
                self._clamp_to_screen()
                self._persist_pos()
        else:
            self.activated.emit()
        event.accept()

    def _show_menu(self, global_pos):
        self._menu_timer.stop()
        self._hide_hover_actions()
        if self._collapsed:
            self._expand()
        menu = QMenu(self)
        act_open = menu.addAction("打开主窗口")
        menu.addSeparator()
        act_top = menu.addAction("总在最前")
        act_top.setCheckable(True)
        act_top.setChecked(self._always_on_top)
        act_through = menu.addAction("点击穿透")
        act_through.setCheckable(True)
        act_through.setChecked(self._click_through)
        act_lock = menu.addAction("锁定位置")
        act_lock.setCheckable(True)
        act_lock.setChecked(self._locked)
        act_auto = menu.addAction("吸附后自动收起")
        act_auto.setCheckable(True)
        act_auto.setChecked(self._auto_collapse)
        menu.addSeparator()
        act_settings = menu.addAction("悬浮窗设置...")
        act_hide = menu.addAction("隐藏悬浮窗")

        self._suppress_collapse = True
        try:
            chosen = menu.exec(global_pos)
        finally:
            self._suppress_collapse = False
        if chosen is None:
            return
        s = Settings()
        if chosen == act_open:
            self.activated.emit()
        elif chosen == act_top:
            s.set("floatWindowAlwaysOnTop", act_top.isChecked())
            self.apply_settings()
        elif chosen == act_through:
            s.set("floatWindowClickThrough", act_through.isChecked())
            self.apply_settings()
        elif chosen == act_lock:
            self._locked = act_lock.isChecked()
        elif chosen == act_auto:
            s.set("floatWindowAutoCollapse", act_auto.isChecked())
            self.apply_settings()
        elif chosen == act_settings:
            self.request_settings.emit()
        elif chosen == act_hide:
            s.set("floatWindowEnabled", False)
            self.set_enabled(False)

    # ---- 位置 ----
    def _screen_available(self):
        screen = QApplication.screenAt(self.frameGeometry().center()) or self.screen() or QApplication.primaryScreen()
        return screen.availableGeometry()

    def _restore_pos(self):
        pos = Settings().get("floatWindowPos")
        if isinstance(pos, dict) and "x" in pos and "y" in pos:
            self.move(int(pos["x"]), int(pos["y"]))
        else:
            r = self._screen_available()
            self.move(r.right() - self.width() - 12, r.bottom() - self.height() - 12)
        self._clamp_to_screen()

    def _persist_pos(self):
        Settings().set("floatWindowPos", {"x": self.x(), "y": self.y()})

    def _clamp_to_screen(self):
        r = self._screen_available()
        x = min(max(self.x(), r.left()), r.right() - self.width() + 1)
        y = min(max(self.y(), r.top()), r.bottom() - self.height() + 1)
        self.move(x, y)

    def _snap_to_edge(self) -> str:
        r = self._screen_available()
        th = 24
        x, y = self.x(), self.y()
        w, h = self.width(), self.height()
        dist = {
            "left": x - r.left(),
            "right": r.right() - (x + w),
            "top": y - r.top(),
            "bottom": r.bottom() - (y + h),
        }
        cand = {e: d for e, d in dist.items() if d <= th}
        if not cand:
            return ""
        # 角落同时命中时取更近的边；平局优先左右（窗口为横向）
        order = {"left": 0, "right": 1, "top": 2, "bottom": 3}
        edge = min(cand, key=lambda e: (cand[e], order[e]))
        if edge == "left":
            x = r.left()
        elif edge == "right":
            x = r.right() - w + 1
        elif edge == "top":
            y = r.top()
        else:
            y = r.bottom() - h + 1
        self.move(x, y)
        return edge

    # ---- 可见性（全屏自动隐藏） ----
    def _update_visibility(self):
        if not self._enabled or self._pick_mode:
            return
        if self._hide_on_fullscreen and self._foreground_is_fullscreen():
            if self.isVisible():
                self.hide()
        else:
            if not self.isVisible():
                self.show()

    def _foreground_is_fullscreen(self) -> bool:
        try:
            import win32api
            import win32con
            import win32gui

            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return False
            if hwnd == int(self.winId()):
                return False
            cls = win32gui.GetClassName(hwnd)
            if cls in ("Progman", "WorkerW", "Shell_TrayWnd",
                       "Windows.UI.Core.CoreWindow", "ApplicationFrameWindow"):
                return False
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            info = win32api.GetMonitorInfo(monitor)
            ml, mt, mr, mb = info["Monitor"]
            fullscreen = (
                left <= ml + 1
                and top <= mt + 1
                and right >= mr - 1
                and bottom >= mb - 1
            )
            if not fullscreen:
                return False
            # 若屏幕上还有“非本窗的全屏置顶窗口”（Magpie/LS 等缩放器输出），
            # 说明当前环境可被覆盖显示，则不隐藏，改为在最上层显示。
            self_hwnd = int(self.winId())
            found = [False]

            def _visit(h, _):
                if h == self_hwnd:
                    return True
                if is_foreign_fullscreen_topmost(int(h), self_hwnd):
                    found[0] = True
                    return False
                return True

            win32gui.EnumWindows(_visit, None)
            return not found[0]
        except Exception:
            return False
