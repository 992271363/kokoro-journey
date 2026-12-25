import datetime
import time
import os
import sys
import psutil
import win32gui
import win32con
import win32process
from typing import Optional
from PySide6.QtCore import Qt, QTimer, QSize, QObject, QEvent, Signal, QByteArray, QPoint, QMimeData, QThread
from PySide6.QtGui import QAction, QKeySequence, QIcon, QImage, QColor, QPainter, QPixmap, QDrag, QCursor, QPolygon
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QDialog, QPushButton, QLabel,
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QSystemTrayIcon,
    QMenu, QStyle, QToolBar, QSizePolicy, QLineEdit, QButtonGroup,
    QGraphicsDropShadowEffect, QInputDialog, QColorDialog, QMessageBox,
    QWidgetAction, QStackedWidget, QToolButton
)

from db.repository import AppRepository
from ui.table import AppTableManager
from core.controller import MonitorController
from core.hotkey import DEFAULT_CAPTURE_HOTKEY, GlobalHotkey
from core.sync_controller import SyncController
from util.config import Settings
from ui.settings import CloseAskDialog, SettingsDialog, ZoomDialog
from ui.transfer import DataTransferDialog
from ui.widgets import StyledSizeGrip, ChineseMenuLineEdit
from ui.picker import PickOverlay, PickButton
from ui.float_window import FloatWindow
from ui.shell import Sidebar, TopBar
from ui.tokens import palette_for
from ui.theme import apply_theme, is_dark_theme, resolve_ui_style
from ui import table_columns as tc
from util.search import make_search_keywords, matches_search_keywords
from util.shutdown import wait_for_thread
from util import le
from version import VERSION

def _spacer(w):
    s = QWidget()
    s.setFixedWidth(w)
    return s

class _NoContextToolBar(QToolBar):
    def contextMenuEvent(self, event):
        pass


class ToolbarSearchEdit(ChineseMenuLineEdit):
    """主窗口工具栏搜索框：右键菜单中文化。"""


class GroupChipButton(QPushButton):
    """分组按钮：支持拖动排序（仅分组按钮启用，固定按钮不启用）。"""

    _MIME = "application/x-kokoro-group-id"

    def __init__(self, text, group_id, draggable, window, color=None):
        super().__init__(text)
        self._group_id = group_id
        self._win = window
        self._drag_start = None
        self.setCheckable(True)
        self.setFixedHeight(30)
        self.setProperty("group_btn", True)
        self.setProperty("group_chip", True)
        self.setProperty("group_id", group_id)
        self.setAcceptDrops(draggable)
        self._draggable = draggable
        self.set_color(color)

    def mousePressEvent(self, event):
        if self._draggable and event.button() == Qt.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._draggable and self._drag_start is not None
                and event.buttons() & Qt.LeftButton
                and (event.position().toPoint() - self._drag_start).manhattanLength()
                >= QApplication.startDragDistance()):
            self._start_drag()
            self._drag_start = None
            return
        super().mouseMoveEvent(event)

    def _start_drag(self):
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self._MIME, str(self._group_id).encode())
        drag.setMimeData(mime)
        pix = self.grab()
        drag.setPixmap(pix)
        drag.setHotSpot(self._drag_start)
        drag.exec(Qt.MoveAction)

    def dragEnterEvent(self, event):
        if event.source() is not self and isinstance(event.source(), GroupChipButton):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        src = event.source()
        if not isinstance(src, GroupChipButton) or src is self:
            return
        self._win._move_group_button(src, self)
        event.acceptProposedAction()

    def set_color(self, color: str):
        self._group_color = color
        if color:
            pix = self._make_dot_icon(color)
            self.setIcon(QIcon(pix))
            self.setIconSize(QSize(12, 12))
        else:
            self.setIcon(QIcon())


    def _make_dot_icon(self, color):
        size = 12
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(1, 1, size - 2, size - 2)
        painter.end()
        return pix

from ui.dialogs import AppDetailDialog, ClosingDialog, AddAppDialog
from ui.login import LoginDialog
from ui.stats import StatsDialog
from ui.analysis import AnalysisDialog
from ui.ai_review import AiReviewDialog
from core.monitor import (
    retry_failed_sessions,
    get_failed_queue_count,
    get_dead_letter_count,
    restore_dead_letter_sessions,
)


def _themed_icon(svg_path, color):
    with open(svg_path, "r", encoding="utf-8") as f:
        svg = f.read()
    svg = svg.replace("currentColor", color)
    data = QByteArray(svg.encode("utf-8"))
    image = QImage()
    if image.loadFromData(data, "SVG"):
        return QIcon(QPixmap.fromImage(image))
    return QIcon()


def _toolbar_qss(is_dark: bool = False) -> str:
    """工具栏统一样式（单一来源，避免初始化与主题刷新两处重复漂移）。"""
    if is_dark:
        ext_bg, ext_hover, ext_border = (
            "rgba(148, 163, 184, 0.14)",
            "rgba(148, 163, 184, 0.28)",
            "rgba(148, 163, 184, 0.35)",
        )
    else:
        ext_bg, ext_hover, ext_border = (
            "rgba(15, 23, 42, 0.06)",
            "rgba(15, 23, 42, 0.12)",
            "rgba(15, 23, 42, 0.15)",
        )
    return f"""
        QToolBar QToolButton {{
            min-height: 48px;
            max-height: 48px;
            padding: 0 6px;
            margin: 0;
        }}

        QToolBar QPushButton {{
            min-height: 48px;
            max-height: 48px;
            padding: 0 8px;
            margin: 0;
        }}

        QToolBar QPushButton[group_btn="true"] {{
            min-height: 30px;
            max-height: 30px;
            padding: 4px 6px;
        }}

        QToolBar QLineEdit {{
            min-height: 48px;
            max-height: 48px;
            padding: 0 6px;
            margin: 0;
        }}

        QToolBar QLabel {{
            min-height: 48px;
            max-height: 48px;
            padding: 0 2px;
            margin: 0;
        }}

        QToolBarExtension {{
            min-width: 30px;
            max-width: 30px;
            min-height: 48px;
            max-height: 48px;
            padding: 0;
            margin: 0;
            background: {ext_bg};
            border: 1px solid {ext_border};
            border-radius: 6px;
        }}

        QToolBarExtension:hover {{
            background: {ext_hover};
        }}
    """


class PickRightClickBlocker(QObject):
    right_cancel_requested = Signal()

    def eventFilter(self, obj, event):
        if event.type() in (
            QEvent.MouseButtonPress,
            QEvent.MouseButtonRelease,
            QEvent.MouseButtonDblClick,
        ):
            if event.button() == Qt.RightButton:
                self.right_cancel_requested.emit()
                event.accept()
                return True

        if event.type() == QEvent.ContextMenu:
            self.right_cancel_requested.emit()
            event.accept()
            return True

        return False


class Mywindow(QMainWindow):

    def __init__(self):
        super().__init__()

        # ---- UI 初始化 ----
        self.setWindowTitle("Kokoro Journey")
        self.resize(1200, 675)
        self.setMinimumSize(800, 600)
        self._spacers = []

        if getattr(sys, 'frozen', False):
            self._base = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
        else:
            self._base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        base = self._base
        self._app_icon = QIcon(os.path.join(base, "icons", "icon.ico"))
        self._idle_icon = QIcon(os.path.join(base, "icons", "tray_idle.ico"))
        self.setWindowIcon(self._app_icon)

        self._settings = Settings()
        self._current_group_id = None
        self._spacers = []
        self._is_closing = False
        self._overlay = None
        self._global_hotkey = None
        self._capture_dialog = None
        self._latest_monitor_status = {}
        self._ui_style = resolve_ui_style()
        self._ui_actions = []
        self._create_actions()
        self._build_account_menu()
        self._build_ui()

        # ---- 状态 ----
        self.token = None
        self.username = None
        from core.token_manager import TokenManager
        from core import save_sync as _save_sync
        self._token_manager = TokenManager(
            on_auth_expired=self._on_sync_auth_expired,
            remember_provider=lambda: bool(
                self._settings.get("rememberPassword", False)
                or self._settings.get("autoLogin", False)),
            on_tokens_updated=lambda access: setattr(self, "token", access),
        )
        _save_sync.TOKEN_REFRESHER = self._token_manager.handle_401
        _save_sync.TOKEN_PROVIDER = self._token_manager.get_access_token
        self._right_click_blocker = PickRightClickBlocker(self)
        self._right_click_blocker.right_cancel_requested.connect(
            self._request_pick_cancel_by_right
        )

        # ---- 组装子模块 ----
        self._setup_table_manager()
        # Ctrl+滚轮 缩放：焦点在主窗口内任意控件上都生效，弹窗打开时不触发
        self._zoom_wheel_accum = 0
        QApplication.instance().installEventFilter(self)

        self.monitor_controller = MonitorController(self)
        self.monitor_controller.status_updated.connect(self._on_monitor_status)
        self.monitor_controller.status_updated.connect(self.table_manager.update_status)
        self.monitor_controller.session_finished.connect(self._on_session_finished)
        self.monitor_controller.session_save_failed.connect(self._on_session_save_failed)
        self.monitor_controller.user_went_idle.connect(self._on_user_went_idle)
        self.monitor_controller.user_came_back.connect(self._on_user_came_back)

        self.sync_controller = SyncController(
            token_provider=self._token_manager.get_access_token,
            username_provider=lambda: self.username,
            parent=self,
            token_manager=self._token_manager,
        )
        self.sync_controller.status_updated.connect(self.update_status_bar)
        self.sync_controller.auth_expired.connect(self._on_sync_auth_expired)

        # 失败会话重试定时器（每 30 秒检查一次）
        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(30_000)
        self._retry_timer.timeout.connect(self._retry_failed_sessions)
        self._retry_timer.start()

        # 搜索框防抖：连续输入时只在停顿后过滤一次，避免每按一键扫描全表。
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._apply_table_search)

        # ---- 系统托盘 ----
        self._setup_tray_icon()
        self._setup_float_window()
        self._setup_global_hotkey()

        # ---- 运行统计 ----
        self._app_start_time = datetime.datetime.now()

        # ---- 启动 ----
        self.statusBar().setSizeGripEnabled(False)
        version_label = QLabel(VERSION)
        version_label.setProperty("role", "muted")
        version_label.setStyleSheet("font-size: 11px; color: #cbd5e1;")
        self._version_label = version_label
        self.statusBar().addPermanentWidget(version_label)
        self._size_grip = StyledSizeGrip(self.statusBar())
        self.statusBar().addPermanentWidget(self._size_grip)
        self._update_version_label_margin()
        self._refresh_toolbar_icons()
        self.statusBar().showMessage("系统就绪，正在初始化...", 3000)

        self._refresh_table()
        # 表头/列/缩放/主题全部初始化后再首次显示窗口。
        # 最大化/全屏启动时若提前 show，自定义表头会在窗口已可见后挂载，
        # 导致表头高度未重算而整行不可见，直到切主题触发重绘。
        self._restore_window_state()
        self.monitor_controller.start(AppRepository.get_watched_apps_info())
        self.sync_controller.start()
        QTimer.singleShot(0, self._try_auto_login)

        # 读取监控开关状态
        if not self._settings.get("monitorEnabled", True):
            self.monitor_controller.pause()
            self._set_monitor_visual(True)
            self.statusBar().showMessage("监控已暂停")

    def _create_actions(self):
        def add(name, text, slot, shortcut=None):
            action = QAction(text, self)
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(slot)
            self.addAction(action)
            setattr(self, name, action)
            self._ui_actions.append(action)
            return action

        add("act_add_app", "添加监控应用…", self.open_add_app_dialog, "Ctrl+N")
        add("act_pick_window", "拾取窗口", self.start_pick_window)
        add("act_stats", "统计", self.open_stats, "Ctrl+T")
        add("act_analysis", "分析", self.open_analysis, "Ctrl+Shift+T")
        add("act_timeline", "时间线", self.open_timeline)
        add("act_ai", "AI 评价", self.open_ai_review)
        add("act_groups", "分组管理…", self._open_group_dialog)
        add("act_zoom_dialog", "调整缩放…", lambda: ZoomDialog(self, self).exec())
        add("act_zoom_in", "放大列表（Ctrl + =）", lambda: self._change_table_zoom(1))
        add("act_zoom_out", "缩小列表（Ctrl + -）", lambda: self._change_table_zoom(-1))
        add("act_zoom_reset", "重置缩放（Ctrl + 0）", self._reset_table_zoom)
        add("act_monitor_toggle", "暂停·恢复监控", self._toggle_monitor)
        add("act_settings", "设置…", self.open_settings_dialog)
        add("act_cloud", "云存档…", self.open_personal_center)
        add("act_transfer", "数据转移…", lambda: DataTransferDialog(self).exec())
        add("act_clear_failed", "清除失败队列", self._on_clear_failed_queue)
        add("act_restore_dead", "恢复死信会话", self._on_restore_dead_letters)
        add("act_about", "关于", self._show_about)
        add("act_exit", "退出", self.close, "Ctrl+Q")

    def _build_account_menu(self):
        self._account_menu = QMenu(self)
        self.act_cloud_save = self._account_menu.addAction("云存档…")
        self.act_cloud_save.triggered.connect(self.open_personal_center)
        self.act_user_center = self._account_menu.addAction("用户中心…")
        self.act_user_center.setEnabled(False)
        self.act_user_center.setToolTip("即将推出")
        self._account_menu.addSeparator()
        self.act_logout = self._account_menu.addAction("退出登录")
        self.act_logout.triggered.connect(self._logout)

    def _build_ui(self):
        old = self.centralWidget()
        if old is not None:
            self.takeCentralWidget()
            old.deleteLater()
        for toolbar in self.findChildren(QToolBar):
            self.removeToolBar(toolbar)
            toolbar.deleteLater()
        self._spacers.clear()
        self.menuBar().clear()

        for name in (
            "sidebar", "topbar", "_pages", "_apps_page", "_filter_bar",
            "_table_container", "tableWidget", "_empty_page", "_empty_icon",
            "_empty_title", "_empty_hint", "_empty_add_btn", "_table_stack",
            "_toolbar", "_stats_page", "_analysis_page", "_timeline_page", "_more_menu",
            "_table_shadow", "_group_btn_container", "_group_btn_layout",
            "group_buttons", "_btn_group_all", "_btn_group_overflow",
            "_btn_manage", "_hidden_group_buttons", "search_edit",
            "pushButton_procs", "btn_crosshair", "btn_monitor_toggle",
            "account_button", "settings_button", "btn_stats", "btn_analysis",
            "btn_timeline", "btn_ai",
        ):
            if hasattr(self, name):
                obj = getattr(self, name)
                if name in ("_more_menu", "_table_shadow", "group_buttons"):
                    obj.deleteLater()
                delattr(self, name)

        if self._ui_style == "classic":
            self._build_classic_ui()
        else:
            self._build_modern_ui()

    def _setup_table_manager(self):
        self.table_manager = AppTableManager(self.tableWidget, self, self._settings)
        self.table_manager.detail_requested.connect(self._on_detail_requested)
        self.table_manager.launch_requested.connect(self._on_launch_requested)
        self.table_manager.watch_toggled_requested.connect(self._on_watch_toggled)
        self.table_manager.hard_delete_requested.connect(self._on_hard_delete_requested)
        self.table_manager.table_width_hint.connect(self._adjust_window_width)
        self.table_manager.columns_changed.connect(self._apply_table_search)
        self._apply_table_zoom_from_settings()

    def _build_table_content(self, margins):
        container = QWidget()
        container.setObjectName("content_well")
        table_layout = QVBoxLayout(container)
        table_layout.setContentsMargins(*margins)
        table_layout.setSpacing(0)

        self.tableWidget = QTableWidget()

        self._empty_page = QWidget()
        empty_layout = QVBoxLayout(self._empty_page)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_layout.setSpacing(12)
        empty_layout.addStretch(1)
        self._empty_icon = QLabel()
        self._empty_icon.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self._empty_icon)
        self._empty_title = QLabel()
        self._empty_title.setAlignment(Qt.AlignCenter)
        self._empty_title.setProperty("role", "title")
        empty_layout.addWidget(self._empty_title)
        self._empty_hint = QLabel()
        self._empty_hint.setAlignment(Qt.AlignCenter)
        self._empty_hint.setWordWrap(True)
        self._empty_hint.setProperty("role", "desc")
        empty_layout.addWidget(self._empty_hint)
        self._empty_add_btn = QPushButton("添加进程")
        self._empty_add_btn.setCursor(Qt.PointingHandCursor)
        self._empty_add_btn.setFixedWidth(120)
        self._empty_add_btn.clicked.connect(self.open_add_app_dialog)
        empty_layout.addWidget(self._empty_add_btn, alignment=Qt.AlignHCenter)
        empty_layout.addStretch(1)

        self._table_stack = QStackedWidget()
        self._table_stack.addWidget(self.tableWidget)
        self._table_stack.addWidget(self._empty_page)
        table_layout.addWidget(self._table_stack, stretch=1)
        self._table_container = container
        return container

    def _build_modern_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.sidebar = Sidebar(self._app_icon, self)
        root_layout.addWidget(self.sidebar)

        right = QWidget(self)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.topbar = TopBar(right)
        right_layout.addWidget(self.topbar)

        self._pages = QStackedWidget(right)
        right_layout.addWidget(self._pages, 1)
        root_layout.addWidget(right, 1)

        self.search_edit = self.topbar.search_edit
        self.pushButton_procs = self.topbar.add_button
        self.btn_crosshair = self.topbar.pick_button
        self.btn_monitor_toggle = self.sidebar.monitor_button
        self.account_button = self.sidebar.account_button
        self.settings_button = self.sidebar.settings_button
        self.btn_stats = self.sidebar.nav_stats
        self.btn_analysis = self.sidebar.nav_analysis

        self._apps_page = QWidget(self._pages)
        apps_layout = QVBoxLayout(self._apps_page)
        apps_layout.setContentsMargins(24, 16, 24, 24)
        apps_layout.setSpacing(10)

        self._filter_bar = QWidget(self._apps_page)
        self._filter_bar.setObjectName("filterBar")
        filter_layout = QHBoxLayout(self._filter_bar)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        filter_layout.setSpacing(6)

        self.group_buttons = QButtonGroup(self)
        self.group_buttons.setExclusive(True)
        self._group_btn_container = QWidget(self._filter_bar)
        self._group_btn_layout = QHBoxLayout(self._group_btn_container)
        self._group_btn_layout.setContentsMargins(0, 0, 0, 0)
        self._group_btn_layout.setSpacing(6)
        self._group_btn_container.setContextMenuPolicy(Qt.CustomContextMenu)
        self._group_btn_container.customContextMenuRequested.connect(self._on_group_context_menu)
        filter_layout.addWidget(self._group_btn_container)
        filter_layout.addStretch(1)
        apps_layout.addWidget(self._filter_bar)
        self._rebuild_group_buttons()
        self.group_buttons.buttonClicked.connect(self._on_group_changed)

        self._table_container = self._build_table_content((0, 0, 0, 0))
        apps_layout.addWidget(self._table_container, stretch=1)
        self._pages.addWidget(self._apps_page)

        self._stats_page = None
        self._analysis_page = None
        self._timeline_page = None

        self._more_menu = QMenu(self)
        self._build_more_menu(self._more_menu)
        self.topbar.set_menu(self._more_menu)

        self.sidebar.page_selected.connect(self._on_nav_page)
        self.sidebar.account_requested.connect(self._on_account_clicked)
        self.sidebar.settings_requested.connect(self.open_settings_dialog)
        self.sidebar.monitor_toggled.connect(self._toggle_monitor)

        self.pushButton_procs.clicked.connect(self.open_add_app_dialog)
        self.btn_crosshair.pick_requested.connect(self.start_pick_window)
        self.btn_crosshair.right_clicked.connect(self._show_pick_button_menu)
        self.search_edit.textChanged.connect(self._on_search_text_changed)
        self.menuBar().setVisible(False)

    def _build_classic_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        toolbar = _NoContextToolBar()
        self._toolbar = toolbar
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(27, 27))
        toolbar.setToolButtonStyle(Qt.ToolButtonTextOnly)
        toolbar.layout().setSpacing(1)
        toolbar.setStyleSheet(_toolbar_qss(self._is_dark_theme()))
        toolbar.setMinimumHeight(64)
        toolbar.layout().setAlignment(Qt.AlignVCenter)

        self.btn_monitor_toggle = QPushButton("暂停监控")
        self.btn_monitor_toggle.setToolTip("暂停/恢复全局监控")
        self.btn_monitor_toggle.setFixedHeight(48)
        self.btn_monitor_toggle.clicked.connect(self._toggle_monitor)
        toolbar.addWidget(self.btn_monitor_toggle)
        toolbar.addWidget(self._add_spacer(3))

        self.pushButton_procs = QPushButton("添加进程")
        self.pushButton_procs.setToolTip("从本地选择一个程序添加到监控列表")
        self.pushButton_procs.setFixedHeight(48)
        self.pushButton_procs.clicked.connect(self.open_add_app_dialog)
        toolbar.addWidget(self.pushButton_procs)
        toolbar.addWidget(self._add_spacer(3))

        self.btn_crosshair = PickButton("拾取窗口")
        self.btn_crosshair.setToolTip("按住后拖动到目标窗口上松开，自动添加监控")
        self.btn_crosshair.setProperty("crosshair", True)
        self.btn_crosshair.setFixedHeight(48)
        self.btn_crosshair.pick_requested.connect(self.start_pick_window)
        self.btn_crosshair.right_clicked.connect(self._show_pick_button_menu)
        toolbar.addWidget(self.btn_crosshair)
        toolbar.addSeparator()

        self.group_buttons = QButtonGroup(self)
        self.group_buttons.setExclusive(True)
        self._group_btn_container = QWidget()
        self._group_btn_layout = QHBoxLayout(self._group_btn_container)
        self._group_btn_layout.setContentsMargins(0, 0, 0, 0)
        self._group_btn_layout.setSpacing(2)
        self._group_btn_container.setContextMenuPolicy(Qt.CustomContextMenu)
        self._group_btn_container.customContextMenuRequested.connect(self._on_group_context_menu)
        toolbar.addWidget(self._group_btn_container)
        toolbar.addWidget(self._add_spacer(3))
        self._rebuild_group_buttons()
        self.group_buttons.buttonClicked.connect(self._on_group_changed)

        self.search_edit = ToolbarSearchEdit()
        self.search_edit.setPlaceholderText("搜索名称...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(60)
        self.search_edit.setFixedHeight(48)
        self.search_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search_edit.setToolTip("按应用名称或路径搜索，支持多个关键词")
        self.search_edit.setProperty("search", True)
        self.search_edit.textChanged.connect(self._on_search_text_changed)
        toolbar.addWidget(self.search_edit)
        toolbar.addWidget(self._add_spacer(3))

        self.btn_stats = QPushButton("统计")
        self.btn_stats.setToolTip("查看应用使用时长统计")
        self.btn_stats.setFixedHeight(48)
        self.btn_stats.clicked.connect(self.open_stats)
        toolbar.addWidget(self.btn_stats)
        toolbar.addWidget(self._add_spacer(3))

        self.btn_analysis = QPushButton("分析")
        self.btn_analysis.setToolTip("时段分布 / 热力图 / 画像 / 对比")
        self.btn_analysis.setFixedHeight(48)
        self.btn_analysis.clicked.connect(self.open_analysis)
        toolbar.addWidget(self.btn_analysis)
        toolbar.addWidget(self._add_spacer(3))

        self.btn_timeline = QPushButton("时间线")
        self.btn_timeline.setToolTip("记录时间节点、区间与专注过程")
        self.btn_timeline.setFixedHeight(48)
        self.btn_timeline.clicked.connect(self.open_timeline)
        toolbar.addWidget(self.btn_timeline)
        toolbar.addWidget(self._add_spacer(3))

        self.btn_ai = QPushButton("AI 评价")
        self.btn_ai.setToolTip("让 AI 点评你的使用习惯与常用软件")
        self.btn_ai.setFixedHeight(48)
        self.btn_ai.clicked.connect(self.open_ai_review)
        toolbar.addWidget(self.btn_ai)
        toolbar.addWidget(self._add_spacer(3))

        self.account_button = QPushButton("登录")
        self.account_button.setObjectName("account_button")
        self.account_button.setFixedHeight(48)
        self.account_button.setCursor(Qt.PointingHandCursor)
        self.account_button.setToolTip("账号与云存档")
        self.account_button.setProperty("logged", False)
        self.account_button.clicked.connect(self._on_account_clicked)
        toolbar.addWidget(self.account_button)
        toolbar.addWidget(self._add_spacer(3))

        self.settings_button = QPushButton()
        self.settings_button.setToolTip("设置")
        self.settings_button.setProperty("settings", True)
        self.settings_button.setFixedSize(48, 48)
        self.settings_button.setIconSize(QSize(27, 27))
        self.settings_button.clicked.connect(self.open_settings_dialog)
        toolbar.addWidget(self.settings_button)

        self._build_menubar()
        self.addToolBar(toolbar)

        self._table_container = self._build_table_content((16, 12, 16, 18))
        main_layout.addWidget(self._table_container, stretch=1)

        self._stats_page = None
        self._analysis_page = None
        self._timeline_page = None
        self.menuBar().setVisible(True)
        QTimer.singleShot(0, self._schedule_toolbar_relayout)

    def _build_menubar(self):
        mb = self.menuBar()
        mb.clear()
        fm = mb.addMenu("文件")
        fm.addAction(self.act_add_app)
        fm.addAction(self.act_pick_window)
        fm.addSeparator()
        fm.addAction(self.act_exit)

        vm = mb.addMenu("视图")
        vm.addAction(self.act_stats)
        vm.addAction(self.act_analysis)
        vm.addAction(self.act_timeline)
        vm.addAction(self.act_ai)
        vm.addAction(self.act_groups)
        vm.addAction(self.act_zoom_dialog)
        vm.addAction(self.act_zoom_in)
        vm.addAction(self.act_zoom_out)
        vm.addAction(self.act_zoom_reset)

        tm = mb.addMenu("工具")
        tm.addAction(self.act_monitor_toggle)
        tm.addSeparator()
        tm.addAction(self.act_settings)
        tm.addAction(self.act_cloud)
        tm.addAction(self.act_transfer)
        tm.addAction(self.act_clear_failed)

        hm = mb.addMenu("帮助")
        hm.addAction(self.act_about)

    def _on_search_text_changed(self, _text):
        timer = getattr(self, "_search_timer", None)
        if timer is not None:
            timer.start()

    def _add_spacer(self, width):
        s = QWidget()
        s.setFixedWidth(width)
        self._spacers.append(s)
        return s

    def _adjust_toolbar_layout(self):
        if self.is_classic_ui() and hasattr(self, "_toolbar"):
            available_width = self.width()
            if available_width >= 1100:
                spacer_width = 3
            elif available_width >= 950:
                spacer_width = 2
            elif available_width >= 820:
                spacer_width = 1
            else:
                spacer_width = 0
            for spacer in self._spacers:
                spacer.setFixedWidth(spacer_width)
            for name in ("pushButton_procs", "btn_stats", "btn_analysis", "btn_ai"):
                widget = getattr(self, name, None)
                if widget is not None:
                    widget.setVisible(True)
        if hasattr(self, "_filter_bar") or self.is_classic_ui():
            self._layout_group_buttons()

    def is_classic_ui(self) -> bool:
        return getattr(self, "_ui_style", "modern") == "classic"

    def _is_dark_theme(self) -> bool:
        return is_dark_theme()

    @staticmethod
    def _make_arrow_icon(color: str) -> QIcon:
        pixmap = QPixmap(12, 16)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawPolygon(QPolygon([QPoint(2, 4), QPoint(10, 4), QPoint(6, 10)]))
        painter.end()
        return QIcon(pixmap)

    def _style_toolbar_extension(self) -> None:
        toolbar = getattr(self, "_toolbar", None)
        if toolbar is None:
            return
        arrow_color = "#e2e8f0" if self._is_dark_theme() else "#94a3b8"
        icon = self._make_arrow_icon(arrow_color)
        for widget in toolbar.findChildren(QToolButton):
            if "Extension" not in widget.metaObject().className():
                continue
            widget.setArrowType(Qt.NoArrow)
            widget.setToolButtonStyle(Qt.ToolButtonIconOnly)
            widget.setIcon(icon)
            widget.setToolTip("更多")
            widget.setCursor(Qt.PointingHandCursor)

    def _relayout_toolbar(self) -> None:
        if self.is_classic_ui() and hasattr(self, "_toolbar"):
            self._adjust_toolbar_layout()
            self._layout_group_buttons()
            try:
                self._toolbar.layout().activate()
                self._toolbar.updateGeometry()
            except Exception:
                pass
            self._style_toolbar_extension()
            return
        self._layout_group_buttons()
        if hasattr(self, "_filter_bar"):
            self._filter_bar.updateGeometry()

    def _deferred_relayout(self) -> None:
        self._toolbar_relayout_pending = False
        self._relayout_toolbar()

    def _schedule_toolbar_relayout(self) -> None:
        """合并多次 resize，在 Qt 自身布局之后再做一次，避免溢出时序竞争。"""
        if getattr(self, "_toolbar_relayout_pending", False):
            return
        self._toolbar_relayout_pending = True
        QTimer.singleShot(0, self._deferred_relayout)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adjust_toolbar_layout()
        self._layout_group_buttons()
        self._schedule_toolbar_relayout()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self._update_version_label_margin()

    def _update_version_label_margin(self):
        """尺寸手柄最大化/全屏时自动隐藏，此时给版本号右侧留白，避免贴边。"""
        label = getattr(self, "_version_label", None)
        if label is None:
            return
        if self.isMaximized() or self.isFullScreen():
            label.setContentsMargins(0, 0, 8, 0)
        else:
            label.setContentsMargins(0, 0, 0, 0)

    def _set_monitor_visual(self, paused: bool):
        if hasattr(self, "sidebar"):
            self.sidebar.set_monitor_paused(paused)
        else:
            self.btn_monitor_toggle.setText("恢复监控" if paused else "暂停监控")
        self.btn_monitor_toggle.setProperty("paused", paused)
        if not hasattr(self, "sidebar"):
            self.btn_monitor_toggle.setStyle(self.btn_monitor_toggle.style())

    def _toggle_monitor(self):
        if self.monitor_controller.is_paused:
            self.monitor_controller.resume()
            self._set_monitor_visual(False)
            self._settings.set("monitorEnabled", True)
            self.table_manager.cancel_sort_preserve()
            self.statusBar().showMessage("监控已恢复", 3000)
            if getattr(self, "float_window", None) is not None:
                self.float_window.on_paused(False)
        else:
            self.monitor_controller.pause()
            self._set_monitor_visual(True)
            self._settings.set("monitorEnabled", False)
            self.statusBar().showMessage("监控已暂停")
            if getattr(self, "float_window", None) is not None:
                self.float_window.on_paused(True)

    def _setup_tray_icon(self):
        self._tray_icon = QSystemTrayIcon(self._app_icon, self)

        # 传 parent 并持有引用：QSystemTrayIcon.setContextMenu 不接管所有权，
        # 局部变量被 GC 后菜单会失效（右键无反应/空白）。
        if getattr(self, "_tray_menu", None) is not None:
            self._tray_menu.deleteLater()
        self._tray_menu = QMenu(self)
        tray_menu = self._tray_menu
        action_show = tray_menu.addAction("显示主窗口")
        tray_menu.addSeparator()
        self._action_float = tray_menu.addAction("悬浮窗")
        self._action_float.setCheckable(True)
        self._action_float.setChecked(bool(self._settings.get("floatWindowEnabled", True)))
        self._action_float.toggled.connect(self._on_tray_toggle_float)
        tray_menu.addSeparator()
        action_settings = tray_menu.addAction("设置...")
        tray_menu.addSeparator()
        action_exit = tray_menu.addAction("退出")

        action_show.triggered.connect(self._tray_show_window)
        action_settings.triggered.connect(self.open_settings_dialog)
        action_exit.triggered.connect(self._tray_exit_app)

        self._tray_icon.setContextMenu(tray_menu)
        self._tray_icon.activated.connect(self._on_tray_activated)
        if self._settings.get("showTrayIcon", True):
            self._tray_icon.show()

    def _on_tray_toggle_float(self, checked: bool):
        self._settings.set("floatWindowEnabled", checked)
        self.apply_float_window_settings()

    # ---- 悬浮窗 ----
    def _setup_float_window(self):
        self.float_window = FloatWindow(None, self._app_icon)
        self.float_window.set_app_name_provider(self._float_app_name)
        self.float_window.activated.connect(self._tray_show_window)
        self.float_window.request_settings.connect(self.open_settings_dialog)
        self.float_window.action_requested.connect(self._on_float_action)

        self.monitor_controller.status_updated.connect(self.float_window.on_status)
        self.monitor_controller.user_went_idle.connect(lambda: self.float_window.on_idle(True))
        self.monitor_controller.user_came_back.connect(lambda: self.float_window.on_idle(False))

        if not self._settings.get("monitorEnabled", True):
            self.float_window.on_paused(True)
        self.apply_float_window_settings()

    def _on_float_action(self, key: str):
        fw = getattr(self, "float_window", None)
        if key == "pause":
            self._toggle_monitor()
        elif key == "sync":
            if not self.token:
                if fw is not None:
                    fw.dismiss_actions()
                self.open_login_dialog()
                return
            self.run_immediate_sync()
        elif key == "record":
            if fw is not None:
                fw.dismiss_actions()
            self._open_quick_capture()
        elif key == "stats":
            if fw is not None:
                fw.dismiss_actions()
            self._tray_show_window()
            self.open_stats()
        elif key == "settings":
            if fw is not None:
                fw.dismiss_actions()
            self.open_settings_dialog()

    def _setup_global_hotkey(self):
        if os.environ.get("KOKORO_DISABLE_GLOBAL_HOTKEY") == "1":
            return
        try:
            self._global_hotkey = GlobalHotkey(
                QApplication.instance(),
                DEFAULT_CAPTURE_HOTKEY,
                parent=self,
            )
            self._global_hotkey.activated.connect(self._open_quick_capture)
            self._global_hotkey.register()
        except Exception as e:
            print(f"[Hotkey] 注册全局热键失败: {e}")
            self._global_hotkey = None

    def _on_monitor_status(self, status_data: dict):
        self._latest_monitor_status = status_data or {}

    def _focused_live_session(self):
        for path, data in self._latest_monitor_status.items():
            if data.get("is_focused") and data.get("session_uid"):
                return {
                    "session_uid": data["session_uid"],
                    "exe_path": path,
                    "name": data.get("name") or path,
                    "start_time": data.get("start_time"),
                    "runtime_seconds": int(data.get("runtime_seconds") or 0),
                    "focus": int(data.get("focus") or 0),
                }
        return None

    def _open_quick_capture(self):
        if self._capture_dialog is not None:
            self._capture_dialog.raise_()
            self._capture_dialog.activateWindow()
            return
        from ui.timeline_capture import TimelineCaptureDialog

        dialog = TimelineCaptureDialog(None, live_session=self._focused_live_session())
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        dialog.finished.connect(
            lambda result, d=dialog: self._on_capture_finished(d, result))
        self._capture_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_capture_finished(self, dialog, result):
        if self._capture_dialog is dialog:
            self._capture_dialog = None
        if result != QDialog.Accepted:
            return
        message = dialog.saved_message or "已记录"
        if self.isVisible():
            self.statusBar().showMessage(message, 4000)
        elif hasattr(self, "_tray_icon"):
            self._tray_icon.showMessage(
                "时间线", message,
                QSystemTrayIcon.MessageIcon.Information, 3000)
        page = getattr(self, "_timeline_page", None)
        if page is not None:
            page.reload()

    def _float_app_name(self, exe_path: str) -> str:
        app = None
        if hasattr(self.table_manager, "app_for_path"):
            app = self.table_manager.app_for_path(exe_path)
        if app is None:
            return ""
        return tc.display_name(app)

    def apply_float_window_settings(self):
        fw = getattr(self, "float_window", None)
        if fw is None:
            return
        enabled = bool(self._settings.get("floatWindowEnabled", True)) and bool(
            self._settings.get("monitorEnabled", True))
        fw.apply_settings()
        fw.set_enabled(enabled)

    def set_float_pick_mode(self, on: bool):
        fw = getattr(self, "float_window", None)
        if fw is not None:
            fw.set_pick_mode(on)

    def _apply_tray_visibility(self):
        if self._settings.get("showTrayIcon", True):
            self._tray_icon.show()
        else:
            self._tray_icon.hide()

    def _minimize_to_tray(self):
        if not self._tray_icon.isVisible():
            self._settings.set("showTrayIcon", True)
            self._tray_icon.show()
        self.hide()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self._tray_show_window()

    def _tray_show_window(self):
        self.showNormal()
        self.activateWindow()

    def _tray_exit_app(self):
        self._is_closing = True
        self.close()

    def _rebuild_group_buttons(self):
        """重建分组筛选按钮。「全部」固定首位不可拖，分组按钮可拖动排序。"""
        for btn in self.group_buttons.buttons():
            self.group_buttons.removeButton(btn)
        while self._group_btn_layout.count():
            item = self._group_btn_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        groups = AppRepository.get_all_groups()
        chip_height = 40 if self.is_classic_ui() else 30
        compact_width = 40 if self.is_classic_ui() else 32

        # 「全部」按钮（固定，颜色更深以区分）
        btn_all = GroupChipButton("全部", None, draggable=False, window=self)
        btn_all.setFixedHeight(chip_height)
        btn_all.setProperty("fixed_btn", True)
        btn_all.setToolTip("全部")
        self.group_buttons.addButton(btn_all)
        self._group_btn_layout.addWidget(btn_all)
        if self._current_group_id is None:
            btn_all.setChecked(True)
        self._btn_group_all = btn_all

        # 各分组按钮（可拖动排序；按完整名字自然取宽，tooltip 保留全名；
        # 放不下由整体「…」聚合处理，不再对单个 chip 做像素截断）
        for gid, gname, color in groups:
            btn = GroupChipButton(gname, gid, draggable=True, window=self, color=color)
            btn.setFixedHeight(chip_height)
            btn.setToolTip(gname)
            self.group_buttons.addButton(btn)
            self._group_btn_layout.addWidget(btn)
            if self._current_group_id == gid:
                btn.setChecked(True)

        # [「...」按钮] 分组溢出折叠（固定末尾，位于「+」之前）
        self._btn_group_overflow = QPushButton("...")
        self._btn_group_overflow.setFixedHeight(chip_height)
        self._btn_group_overflow.setFixedWidth(compact_width)
        self._btn_group_overflow.setToolTip("更多分组")
        self._btn_group_overflow.setProperty("group_btn", True)
        self._btn_group_overflow.setProperty("compact_btn", True)
        self._btn_group_overflow.setCheckable(True)
        self._btn_group_overflow.clicked.connect(self._show_group_overflow_menu)
        self._group_btn_layout.addWidget(self._btn_group_overflow)

        # [+按钮] 管理分组（固定末尾）
        btn_manage = QPushButton("+")
        btn_manage.setFixedHeight(chip_height)
        btn_manage.setFixedWidth(compact_width)
        btn_manage.setToolTip("管理分组")
        btn_manage.setProperty("group_btn", True)
        btn_manage.setProperty("compact_btn", True)
        btn_manage.clicked.connect(self._open_group_dialog)
        self._group_btn_layout.addWidget(btn_manage)
        self._btn_manage = btn_manage

        self._hidden_group_buttons = []
        self._layout_group_buttons()
        self._schedule_toolbar_relayout()

    def _available_group_width(self):
        if self.is_classic_ui() and hasattr(self, "_toolbar"):
            total = self._toolbar.width()
            if total <= 0:
                total = self.width()
            container = getattr(self, "_group_btn_container", None)
            reserved = 0
            for action in self._toolbar.actions():
                if action.isSeparator():
                    reserved += 6
                    continue
                widget = self._toolbar.widgetForAction(action)
                if widget is None or widget is container:
                    continue
                if widget.minimumWidth() > 0:
                    reserved += widget.minimumWidth()
                else:
                    hint = widget.sizeHint().width()
                    reserved += hint if hint > 0 else widget.width()
            reserved += 24
            return max(80, total - reserved)

        total = self._filter_bar.width() if hasattr(self, "_filter_bar") else self.width()
        if total <= 0:
            total = max(360, self.width() - 208)
        return max(80, total - 8)

    def _on_nav_page(self, key):
        if self.is_classic_ui():
            if key == "stats":
                self.open_stats()
            elif key == "analysis":
                self.open_analysis()
            elif key == "timeline":
                self.open_timeline()
            return
        if key == "stats":
            widget = self._ensure_stats_page()
            title, subtitle = "统计", "查看专注与运行统计"
            show_search = show_actions = False
        elif key == "analysis":
            widget = self._ensure_analysis_page()
            title, subtitle = "分析", "查看使用趋势与分布"
            show_search = show_actions = False
        elif key == "timeline":
            widget = self._ensure_timeline_page()
            title, subtitle = "时间线", "记录过程、节点与专注时间"
            show_search = show_actions = False
        else:
            widget = self._apps_page
            title, subtitle = "应用记录", "查看已监控应用的使用情况"
            show_search = show_actions = True
        key = key if key in ("apps", "stats", "analysis", "timeline") else "apps"
        self._pages.setCurrentWidget(widget)
        if key == "timeline" and hasattr(widget, "reload"):
            widget.reload()
        self.sidebar.set_page(key)
        self.topbar.set_page(title, subtitle, show_search, show_actions)

    def _ensure_stats_page(self):
        if self._stats_page is None:
            from ui.stats import StatsView
            self._stats_page = StatsView(self._pages)
            self._pages.addWidget(self._stats_page)
        return self._stats_page

    def _ensure_analysis_page(self):
        if self._analysis_page is None:
            from ui.analysis import AnalysisView
            self._analysis_page = AnalysisView(self._pages)
            self._pages.addWidget(self._analysis_page)
        return self._analysis_page

    def _ensure_timeline_page(self):
        if self._timeline_page is None:
            from ui.timeline import TimelinePage
            self._timeline_page = TimelinePage(self._pages)
            self._pages.addWidget(self._timeline_page)
        return self._timeline_page

    def _build_more_menu(self, menu):
        menu.addAction(self.act_add_app)
        menu.addAction(self.act_pick_window)
        menu.addSeparator()
        menu.addAction(self.act_stats)
        menu.addAction(self.act_analysis)
        menu.addAction(self.act_timeline)
        menu.addAction(self.act_ai)
        menu.addAction(self.act_groups)
        menu.addAction(self.act_zoom_dialog)
        menu.addSeparator()
        menu.addAction(self.act_settings)
        menu.addAction(self.act_cloud)
        menu.addAction(self.act_transfer)
        menu.addAction(self.act_clear_failed)
        menu.addAction(self.act_restore_dead)
        menu.addSeparator()
        menu.addAction(self.act_about)
        menu.addAction(self.act_exit)

    def _layout_group_buttons(self):
        """按可用宽度显示分组按钮，放不下的收进「...」按钮。"""
        if getattr(self, "_laying_out", False):
            return
        if not hasattr(self, "_group_btn_layout"):
            return
        self._laying_out = True
        try:
            layout = self._group_btn_layout
            chips = []
            for i in range(layout.count()):
                w = layout.itemAt(i).widget()
                if isinstance(w, GroupChipButton):
                    chips.append(w)

            avail = self._available_group_width()
            if hasattr(self, "_btn_manage"):
                avail -= self._btn_manage.width()
            overflow = getattr(self, "_btn_group_overflow", None)
            if overflow is not None:
                avail -= overflow.width()
            spacing = layout.spacing()

            used = 0
            hidden = []
            for idx, btn in enumerate(chips):
                w = btn.sizeHint().width() + spacing
                if idx == 0 or used + w <= avail:
                    btn.setVisible(True)
                    used += w
                else:
                    btn.setVisible(False)
                    hidden.append(btn)

            self._hidden_group_buttons = hidden
            if overflow is None:
                self._clamp_group_container_width()
                return
            active_hidden = (
                self._current_group_id is not None
                and any(b.property("group_id") == self._current_group_id for b in hidden)
            )
            compact_width = 40 if self.is_classic_ui() else 32
            if hidden:
                overflow.setVisible(True)
                if active_hidden:
                    name = self._find_group_name(self._current_group_id) or "..."
                    overflow.setText(name)
                    overflow.setToolTip(name)
                    overflow.setFixedWidth(overflow.fontMetrics().horizontalAdvance(name) + 24)
                    overflow.setChecked(True)
                else:
                    overflow.setText("...")
                    overflow.setToolTip("更多分组")
                    overflow.setFixedWidth(compact_width)
                    overflow.setChecked(False)
            else:
                overflow.setVisible(False)
                overflow.setText("...")
                overflow.setToolTip("更多分组")
                overflow.setFixedWidth(compact_width)
                overflow.setChecked(False)
            self._clamp_group_container_width()
        finally:
            self._laying_out = False

    def _clamp_group_container_width(self) -> None:
        """把分组容器宽度钳定为其可见内容的自然宽度。

        分组 chip 的收缩/溢出由 _layout_group_buttons 完成；这里用布局自身的
        sizeHint（即可见子项的真实需求）作为容器宽度，保证 chip **不会小于文字宽度**
        而被裁切；同时固定下来避免把后续固定控件（账号/设置）挤出工具栏。
        """
        container = getattr(self, "_group_btn_container", None)
        layout = getattr(self, "_group_btn_layout", None)
        if container is None or layout is None:
            return
        spacing = layout.spacing()
        hidden = set(getattr(self, "_hidden_group_buttons", []))
        overflow = getattr(self, "_btn_group_overflow", None)
        used = 0
        count = 0
        for i in range(layout.count()):
            w = layout.itemAt(i).widget()
            if w is None or w in hidden:
                continue
            # 无折叠时不显示「…」，不计入宽度
            if w is overflow and not hidden:
                continue
            used += w.sizeHint().width()
            count += 1
        if count > 1:
            used += spacing * (count - 1)
        compact_width = 40 if self.is_classic_ui() else 32
        floor = 44 + compact_width + compact_width + spacing * 2  # 下限：「全部」+「…」+「+」
        content = max(floor, used)
        # 只设下限、不固定宽度：polish 后 sizeHint 变大时容器仍可增长，
        # 从而绝不会把 chip 压到小于文字宽度而裁切。
        container.setMinimumWidth(content)
        container.setMaximumWidth(16777215)

    def _show_group_overflow_menu(self):
        """弹出被折叠的分组菜单。"""
        overflow = getattr(self, "_btn_group_overflow", None)
        if overflow is None:
            return
        menu = QMenu(self)
        hidden = getattr(self, "_hidden_group_buttons", [])
        for btn in hidden:
            gid = btn.property("group_id")
            act = menu.addAction(self._find_group_name(gid) or btn.text())
            color = self._find_group_color(gid)
            if color:
                act.setIcon(QIcon(
                    GroupChipButton("", None, draggable=False, window=None)._make_dot_icon(color)
                ))
            act.setCheckable(True)
            act.setChecked(gid == self._current_group_id)
            act.triggered.connect(lambda _, b=btn: self._select_group_button(b))
        if hidden:
            menu.addSeparator()
        menu.addAction("管理分组...").triggered.connect(self._open_group_dialog)
        menu.exec(overflow.mapToGlobal(QPoint(0, overflow.height())))
        self._layout_group_buttons()

    def _select_group_button(self, btn):
        """从溢出菜单选择分组。"""
        for b in self.group_buttons.buttons():
            b.setChecked(b is btn)
        self._on_group_changed(btn)
        self._layout_group_buttons()

    def _move_group_button(self, src: "GroupChipButton", dst: "GroupChipButton"):
        """把 src 按钮移动到 dst 按钮的位置，并持久化新顺序。"""
        layout = self._group_btn_layout
        count = layout.count()
        if count < 2:
            return
        src_idx = dst_idx = -1
        for i in range(count):
            w = layout.itemAt(i).widget()
            if w is src:
                src_idx = i
            elif w is dst:
                dst_idx = i
        if src_idx < 0 or dst_idx < 0 or src_idx == dst_idx:
            return
        layout.removeWidget(src)
        layout.insertWidget(dst_idx, src)
        # 收集分组按钮（跳过「全部」与「+」）的新顺序并落库
        ordered_ids = []
        for i in range(layout.count()):
            w = layout.itemAt(i).widget()
            gid = w.property("group_id") if w else None
            if isinstance(w, GroupChipButton) and gid is not None:
                ordered_ids.append(gid)
        AppRepository.set_groups_order(ordered_ids)
        self._layout_group_buttons()

    def _on_group_changed(self, btn):
        """分组按钮点击，切换筛选。"""
        gid = btn.property("group_id")
        self._current_group_id = gid
        self._refresh_table(skip_width_hint=True)
        self._layout_group_buttons()

    def _on_group_context_menu(self, pos):
        menu = QMenu(self)
        btn = self._group_btn_container.childAt(pos)
        gid = None
        if isinstance(btn, GroupChipButton):
            gid = btn.property("group_id")

        if gid is not None:
            menu.addAction("重命名...").triggered.connect(lambda: self._rename_group(gid))
            color_menu = menu.addMenu("修改颜色")
            GROUP_COLORS = [
                ("#60a5fa", "蓝色"), ("#34d399", "绿色"), ("#f87171", "红色"),
                ("#fb923c", "橙色"), ("#a78bfa", "紫色"), ("#facc15", "黄色"),
            ]
            for hex_c, label in GROUP_COLORS:
                act = color_menu.addAction(label)
                act.setData(hex_c)
                act.setIcon(GroupChipButton("", None, draggable=False, window=None)._make_dot_icon(hex_c))
                act.triggered.connect(lambda _, c=hex_c: self._change_group_color(gid, c))
            color_menu.addSeparator()
            color_menu.addAction("自定义...").triggered.connect(lambda: self._change_group_color(gid, None))
            color_menu.addAction("清除颜色").triggered.connect(lambda: self._change_group_color(gid, "__clear__"))
            menu.addSeparator()
            self._add_danger_menu_action(menu, "删除分组...", lambda: self._delete_group(gid))
            menu.addSeparator()

        menu.addAction("管理分组...").triggered.connect(self._open_group_dialog)
        menu.exec(self._group_btn_container.mapToGlobal(pos))

    def _add_danger_menu_action(self, menu, text, slot):
        """在菜单中插入一个红色（危险）项。QSS 无法按单项着色，故内嵌扁平按钮。"""
        is_dark = self._is_dark_theme()
        hover_bg = "#334155" if is_dark else "#eff6ff"

        btn = QPushButton(text)
        btn.setFlat(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton {"
            " color: #ef4444; background: transparent; border: none;"
            " text-align: left; padding: 6px 24px; border-radius: 4px;"
            "}"
            "QPushButton:hover {"
            f" background-color: {hover_bg};"
            "}"
        )

        action = QWidgetAction(menu)
        action.setDefaultWidget(btn)

        def _run():
            menu.close()
            slot()

        btn.clicked.connect(_run)
        menu.addAction(action)
        return action

    def _rename_group(self, gid: int):
        name = self._find_group_name(gid)
        new_name, ok = QInputDialog.getText(self, "重命名分组", "分组名称:",
                                            QLineEdit.Normal, name if name else "")
        if ok and new_name.strip() and new_name.strip() != (name or ""):
            AppRepository.rename_group(gid, new_name.strip())
            self._rebuild_group_buttons()
            self._refresh_table()

    def _delete_group(self, gid: int):
        name = self._find_group_name(gid) or "该分组"
        reply = QMessageBox.question(
            self, "删除分组",
            f"确定要删除分组「{name}」吗？\n分组内的应用不会被删除，只会从该分组中移除。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            AppRepository.delete_group(gid)
            if self._current_group_id == gid:
                self._current_group_id = None
            self._rebuild_group_buttons()
            self._refresh_table()

    def _change_group_color(self, gid: int, hint):
        if hint == "__clear__":
            AppRepository.set_group_color(gid, None)
        elif hint is None:
            current = self._find_group_color(gid)
            color = QColorDialog.getColor(
                QColor(current) if current else QColor(), self, "选择分组标识色"
            )
            if color.isValid():
                AppRepository.set_group_color(gid, color.name())
            else:
                return
        else:
            AppRepository.set_group_color(gid, hint)
        self._update_group_button_color(gid)
        self._refresh_table(preserve_sort=True)

    def _find_group_name(self, gid: int) -> Optional[str]:
        for g in AppRepository.get_all_groups():
            if g[0] == gid:
                return g[1]

    def _find_group_color(self, gid: int) -> Optional[str]:
        for g in AppRepository.get_all_groups():
            if g[0] == gid:
                return g[2]

    def _update_group_button_color(self, gid: int):
        color = self._find_group_color(gid)
        for i in range(self._group_btn_layout.count()):
            w = self._group_btn_layout.itemAt(i).widget()
            if isinstance(w, GroupChipButton) and w.property("group_id") == gid:
                w.set_color(color)
                return

    def _open_group_dialog(self):
        from ui.group import GroupDialog
        groups_before = AppRepository.get_all_groups()
        GroupDialog(self).exec()
        if AppRepository.get_all_groups() != groups_before:
            self._rebuild_group_buttons()
            self._refresh_table()

    def _on_clear_failed_queue(self):
        reply = QMessageBox.warning(
            self, "清除失败队列",
            "确定要清除所有失败队列数据吗？<br><br>这将删除所有因同步失败而暂存的数据。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return
        from db.io import clear_failed_queue
        ok, msg = clear_failed_queue()
        if ok:
            QMessageBox.information(self, "已清除", msg)
        else:
            QMessageBox.critical(self, "清除失败", msg)

    def _on_restore_dead_letters(self):
        count = get_dead_letter_count()
        if count <= 0:
            QMessageBox.information(self, "恢复死信会话", "当前没有死信会话。")
            return
        reply = QMessageBox.question(
            self, "恢复死信会话",
            f"发现 {count} 条达到重试上限的会话。\n\n"
            "恢复后会重置重试次数并放回失败队列，是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            restored = restore_dead_letter_sessions()
        except Exception as e:
            QMessageBox.critical(self, "恢复失败", str(e))
            return
        cold_left = get_dead_letter_count()
        if restored:
            if cold_left:
                QMessageBox.warning(
                    self, "部分完成",
                    f"已恢复 {restored} 条，但冷存储仍有 {cold_left} 条未清理。",
                )
            else:
                QMessageBox.information(
                    self, "恢复完成",
                    f"已恢复 {restored} 条死信会话，将在后台定时重试。",
                )
        elif cold_left == 0:
            QMessageBox.information(
                self, "恢复死信会话",
                "死信会话已在主队列中，冷存储已清理。",
            )
        else:
            QMessageBox.warning(
                self, "恢复未完成",
                "死信未写入主队列，冷存储已保留，请稍后重试。",
            )

    def _show_about(self):
        QMessageBox.about(self, "关于 Kokoro Journey", f"<h3>Kokoro Journey</h3><br><p>桌面活动统计系统</p><p>版本：{VERSION}</p>")

    def _refresh_table(self, skip_width_hint=False, preserve_sort=False):
        apps = AppRepository.get_all_apps(group_filter=self._current_group_id)
        self.table_manager.refresh(apps, skip_width_hint=skip_width_hint, preserve_sort=preserve_sort)
        self._apply_table_search()

    def _on_session_finished(self, exe_path, exe_name, duration):
        # 只更新刚结束的那一行；找不到该行时才回退整表刷新。
        if not self.table_manager.update_totals_for_path(exe_path):
            self._refresh_table(skip_width_hint=True, preserve_sort=True)
        self._maybe_auto_upload_save(exe_name)

    # ---------------- 云存档自动化（P2） ----------------

    def _cloud_enabled(self) -> bool:
        return bool(self._settings.get("cloudSaveEnabled", True))

    def _run_bg_worker(self, fn, on_done, *args):
        from core.save_sync import SaveSyncWorker
        thread = QThread(self)
        worker = SaveSyncWorker(fn, *args)
        self._bg_threads = getattr(self, "_bg_threads", [])
        self._bg_threads.append((thread, worker))
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_cloud_progress)
        worker.finished.connect(on_done)
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(
            lambda t=thread, w=worker: self._bg_threads.remove((t, w))
            if (t, w) in self._bg_threads else None)
        thread.start()

    def _on_cloud_progress(self, done, total, label):
        self.update_status_bar(f"{label} {done}/{total}")

    def _maybe_cloud_sync_on_login(self):
        if not self.token or not self._cloud_enabled():
            return
        if not self._settings.get("cloudSyncOnLogin", False):
            return
        from core import save_auto as sa
        self._run_bg_worker(sa.auto_sync_all_on_login, self._on_cloud_login_done, self.token)

    def _on_cloud_login_done(self, ok, msg):
        self.update_status_bar(f"云存档：{msg}")

    def _maybe_auto_upload_save(self, exe_name):
        if not self.token or not self._cloud_enabled():
            return
        if not self._settings.get("cloudAutoUploadOnClose", False):
            return
        try:
            from core import save_auto as sa
            games = sa.match_save_games_for_exe(exe_name)
        except Exception:
            return
        if not games:
            return
        self._auto_upload_queue = list(games)
        self._run_next_auto_upload()

    def _run_next_auto_upload(self):
        queue = getattr(self, "_auto_upload_queue", [])
        if not queue:
            return
        from core import save_auto as sa
        entry = queue.pop(0)
        self._run_bg_worker(
            sa.upload_entry,
            lambda ok, res, e=entry: self._on_auto_upload_done(ok, res, e),
            self.token, entry)

    def _on_auto_upload_done(self, ok, res, entry):
        try:
            if ok:
                if entry.server_id is None:
                    AppRepository.set_save_game_server_id(entry.id, res["server_id"])
                AppRepository.mark_save_game_synced(entry.id, res["version_id"],
                                                    res["fingerprint"], res.get("slot"))
                self.update_status_bar(f"云存档：{entry.name} 已自动上传（存档位 {res.get('slot')}）")
            else:
                self.update_status_bar(f"云存档自动上传失败：{res}")
        finally:
            self._run_next_auto_upload()

    def _apply_table_search(self):
        if not hasattr(self, "search_edit"):
            return
        keywords = make_search_keywords(self.search_edit.text())
        matched = 0
        for row in range(self.tableWidget.rowCount()):
            path = self.table_manager.exe_path_at_row(row)
            if not keywords:
                self.tableWidget.setRowHidden(row, False)
                matched += 1
                continue
            app = self.table_manager._app_for_path(path)
            values = tc.search_texts(app) if app is not None else []
            visible = matches_search_keywords(values, keywords)
            self.tableWidget.setRowHidden(row, not visible)
            if visible:
                matched += 1
        if keywords:
            self.statusBar().showMessage(f"找到 {matched} 个匹配项", 2000)
        else:
            self.statusBar().clearMessage()
        self._update_empty_state(matched)

    def _update_empty_state(self, matched: int):
        """无可见行时切换到空状态页；区分「无应用」与「筛选无结果」。"""
        if not hasattr(self, "_table_stack"):
            return
        if matched > 0:
            self._table_stack.setCurrentIndex(0)
            return
        no_apps = self.tableWidget.rowCount() == 0
        if no_apps:
            self._empty_title.setText("还没有监控的应用")
            self._empty_hint.setText("点击「添加进程」选择本地程序，或用「拾取窗口」直接框选窗口。")
            self._empty_add_btn.setVisible(True)
        else:
            self._empty_title.setText("未找到匹配的应用")
            self._empty_hint.setText("试试更换搜索关键词，或切换到「全部」分组。")
            self._empty_add_btn.setVisible(False)
        self._empty_icon.setPixmap(self._app_icon.pixmap(64, 64))
        self._table_stack.setCurrentIndex(1)

    def _adjust_window_width(self, table_content_width: int):
        if getattr(self, "_width_locked", False):
            return
        if getattr(self, "_geometry_restored", False):
            return  # 已恢复保存的窗口状态，不自动调整
        if self.isMaximized() or self.isFullScreen():
            return  # 最大化/全屏状态下不自动调整
        margins = self._table_container.layout().contentsMargins()
        extra = margins.left() + margins.right()
        new_width = table_content_width + extra
        new_height = int(new_width * 16 / 9)
        screen = self.screen().availableGeometry()
        # 自动适配只允许缩小以适配小屏，不允许自动放大撑满屏幕；
        # 上限取当前窗口大小，所以启动时保持设计尺寸 1200x675，居中不受影响
        new_width = min(new_width, screen.width(), self.width())
        new_height = min(new_height, screen.height(), self.height())
        self.resize(new_width, new_height)

    def _refresh_monitor_list(self):
        self.monitor_controller.update_watch_list(AppRepository.get_watched_apps_info())

    def open_add_app_dialog(self):
        dialog = AddAppDialog(self)
        if dialog.exec() == QDialog.Accepted:
            selected_info = dialog.get_selected_info()
            if selected_info:
                exe_path, exe_name = selected_info
                if not AppRepository.app_exists(exe_path):
                    AppRepository.add_app(exe_path, exe_name)
                    self.statusBar().showMessage(f"已添加: {exe_name}", 3000)
                    self._refresh_table()
                    self._refresh_monitor_list()
                else:
                    self.statusBar().showMessage("该应用已在监控列表中", 3000)

    def _on_detail_requested(self, exe_path: str):
        app_data = AppRepository.get_app_by_path(exe_path)
        if app_data:
            dialog = AppDetailDialog(app_data, self)
            dialog.exec()
            if dialog.needs_table_refresh:
                self._refresh_table(skip_width_hint=True)
            if dialog.needs_monitor_refresh:
                self._refresh_monitor_list()

    def _on_launch_requested(self, exe_path: str, force_le: bool = False):
        """启动应用；需要走 Locale Emulator 但未绑定/失败时，不启动并提示去设置。"""
        app = AppRepository.get_app_by_path(exe_path)
        target = (app.launch_path if app and app.launch_path else exe_path)
        want_le = bool(force_le or (app is not None and app.launch_with_le))
        if not want_le:
            self._launch_normal(target)
            return

        root = str(self._settings.get("leRootDir", "") or "")
        guid = str(self._settings.get("leProfileGuid", "") or "")
        ok, reason = le.check_ready(root, guid)
        if ok:
            ok2, err = le.launch_with_le(le.find_leproc(root), guid, target)
            if ok2:
                return
            self._notify_le_problem(err or "启动失败")
            return
        self._notify_le_problem(reason)

    def _notify_le_problem(self, reason: str):
        """提示 Locale Emulator 未就绪/失败，并提供直接打开设置的入口。"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Locale Emulator")
        box.setText(f"{reason}。\n请先在设置里指定 Locale Emulator 信息后再启动。")
        open_btn = box.addButton("打开设置", QMessageBox.AcceptRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            self.open_settings_dialog()

    @staticmethod
    def _launch_normal(target: str):
        old_cwd = os.getcwd()
        try:
            if os.path.isfile(target):
                os.chdir(os.path.dirname(target))
            os.startfile(target)
        except Exception:
            pass
        finally:
            os.chdir(old_cwd)

    def _on_watch_toggled(self, exe_path: str, watched: bool):
        ok = AppRepository.set_app_watched(exe_path, watched)
        if not ok:
            return
        self.table_manager.set_row_watched_state(exe_path, watched)
        self._refresh_monitor_list()

    def _on_hard_delete_requested(self, exe_path: str, exe_name: str):
        ok = AppRepository.delete_app_completely(exe_path)
        if ok:
            self.monitor_controller.force_stop_tracking(exe_path)
            self.table_manager.table.setUpdatesEnabled(False)
            self._refresh_table()
            self.table_manager.table.setUpdatesEnabled(True)
            self._refresh_monitor_list()

    def _show_pick_button_menu(self, global_pos):
        menu = QMenu(self)
        action = menu.addAction("拾取时隐藏主窗口")
        action.setCheckable(True)
        action.setChecked(bool(self._settings.get("hideWindowOnPick", True)))
        action.toggled.connect(lambda checked: self._settings.set("hideWindowOnPick", checked))
        menu.exec(global_pos)

    def _restore_main_after_pick(self):
        self.set_float_pick_mode(False)
        if getattr(self, "_pick_hid_main", False):
            if getattr(self, "_pick_was_maximized", False):
                self.showMaximized()
            else:
                self.showNormal()
            self.activateWindow()
            self._pick_hid_main = False
            self._pick_was_maximized = False

    def start_pick_window(self):
        QApplication.instance().installEventFilter(self._right_click_blocker)
        self.set_float_pick_mode(True)

        self._pick_hid_main = bool(self._settings.get("hideWindowOnPick", True))
        if self._pick_hid_main:
            self._pick_was_maximized = self.isMaximized()
            self.hide()

        self._pick_overlay = PickOverlay()
        self._pick_overlay.window_picked.connect(self._on_window_picked)
        self._pick_overlay.cancelled.connect(self.on_pick_cancelled)
        self._pick_overlay.show()
        QApplication.processEvents()
        self.statusBar().showMessage("请拖拽至目标窗口 | 右键或esc取消选取状态")

    def _remove_pick_right_click_blocker(self):
        try:
            QApplication.instance().removeEventFilter(self._right_click_blocker)
        except Exception:
            pass

    def _request_pick_cancel_by_right(self):
        if self._pick_overlay is not None:
            try:
                self._pick_overlay.request_cancel_by_right_button()
            except Exception:
                pass

    def on_pick_cancelled(self):
        self._remove_pick_right_click_blocker()
        self._restore_main_after_pick()
        QTimer.singleShot(0, lambda: self.statusBar().showMessage("已取消拾取", 2000))

    def _on_window_picked(self, hwnd):
        self._remove_pick_right_click_blocker()
        self._restore_main_after_pick()
        self.raise_()
        self.activateWindow()
        self._pick_hwnd(hwnd)

    def _pick_hwnd(self, hwnd):
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            self.statusBar().showMessage("无法获取进程信息", 3000)
            return

        if pid in (0, 4):
            self.statusBar().showMessage("系统进程，已跳过", 3000)
            return

        try:
            proc = psutil.Process(pid)
            exe_path = proc.exe()
            exe_name = proc.name()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            self.statusBar().showMessage("无法读取进程路径", 3000)
            return

        if not exe_path:
            self.statusBar().showMessage("无法读取进程路径", 3000)
            return

        if not AppRepository.app_exists(exe_path):
            AppRepository.add_app(exe_path, exe_name)
            self.statusBar().showMessage(f"已添加: {exe_name}", 3000)
            self._refresh_table()
            self._refresh_monitor_list()
        else:
            self.statusBar().showMessage("该应用已在监控列表中", 3000)

    def open_login_dialog(self):
        print("[MainWindow] 打开登录对话框...")
        dialog = LoginDialog(self)
        result = dialog.exec()
        print(f"[MainWindow] 对话框返回值: {result}, QDialog.Accepted={QDialog.Accepted}")
        if result == QDialog.Accepted:
            print(f"[MainWindow] 登录成功, username={dialog.username}")
            self._apply_login_success(
                dialog.token, dialog.username, dialog.refresh_token)
        else:
            print(f"[MainWindow] 登录对话框未返回 Accepted, 返回值: {result}")

    def _apply_login_success(self, token, username, refresh_token=None):
        self._token_manager.set_tokens(
            token, refresh_token, username,
            remember=bool(self._settings.get("rememberPassword", False)
                          or self._settings.get("autoLogin", False)))
        self.token = token
        self.username = username
        self.account_button.setText(f"{username} ▾")
        if hasattr(self, "sidebar"):
            self.sidebar.set_user(username)
        self.account_button.setProperty("logged", True)
        self.account_button.style().unpolish(self.account_button)
        self.account_button.style().polish(self.account_button)
        print("[MainWindow] UI 已更新: 账号按钮显示用户名")
        self.run_immediate_sync()
        self._maybe_cloud_sync_on_login()

    def _on_account_clicked(self):
        """账号按钮：未登录→登录；已登录→弹出账号菜单。"""
        if not self.token:
            self.open_login_dialog()
            return
        pos = self.account_button.mapToGlobal(self.account_button.rect().bottomLeft())
        self._account_menu.exec(pos)

    def _try_auto_login(self):
        if self.token:
            return
        from util.credentials import get_auto_login_credentials, Settings
        creds = get_auto_login_credentials()
        if not creds:
            return
        username, password = creds
        self._autologin_username = username
        from ui.login import LoginWorker, RefreshWorker
        from util.device import get_device_id
        saved_refresh = None
        if Settings().get("rememberPassword", False):
            saved_refresh = self._token_manager.load_persisted(username)
        self._autologin_thread = QThread(self)
        if saved_refresh:
            self._autologin_worker = RefreshWorker(saved_refresh, get_device_id())
            self._autologin_thread.started.connect(self._autologin_worker.run)
            self._autologin_worker.finished.connect(self._on_auto_refresh_result)
            print(f"[MainWindow] 尝试用 refresh token 恢复登录: {username}")
        else:
            self._autologin_worker = LoginWorker(username, password, get_device_id())
            self._autologin_thread.started.connect(self._autologin_worker.run)
            self._autologin_worker.finished.connect(self._on_auto_login_result)
            print(f"[MainWindow] 尝试自动登录: {username}")
        self._autologin_worker.moveToThread(self._autologin_thread)
        self._autologin_worker.finished.connect(self._autologin_thread.quit)
        self._autologin_worker.finished.connect(self._autologin_worker.deleteLater)
        self._autologin_thread.start()

    def _on_auto_refresh_result(self, ok, token, refresh_token):
        if ok and token:
            self._apply_login_success(
                token, getattr(self, "_autologin_username", ""), refresh_token)
            return
        self._token_manager.clear()
        from util.credentials import get_auto_login_credentials
        creds = get_auto_login_credentials()
        if creds:
            self._autologin_username, password = creds
            from ui.login import LoginWorker
            from util.device import get_device_id
            self._autologin_thread = QThread(self)
            self._autologin_worker = LoginWorker(
                self._autologin_username, password, get_device_id())
            self._autologin_worker.moveToThread(self._autologin_thread)
            self._autologin_thread.started.connect(self._autologin_worker.run)
            self._autologin_worker.finished.connect(self._on_auto_login_result)
            self._autologin_worker.finished.connect(self._autologin_thread.quit)
            self._autologin_worker.finished.connect(self._autologin_worker.deleteLater)
            self._autologin_thread.start()

    def _on_auto_login_result(self, status, token, refresh_token=None):
        from core.api import LoginStatus
        if status == LoginStatus.SUCCESS and token:
            self._apply_login_success(
                token, getattr(self, "_autologin_username", ""), refresh_token)
        else:
            print("[MainWindow] 自动登录失败，需手动登录")

    def _clear_login_state(self):
        self.token = None
        self.username = None
        self.account_button.setText("登录")
        if hasattr(self, "sidebar"):
            self.sidebar.set_user(None)
        self.account_button.setProperty("logged", False)
        self.account_button.style().unpolish(self.account_button)
        self.account_button.style().polish(self.account_button)

    def _logout(self):
        print("[MainWindow] 用户点击退出登录")
        self._token_manager.clear(revoke=True)
        self._clear_login_state()
        self.statusBar().showMessage("已退出登录", 3000)
        print("[MainWindow] 退出登录完成, UI 已恢复")

    def _refresh_toolbar_icons(self):
        is_dark = self._is_dark_theme()
        if self.is_classic_ui():
            crosshair_color = "#6ee7b7" if is_dark else "#16a34a"
            gear_color = "#94a3b8" if is_dark else "#475569"
            if hasattr(self, "btn_crosshair"):
                self.btn_crosshair.setIcon(
                    _themed_icon(os.path.join(self._base, "icons", "crosshair.svg"), crosshair_color)
                )
            if hasattr(self, "settings_button"):
                self.settings_button.setIcon(
                    _themed_icon(os.path.join(self._base, "icons", "gear.svg"), gear_color)
                )
            if hasattr(self, "_toolbar"):
                self._toolbar.setStyleSheet(_toolbar_qss(is_dark))
                self._style_toolbar_extension()
            self._apply_depth(is_dark)
        else:
            if hasattr(self, "topbar"):
                self.topbar.set_dark(is_dark)
            if hasattr(self, "sidebar"):
                self.sidebar.set_dark(is_dark)
        if hasattr(self, "table_manager"):
            self.table_manager.set_dark_mode(is_dark)
        if hasattr(self, "_size_grip"):
            self._size_grip.set_dark_mode(is_dark)
        if getattr(self, "float_window", None) is not None:
            self.float_window.update()

    def _apply_depth(self, is_dark: bool):
        if not self.is_classic_ui() or not hasattr(self, "tableWidget"):
            return
        if getattr(self, "_table_shadow", None) is None:
            self._table_shadow = QGraphicsDropShadowEffect(self)
            self._table_shadow.setBlurRadius(12)
            self._table_shadow.setOffset(0, 2)
            self.tableWidget.setGraphicsEffect(self._table_shadow)
        self._table_shadow.setColor(QColor(0, 0, 0, 120) if is_dark else QColor(15, 23, 42, 45))

    def open_settings_dialog(self):
        total_runtime = self._settings.get("appTotalRuntime", 0)
        SettingsDialog(self, self._app_start_time, total_runtime).exec()

    def open_personal_center(self):
        if not self.token:
            QMessageBox.information(self, "提示", "请先登录后再打开云存档。")
            return
        from ui.personal_center import PersonalCenter
        PersonalCenter(self, self.token, self.username).exec()

    def eventFilter(self, obj, event):
        if (
            isinstance(obj, QWidget)
            and event.type() == QEvent.Wheel
            and event.modifiers() & Qt.ControlModifier
        ):
            # 只在事件落在主窗口内的控件上时缩放；弹窗等顶层窗口不处理
            target = obj
            if target.window() is self:
                # 按 120 为一个刻度累积，兼容高分辨率触控板的小步长事件
                self._zoom_wheel_accum += event.angleDelta().y()
                notches = int(self._zoom_wheel_accum // 120)
                if notches:
                    self._zoom_wheel_accum -= notches * 120
                    self._change_table_zoom(notches)
                event.accept()
                return True
        if (
            isinstance(obj, QWidget)
            and event.type() == QEvent.KeyPress
            and event.modifiers() & Qt.ControlModifier
        ):
            # Ctrl + = / + 放大，Ctrl + - 缩小，Ctrl + 0 恢复 100%（含小键盘）
            target = obj
            if target.window() is self:
                key = event.key()
                if key in (Qt.Key_Plus, Qt.Key_Equal):
                    self._change_table_zoom(1)
                elif key in (Qt.Key_Minus, Qt.Key_Underscore):
                    self._change_table_zoom(-1)
                elif key == Qt.Key_0:
                    self._reset_table_zoom()
                else:
                    return False
                event.accept()
                return True
        return False

    def _change_table_zoom(self, notches):
        """按刻度调整列表缩放，范围 75%~200%，步进 5%（与缩放对话框一致）"""
        current = int(self._settings.get("tableZoom", 100))
        new_zoom = max(75, min(200, current + notches * 5))
        if new_zoom == current:
            return
        self.table_manager.apply_zoom(new_zoom / 100.0)
        self._settings.set("tableZoom", new_zoom)

    def _reset_table_zoom(self):
        """把列表缩放恢复为 100%"""
        if int(self._settings.get("tableZoom", 100)) == 100:
            return
        self.table_manager.apply_zoom(1.0)
        self._settings.set("tableZoom", 100)

    def _apply_table_zoom_from_settings(self):
        zoom = int(self._settings.get("tableZoom", 100))
        self.table_manager.apply_zoom(zoom / 100.0)

    def apply_ui_style(self, style, mode=None):
        style = resolve_ui_style(style)
        if mode is None:
            mode = self._settings.get("themeMode", "system")
        state = self._capture_ui_state()
        changed = style != self._ui_style
        self._ui_style = style
        apply_theme(mode, style)
        if changed:
            self._rebuild_ui(state)
        else:
            self._refresh_toolbar_icons()

    def _capture_ui_state(self):
        return {
            "search": self.search_edit.text() if hasattr(self, "search_edit") else "",
            "row": self.tableWidget.currentRow() if hasattr(self, "tableWidget") else -1,
            "paused": (
                self.monitor_controller.is_paused
                if hasattr(self, "monitor_controller")
                else not self._settings.get("monitorEnabled", True)
            ),
            "geometry": self.geometry(),
            "maximized": self.isMaximized(),
            "fullscreen": self.isFullScreen(),
        }

    def _rebuild_ui(self, state):
        old_manager = getattr(self, "table_manager", None)
        if old_manager is not None and hasattr(self, "monitor_controller"):
            try:
                self.monitor_controller.status_updated.disconnect(old_manager.update_status)
            except (RuntimeError, TypeError):
                pass
            old_manager.deleteLater()

        self._build_ui()
        self._setup_table_manager()
        if hasattr(self, "monitor_controller"):
            self.monitor_controller.status_updated.connect(self.table_manager.update_status)

        if state["search"]:
            self.search_edit.blockSignals(True)
            self.search_edit.setText(state["search"])
            self.search_edit.blockSignals(False)

        self._refresh_table()
        self._restore_ui_state(state)
        self._refresh_toolbar_icons()
        QTimer.singleShot(0, self._schedule_toolbar_relayout)

    def _restore_ui_state(self, state):
        self._restore_account_display()
        self._set_monitor_visual(state["paused"])

        row = state.get("row", -1)
        if row >= 0 and row < self.tableWidget.rowCount():
            self.tableWidget.selectRow(row)

        if state["fullscreen"]:
            self.showFullScreen()
        elif state["maximized"]:
            self.showMaximized()
        else:
            self.setGeometry(state["geometry"])

    def _restore_account_display(self):
        if self.username:
            self.account_button.setText(f"{self.username} ▾")
            self.account_button.setProperty("logged", True)
            if hasattr(self, "sidebar"):
                self.sidebar.set_user(self.username)
        else:
            self.account_button.setText("登录")
            self.account_button.setProperty("logged", False)
            if hasattr(self, "sidebar"):
                self.sidebar.set_user(None)
        self.account_button.style().unpolish(self.account_button)
        self.account_button.style().polish(self.account_button)

    def _restore_window_state(self):
        if not getattr(sys, "frozen", False):
            self._geometry_restored = False
            self._apply_initial_window_size()
            return
        geometry = self._settings.get("windowGeometry")
        state = self._settings.get("windowState")
        screen = self.screen().availableGeometry()
        restored = bool(geometry and isinstance(geometry, dict))
        self._geometry_restored = restored
        if restored:
            # 尺寸限制在屏幕范围内，位置至少保留一部分在屏内
            width = min(int(geometry.get("width", 1200)), screen.width())
            height = min(int(geometry.get("height", 675)), screen.height())
            x = max(0, min(int(geometry.get("x", 100)), screen.width() - 100))
            y = max(0, min(int(geometry.get("y", 100)), screen.height() - 100))
            self.setGeometry(x, y, width, height)
        else:
            self._apply_initial_window_size()
        if state == "maximized":
            self.showMaximized()
        elif state == "fullscreen":
            self.showFullScreen()

    def _apply_initial_window_size(self):
        """初始窗口：占逻辑可用屏宽的 62%，按 16:9，保证整体能放下，居中"""
        screen = self.screen().availableGeometry()
        w = int(screen.width() * 0.62)
        h = int(w * 9 / 16)
        if h > screen.height():
            h = screen.height()
            w = int(h * 16 / 9)
        self.resize(w, h)
        self._center_on_screen()

    def _center_on_screen(self):
        screen = self.screen().availableGeometry()
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

    def _save_window_state(self):
        # 最大化/全屏时保存"还原后"的几何，避免把满屏尺寸存成普通尺寸
        geo = self.normalGeometry() if (self.isMaximized() or self.isFullScreen()) else self.geometry()
        self._settings.set("windowGeometry", {
            "x": geo.x(),
            "y": geo.y(),
            "width": geo.width(),
            "height": geo.height()
        })
        if self.isMaximized():
            self._settings.set("windowState", "maximized")
        elif self.isFullScreen():
            self._settings.set("windowState", "fullscreen")
        else:
            self._settings.set("windowState", "normal")

    def open_stats(self):
        if self.is_classic_ui():
            from ui.stats import StatsDialog
            StatsDialog(self).exec()
            return
        self._on_nav_page("stats")

    def open_analysis(self):
        if self.is_classic_ui():
            from ui.analysis import AnalysisDialog
            AnalysisDialog(self).exec()
            return
        self._on_nav_page("analysis")

    def open_timeline(self):
        if self.is_classic_ui():
            from ui.timeline import TimelineDialog
            TimelineDialog(self).exec()
            return
        self._on_nav_page("timeline")

    def open_ai_review(self):
        AiReviewDialog(parent=self).exec()

    def run_immediate_sync(self):
        if not self.token:
            return
        # 交给后台 worker 线程执行，避免在 UI 线程做查库/网络导致界面卡死
        self.sync_controller.request_sync_now()
        self.update_status_bar("正在后台同步…")

    def _on_sync_auth_expired(self):
        if not self.token:
            return
        self._clear_login_state()
        self.update_status_bar("登录已过期，请重新登录。")
        self.open_login_dialog()

    def _on_session_save_failed(self, exe_name: str, error: str):
        count = get_failed_queue_count()
        self.statusBar().showMessage(
            f"⚠ 保存失败: {exe_name} — {error}（队列中 {count} 条待重试）", 8000
        )

    def _on_user_went_idle(self):
        if hasattr(self, "_tray_icon"):
            self._tray_icon.setIcon(self._idle_icon)
            if self._settings.get("idleTipEnabled", False):
                self._tray_icon.showMessage(
                    "暂离提示",
                    "检测到您已暂离，已暂停专注计时。",
                    QSystemTrayIcon.MessageIcon.Information,
                    5000,
                )

    def _on_user_came_back(self):
        if hasattr(self, "_tray_icon"):
            self._tray_icon.setIcon(self._app_icon)

    def _retry_failed_sessions(self):
        # 队列重试涉及数据库写入，放到后台线程，避免卡住 UI。
        if getattr(self, "_retry_inflight", False):
            return
        self._retry_inflight = True

        def task(progress_cb=None):
            success, remaining = retry_failed_sessions()
            return success, (success, remaining)

        try:
            self._run_bg_worker(task, self._on_retry_failed_done)
        except Exception as e:
            self._retry_inflight = False
            self.statusBar().showMessage(f"失败会话重试启动失败：{e}", 8000)

    def _on_retry_failed_done(self, ok, result):
        self._retry_inflight = False
        if not ok:
            self.statusBar().showMessage(f"失败会话重试失败：{result}", 8000)
            return
        success, remaining = result if isinstance(result, tuple) else (0, 0)
        if success > 0:
            self._refresh_table()
            self.statusBar().showMessage(
                f"成功恢复 {success} 条会话记录，剩余 {remaining} 条待重试", 5000
            )

    def update_status_bar(self, msg: str):
        self.statusBar().showMessage(msg, 5000)

    # ---- 关闭逻辑 ----
    def showEvent(self, event):
        self._width_locked = True
        super().showEvent(event)

    def closeEvent(self, event):
        if self._is_closing:
            event.accept()
            return

        self._save_window_state()

        close_behavior = self._settings.get("closeToTray")

        if close_behavior is None:
            event.ignore()
            QTimer.singleShot(0, lambda: self._ask_close_behavior(event))
        elif close_behavior == "tray":
            event.ignore()
            self._minimize_to_tray()
        else:
            event.ignore()
            self._is_closing = True
            self._do_graceful_shutdown()

    def _ask_close_behavior(self, original_event):
        dialog = CloseAskDialog(self)
        dialog.exec()

        if dialog.choice == "tray":
            if dialog.remember_check.isChecked():
                self._settings.set("closeToTray", "tray")
            self._minimize_to_tray()
        elif dialog.choice == "exit":
            if dialog.remember_check.isChecked():
                self._settings.set("closeToTray", "exit")
            self._is_closing = True
            self._do_graceful_shutdown()
        else:
            pass

    def _do_graceful_shutdown(self):
        try:
            if getattr(self, "_global_hotkey", None) is not None:
                self._global_hotkey.unregister()
        except Exception:
            pass
        try:
            if getattr(self, "_capture_dialog", None) is not None:
                self._capture_dialog.close()
                self._capture_dialog = None
        except Exception:
            pass
        try:
            if getattr(self, "float_window", None) is not None:
                self.float_window.close()
        except Exception:
            pass
        session_runtime = int((datetime.datetime.now() - self._app_start_time).total_seconds())
        if session_runtime > 0:
            total = self._settings.get("appTotalRuntime", 0) + session_runtime
            self._settings.set("appTotalRuntime", total)

        self._closing_dialog = ClosingDialog(self)
        self._closing_dialog.show()
        for _ in range(5):
            QApplication.processEvents()
            time.sleep(0.01)

        self._closing_dialog.set_status("正在停止进程监控...")
        self.monitor_controller.stop(
            timeout_ms=1500, dialog=self._closing_dialog, status_text="正在停止进程监控"
        )

        # 监控停止时可能触发会话入库并派发云同步任务，这里一并等待收尾。
        self._closing_dialog.set_status("正在等待后台任务结束...")
        self._wait_background_threads()

        self._closing_dialog.set_status("正在停止同步服务...")
        self.sync_controller.stop(
            timeout_ms=3000, dialog=self._closing_dialog, status_text="正在停止同步服务"
        )

        self._closing_dialog.set_status("保存完成，正在关闭...")
        QApplication.processEvents()
        QTimer.singleShot(300, self._finish_close_event)

    def _wait_background_threads(self, timeout_ms=2000):
        """等待自动登录/云存档等后台线程结束，避免退出时销毁运行中的 QThread。"""
        deadline = time.time() * 1000 + timeout_ms
        threads = []
        login_thread = getattr(self, "_autologin_thread", None)
        if login_thread is not None and login_thread.isRunning():
            threads.append(login_thread)
        for thread, _worker in list(getattr(self, "_bg_threads", [])):
            if thread.isRunning():
                threads.append(thread)
        for thread in threads:
            remaining = int(deadline - time.time() * 1000)
            if remaining <= 0:
                break
            wait_for_thread(thread, remaining, self._closing_dialog, "正在等待后台任务")

    def _finish_close_event(self):
        if self._closing_dialog:
            self._closing_dialog.close()
            self._closing_dialog = None
        self._tray_icon.hide()
        self.close()
