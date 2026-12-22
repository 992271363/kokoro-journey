from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui.icons import dot_icon, line_icon
from ui.picker import PickButton
from ui.theme import is_dark_theme
from ui.tokens import palette_for
from ui.widgets import ChineseMenuLineEdit


class NavButton(QPushButton):
    def __init__(self, icon_name: str, text: str, parent=None):
        super().__init__(text, parent)
        self._icon_name = icon_name
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("navButton")
        self.setIconSize(QSize(18, 18))
        self.toggled.connect(self._refresh_icon)

    def _refresh_icon(self, checked: bool | None = None) -> None:
        colors = palette_for(is_dark_theme())
        color = colors["accent_text"] if self.isChecked() else colors["muted"]
        self.setIcon(line_icon(self._icon_name, color, 18))

    def set_dark(self, dark: bool) -> None:
        colors = palette_for(dark)
        color = colors["accent_text"] if self.isChecked() else colors["muted"]
        self.setIcon(line_icon(self._icon_name, color, 18))


class Sidebar(QFrame):
    page_selected = Signal(str)
    account_requested = Signal()
    settings_requested = Signal()
    monitor_toggled = Signal()

    def __init__(self, app_icon: QIcon, parent=None):
        super().__init__(parent)
        self.setObjectName("appSidebar")
        self.setFixedWidth(208)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 16, 12, 12)
        root.setSpacing(4)

        brand = QWidget(self)
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(6, 0, 6, 12)
        brand_layout.setSpacing(10)

        logo = QLabel(brand)
        logo.setFixedSize(34, 34)
        if not app_icon.isNull():
            logo.setPixmap(app_icon.pixmap(34, 34))
        brand_layout.addWidget(logo)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(0)
        title = QLabel("Kokoro Journey", brand)
        title.setObjectName("brandTitle")
        subtitle = QLabel("使用记录", brand)
        subtitle.setObjectName("brandSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        brand_layout.addLayout(title_box, 1)
        root.addWidget(brand)

        self._nav_buttons: dict[str, NavButton] = {}
        self.nav_apps = self._add_nav(root, "工作台", "apps", "应用记录")
        self.nav_stats = self._add_nav(root, "洞察", "chart", "统计")
        self.nav_analysis = self._add_nav(root, "", "analysis", "分析")
        self.nav_timeline = self._add_nav(root, "", "timeline", "时间线")
        self.nav_apps.setChecked(True)

        root.addStretch(1)

        self.account_button = QPushButton("登录", self)
        self.account_button.setObjectName("account_button")
        self.account_button.setProperty("logged", False)
        self.account_button.setIconSize(QSize(17, 17))
        self.account_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account_button.setToolTip("账号与云存档")
        self.account_button.clicked.connect(self.account_requested)
        root.addWidget(self.account_button)

        self.settings_button = QPushButton("设置", self)
        self.settings_button.setObjectName("sidebarSettings")
        self.settings_button.setIconSize(QSize(17, 17))
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.clicked.connect(self.settings_requested)
        root.addWidget(self.settings_button)

        self.monitor_button = QPushButton("监控中", self)
        self.monitor_button.setObjectName("monitorStatus")
        self.monitor_button.setProperty("paused", False)
        self.monitor_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.monitor_button.setToolTip("暂停/恢复全局监控")
        self.monitor_button.clicked.connect(self.monitor_toggled)
        root.addWidget(self.monitor_button)

        version = QLabel("Kokoro Journey", self)
        version.setObjectName("brandSubtitle")
        version.setContentsMargins(10, 4, 0, 0)
        root.addWidget(version)

        self.set_dark(False)

    def _add_nav(self, root: QVBoxLayout, section: str, icon: str, text: str) -> NavButton:
        if section:
            label = QLabel(section, self)
            label.setObjectName("sidebarSection")
            root.addWidget(label)
        button = NavButton(icon, text, self)
        button.clicked.connect(lambda _checked=False, key=text: self.page_selected.emit(self._key_for(text)))
        root.addWidget(button)
        self._nav_buttons[self._key_for(text)] = button
        return button

    @staticmethod
    def _key_for(text: str) -> str:
        return {"应用记录": "apps", "统计": "stats", "分析": "analysis",
                "时间线": "timeline"}.get(text, text)

    def set_page(self, key: str) -> None:
        for name, button in self._nav_buttons.items():
            button.setChecked(name == key)
        self.set_dark(is_dark_theme())

    def set_user(self, username: str | None) -> None:
        self.account_button.setText(f"{username} ▾" if username else "登录")
        self.account_button.setProperty("logged", bool(username))
        self.account_button.style().unpolish(self.account_button)
        self.account_button.style().polish(self.account_button)

    def set_monitor_paused(self, paused: bool) -> None:
        self.monitor_button.setProperty("paused", bool(paused))
        self.monitor_button.setText("已暂停" if paused else "监控中")
        self.monitor_button.style().unpolish(self.monitor_button)
        self.monitor_button.style().polish(self.monitor_button)
        self._refresh_icons(is_dark_theme())

    def set_dark(self, dark: bool) -> None:
        colors = palette_for(dark)
        self.account_button.setIcon(line_icon("user", colors["muted"], 17))
        self.settings_button.setIcon(line_icon("settings", colors["muted"], 17))
        for button in self._nav_buttons.values():
            button.set_dark(dark)
        self._refresh_icons(dark)

    def _refresh_icons(self, dark: bool) -> None:
        colors = palette_for(dark)
        color = colors["warning"] if self.monitor_button.property("paused") else colors["success"]
        self.monitor_button.setIcon(dot_icon(color, 8))
        self.monitor_button.setIconSize(QSize(8, 8))


class TopBar(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("topBar")
        self.setFixedHeight(64)

        root = QHBoxLayout(self)
        root.setContentsMargins(24, 10, 20, 10)
        root.setSpacing(10)

        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(1)
        self.title = QLabel("应用记录", self)
        self.title.setObjectName("pageTitle")
        self.subtitle = QLabel("查看已监控应用的使用情况", self)
        self.subtitle.setObjectName("pageSubtitle")
        title_box.addWidget(self.title)
        title_box.addWidget(self.subtitle)
        root.addLayout(title_box)
        root.addStretch(1)

        self.search_edit = ChineseMenuLineEdit(self)
        self.search_edit.setObjectName("globalSearch")
        self.search_edit.setProperty("search", True)
        self.search_edit.setPlaceholderText("搜索应用名称或路径…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(180)
        self.search_edit.setMaximumWidth(420)
        self.search_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        root.addWidget(self.search_edit, 1)

        self.add_button = QPushButton("添加应用", self)
        self.add_button.setObjectName("primaryButton")
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_button.setIconSize(QSize(16, 16))
        root.addWidget(self.add_button)

        self.pick_button = PickButton("拾取窗口", self)
        self.pick_button.setObjectName("secondaryButton")
        self.pick_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_button.setIconSize(QSize(16, 16))
        root.addWidget(self.pick_button)

        self.more_button = QToolButton(self)
        self.more_button.setObjectName("moreButton")
        self.more_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_button.setIconSize(QSize(18, 18))
        self.more_button.setToolTip("更多")
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        root.addWidget(self.more_button)

        self.set_dark(False)

    def set_menu(self, menu) -> None:
        self.more_button.setMenu(menu)

    def set_page(self, title: str, subtitle: str, show_search: bool, show_actions: bool) -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.search_edit.setVisible(show_search)
        self.add_button.setVisible(show_actions)
        self.pick_button.setVisible(show_actions)

    def set_dark(self, dark: bool) -> None:
        colors = palette_for(dark)
        self.search_edit.setStyleSheet("")
        self.add_button.setIcon(line_icon("plus", colors["accent_fg"], 16))
        self.pick_button.setIcon(line_icon("pick", colors["text_soft"], 16))
        self.more_button.setIcon(line_icon("more", colors["muted"], 18))
