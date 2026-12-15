from __future__ import annotations

from string import Template

from ui.tokens import palette_for


_QSS = Template(
    """
QMainWindow {
    background-color: $bg;
}

QDialog {
    background-color: $surface;
}

QWidget#content_well {
    background-color: $bg;
}

QFrame#appSidebar {
    background-color: $sidebar;
    border-right: 1px solid $border;
}

QFrame#topBar {
    background-color: $bg;
    border-bottom: 1px solid $border;
}

QLabel#brandTitle {
    color: $text;
    font-size: 14px;
    font-weight: 600;
}

QLabel#brandSubtitle {
    color: $muted;
    font-size: 10px;
}

QLabel#sidebarSection {
    color: $muted_soft;
    font-size: 10px;
    font-weight: 600;
    padding: 10px 10px 4px 10px;
}

QPushButton#navButton {
    background: transparent;
    border: 1px solid transparent;
    border-left: 2px solid transparent;
    border-radius: 8px;
    color: $muted;
    font-size: 13px;
    font-weight: 500;
    min-height: 36px;
    max-height: 36px;
    padding: 0 10px;
    text-align: left;
}

QPushButton#navButton:hover {
    background: $surface_hover;
    color: $text;
    border-color: transparent;
}

QPushButton#navButton:checked {
    background: $accent_soft;
    color: $accent_text;
    border-left: 2px solid $accent;
}

QPushButton#account_button {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    font-size: 12px;
    font-weight: 500;
    min-height: 36px;
    max-height: 36px;
    padding: 0 10px;
    text-align: left;
}

QPushButton#account_button:hover {
    background: $surface_hover;
    color: $text;
}

QPushButton#account_button[logged="true"] {
    color: $text;
    font-weight: 600;
}

QPushButton#sidebarSettings {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: $muted;
    font-size: 12px;
    min-height: 36px;
    max-height: 36px;
    padding: 0 10px;
    text-align: left;
}

QPushButton#sidebarSettings:hover {
    background: $surface_hover;
    color: $text;
}

QPushButton#monitorStatus {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text_soft;
    font-size: 11px;
    min-height: 30px;
    max-height: 30px;
    padding: 0 10px;
    text-align: left;
}

QPushButton#monitorStatus:hover {
    background: $surface_hover;
    border-color: $border_strong;
}

QPushButton#monitorStatus[paused="true"] {
    color: $warning;
}

QLabel#pageTitle {
    color: $text;
    font-size: 18px;
    font-weight: 600;
}

QLabel#pageSubtitle {
    color: $muted;
    font-size: 11px;
}

QLineEdit#globalSearch,
QLineEdit[search="true"] {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text;
    min-height: 34px;
    max-height: 34px;
    padding: 0 12px;
    padding-right: 28px;
    selection-background-color: $selection_strong;
}

QLineEdit#globalSearch:focus,
QLineEdit[search="true"]:focus {
    border: 1px solid $accent;
}

QPushButton#primaryButton {
    background: $accent;
    border: none;
    border-radius: 8px;
    color: $accent_fg;
    font-size: 12px;
    font-weight: 600;
    min-height: 34px;
    max-height: 34px;
    padding: 0 14px;
}

QPushButton#primaryButton:hover {
    background: $accent_hover;
}

QPushButton#primaryButton:pressed {
    background: $accent_pressed;
}

QPushButton#secondaryButton,
QPushButton[crosshair="true"] {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text_soft;
    font-size: 12px;
    font-weight: 500;
    min-height: 34px;
    max-height: 34px;
    padding: 0 12px;
}

QPushButton#secondaryButton:hover,
QPushButton[crosshair="true"]:hover {
    background: $surface_hover;
    border-color: $border_strong;
}

QToolButton#moreButton {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $muted;
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
}

QToolButton#moreButton:hover {
    background: $surface_hover;
    border-color: $border_strong;
}

QToolButton#moreButton::menu-indicator {
    image: none;
    width: 0;
}

QWidget#filterBar {
    background: transparent;
}

QPushButton[group_btn="true"] {
    background: $surface;
    border: 1px solid $border;
    border-radius: 15px;
    color: $text_soft;
    font-size: 12px;
    font-weight: 500;
    min-height: 28px;
    max-height: 28px;
    padding: 0 10px;
}

QPushButton[group_btn="true"]:hover {
    background: $surface_hover;
    border-color: $border_strong;
}

QPushButton[group_btn="true"]:checked {
    background: $accent_soft;
    border-color: $accent_soft;
    color: $accent_text;
}

QPushButton[group_btn="true"]:checked:hover {
    background: $selection;
    border-color: $selection;
}

QPushButton[group_btn="true"][compact_btn="true"] {
    padding: 0;
    border-radius: 10px;
}

QTableWidget {
    background: $surface;
    alternate-background-color: $surface;
    border: 1px solid $border;
    border-radius: 12px;
    gridline-color: transparent;
    selection-background-color: $selection;
    selection-color: $text;
    outline: none;
}

QTableWidget::item {
    border-bottom: 1px solid $border;
    color: $text;
    padding: 0 8px;
}

QTableWidget::item:selected {
    background: $selection;
    color: $text;
}

QTableWidget::item:hover {
    background: $surface_hover;
}

QHeaderView {
    background: $surface;
}

QHeaderView::section {
    background: $surface;
    border: none;
    border-bottom: 1px solid $border;
    color: $muted;
    font-size: 11px;
    font-weight: 600;
    padding: 8px 10px;
}

QHeaderView::section:hover {
    background: $surface_alt;
}

QListWidget {
    background: $surface;
    border: 1px solid $border;
    border-radius: 10px;
    outline: none;
}

QListWidget::item {
    border-bottom: 1px solid $border;
    color: $text;
    padding: 8px 10px;
}

QListWidget::item:selected {
    background: $selection;
    color: $text;
}

QListWidget::item:hover {
    background: $surface_hover;
}

QListWidget#settings_nav {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 6px;
}

QListWidget#settings_nav::item {
    border: none;
    border-radius: 7px;
    margin: 1px 0;
    padding: 8px 10px;
}

QListWidget#settings_nav::item:selected {
    background: $accent_soft;
    color: $accent_text;
}

QLineEdit, QComboBox, QSpinBox {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text;
    min-height: 22px;
    padding: 6px 10px;
    selection-background-color: $selection_strong;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid $accent;
}

QPushButton {
    border-radius: 8px;
    font-weight: 500;
}

QPushButton[secondary="true"],
QDialogButtonBox QPushButton {
    background: $surface_alt;
    border: 1px solid $border;
    color: $text_soft;
}

QPushButton[secondary="true"]:hover,
QDialogButtonBox QPushButton:hover {
    background: $surface_hover;
    border-color: $border_strong;
}

QPushButton[danger="true"] {
    background: $danger;
}

QPushButton[danger="true"]:hover {
    background: $danger_hover;
}

QStatusBar {
    background: $bg;
    border-top: 1px solid $border;
    color: $muted;
    font-size: 11px;
}

QMenu {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 6px;
}

QMenu::item {
    border-radius: 6px;
    color: $text;
    padding: 6px 24px;
}

QMenu::item:selected {
    background: $accent_soft;
    color: $accent_text;
}

QMenu::separator {
    background: $border;
    height: 1px;
    margin: 4px 8px;
}

QToolTip {
    background: $tooltip_bg;
    border: none;
    border-radius: 6px;
    color: $tooltip_text;
    font-size: 11px;
    padding: 5px 8px;
}

QProgressBar {
    background: $surface_alt;
    border: none;
    border-radius: 4px;
}

QProgressBar::chunk {
    background: $accent;
    border-radius: 4px;
}

QSlider::groove:horizontal {
    background: $border;
    border-radius: 4px;
    height: 6px;
}

QSlider::sub-page:horizontal {
    background: $accent;
    border-radius: 4px;
}

QSlider::handle:horizontal {
    background: $accent;
    border-radius: 8px;
    height: 16px;
    margin: -5px 0;
    width: 16px;
}

QCheckBox::indicator:checked,
QRadioButton::indicator:checked {
    background: $accent;
    border-color: $accent;
}
"""
)


def build_shell_qss(dark: bool) -> str:
    return _QSS.substitute(palette_for(dark))
