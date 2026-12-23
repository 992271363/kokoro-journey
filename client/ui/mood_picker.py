"""心情类型选择与 1–10 半星程度控件。"""
from __future__ import annotations

import math
import os
import sys

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QGridLayout,
    QWidget,
)

from ui.theme import is_dark_theme
from ui.tokens import palette_for


MOOD_TYPES = (
    ("joy", "愉悦", "#E8A33D"),
    ("moved", "感动", "#D96C86"),
    ("curious", "好奇", "#5B9BD5"),
    ("calm", "平静", "#4FAE8A"),
    ("annoyed", "烦躁", "#D97745"),
    ("sad", "悲伤", "#6F7FC1"),
    ("surprised", "惊讶", "#C9A227"),
    ("tired", "疲惫", "#8B7FA8"),
)
MOOD_LABELS = {key: label for key, label, _color in MOOD_TYPES}
MOOD_LABELS["custom"] = "自定义"


def mood_label(key: str) -> str:
    return MOOD_LABELS.get(key, key or "")


def _icons_dir() -> str:
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "icons", "moods")


def mood_pixmap(key: str, size: int = 64) -> QPixmap:
    path = os.path.join(_icons_dir(), f"{key}.png")
    pm = QPixmap(path)
    if pm.isNull():
        label = mood_label(key)
        color = next((c for k, _l, c in MOOD_TYPES if k == key), "#9AA4B2")
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QRectF(1, 1, size - 2, size - 2))
        p.setPen(QColor("#FFFFFF"))
        f = QFont("Microsoft YaHei")
        f.setPointSizeF(max(7.0, size * 0.34))
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter,
                   label[:1] if label else "?")
        p.end()
    return pm


class MoodButton(QAbstractButton):
    def __init__(self, key: str, label: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.label = label
        self._pixmap = mood_pixmap(key, 72)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(64, 80)
        self.setToolTip(label)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = palette_for(is_dark_theme())
        selected = self.isChecked()
        hovered = self.underMouse() and self.isEnabled()
        opacity = 1.0 if selected else (0.7 if hovered else 0.4)
        if not self.isEnabled():
            opacity = 0.25

        cx = self.width() / 2.0
        icon_size = 38.0
        icon_top = 9.0
        icon_rect = QRectF(cx - icon_size / 2.0, icon_top, icon_size, icon_size)
        center_y = icon_top + icon_size / 2.0
        ring_size = 52.0
        ring_rect = QRectF(cx - ring_size / 2.0, center_y - ring_size / 2.0,
                          ring_size, ring_size)

        p.setOpacity(opacity)
        p.drawPixmap(icon_rect, self._pixmap, QRectF(self._pixmap.rect()))
        p.setOpacity(1.0)

        if selected:
            pen = QPen(QColor(colors["accent"]), 2.6)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring_rect)

        font = QFont(self.font())
        font.setPointSizeF(9.0)
        font.setBold(selected)
        p.setFont(font)
        p.setPen(QColor(colors["accent_text"] if selected else colors["muted"]))
        p.drawText(QRectF(0, 58, self.width(), 20),
                   Qt.AlignmentFlag.AlignCenter, self.label)
        p.end()


class ClearMoodButton(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(64, 80)
        self.setToolTip("清除心情")

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = palette_for(is_dark_theme())
        color = QColor(colors["danger_hover"] if self.underMouse() else colors["danger"])
        d = 30.0
        rect = QRectF((self.width() - d) / 2.0, (self.height() - d) / 2.0, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(rect)
        pen = QPen(QColor("#FFFFFF"), 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(rect.center().x() - 6, rect.center().y()),
                   QPointF(rect.center().x() + 6, rect.center().y()))
        p.end()


class ClearScoreButton(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(28, 28)
        self.setToolTip("清除程度")

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = palette_for(is_dark_theme())
        color = QColor(colors["danger_hover"] if self.underMouse() else colors["danger"])
        d = 22.0
        rect = QRectF((self.width() - d) / 2.0, (self.height() - d) / 2.0, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(rect)
        pen = QPen(QColor("#FFFFFF"), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(QPointF(rect.center().x() - 5, rect.center().y()),
                   QPointF(rect.center().x() + 5, rect.center().y()))
        p.end()


class MoodPicker(QWidget):
    mood_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buttons = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)

        for i, (key, label, _color) in enumerate(MOOD_TYPES):
            button = MoodButton(key, label, self)
            self._group.addButton(button)
            self._buttons[key] = button
            row, col = (0, i) if i < 5 else (1, i - 5)
            grid.addWidget(button, row, col)
            button.clicked.connect(
                lambda checked, k=key: self._on_button_clicked(k, checked))

        self.custom_button = MoodButton("custom", "自定义", self)
        self.custom_button.setCheckable(False)
        self.custom_button.setEnabled(False)
        self.custom_button.setToolTip("自定义心情后续开放")
        grid.addWidget(self.custom_button, 1, 3)

        self.clear_button = ClearMoodButton(self)
        self.clear_button.clicked.connect(self.clear)
        grid.addWidget(self.clear_button, 1, 4)

    def _on_button_clicked(self, key: str, checked: bool):
        if checked:
            self.mood_changed.emit(key)

    def selected_mood(self) -> str:
        for key, button in self._buttons.items():
            if button.isChecked():
                return key
        return ""

    def set_selected(self, key: str):
        self._group.setExclusive(False)
        for k, button in self._buttons.items():
            button.setChecked(k == key)
        self._group.setExclusive(True)

    def clear(self):
        self._group.setExclusive(False)
        for button in self._buttons.values():
            button.setChecked(False)
        self._group.setExclusive(True)
        self.mood_changed.emit("")


class StarRating(QWidget):
    value_changed = Signal(float)

    STAR_COUNT = 10
    STAR_SIZE = 22.0
    STAR_GAP = 3.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0.0
        self._hover_value = None
        self.setMouseTracking(True)
        self.setMinimumSize(self.sizeHint())

    def sizeHint(self) -> QSize:
        total = self.STAR_COUNT * self.STAR_SIZE + (self.STAR_COUNT - 1) * self.STAR_GAP
        return QSize(int(math.ceil(total + 8)), 32)

    def value(self) -> float:
        return self._value

    def set_value(self, value: float):
        raw = float(value)
        if raw <= 0:
            value = 0.0
        else:
            value = max(1.0, min(10.0, round(raw * 2) / 2.0))
        if value == self._value:
            return
        self._value = value
        self.update()
        self.value_changed.emit(value)

    def _stars_left(self) -> float:
        total = self.STAR_COUNT * self.STAR_SIZE + (self.STAR_COUNT - 1) * self.STAR_GAP
        return (self.width() - total) / 2.0

    def _value_at(self, x: float):
        if not self.isEnabled():
            return None
        left = self._stars_left()
        offset = x - left
        step = self.STAR_SIZE + self.STAR_GAP
        if offset < 0:
            return 1.0
        index = int(offset // step) + 1
        if index > self.STAR_COUNT:
            return 10.0
        within = offset - (index - 1) * step
        value = index - 0.5 if within < self.STAR_SIZE / 2.0 else float(index)
        return max(1.0, min(10.0, value))

    def _star_path(self, cx: float, cy: float, r: float) -> QPainterPath:
        path = QPainterPath()
        for i in range(10):
            angle = -math.pi / 2 + i * math.pi / 5
            radius = r if i % 2 == 0 else r * 0.45
            point = QPointF(cx + math.cos(angle) * radius,
                            cy + math.sin(angle) * radius)
            if i == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        path.closeSubpath()
        return path

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = palette_for(is_dark_theme())
        empty = QColor(colors["border_strong"])
        filled = QColor("#F2B84B")
        if not self.isEnabled():
            empty.setAlpha(110)
            filled.setAlpha(100)
        display = self._hover_value if self._hover_value is not None else self._value
        step = self.STAR_SIZE + self.STAR_GAP
        left = self._stars_left()
        cy = self.height() / 2.0
        for i in range(self.STAR_COUNT):
            cx = left + i * step + self.STAR_SIZE / 2.0
            path = self._star_path(cx, cy, self.STAR_SIZE / 2.0 - 1.0)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(empty, 1.2))
            p.drawPath(path)
            fraction = max(0.0, min(1.0, display - i))
            if fraction <= 0:
                continue
            p.save()
            if fraction < 1.0:
                p.setClipRect(QRectF(cx - self.STAR_SIZE / 2.0, 0,
                                     self.STAR_SIZE / 2.0, self.height()))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(filled)
            p.drawPath(path)
            p.restore()
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            value = self._value_at(event.position().x())
            if value is not None:
                self.set_value(value)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        value = self._value_at(event.position().x())
        if value != self._hover_value:
            self._hover_value = value
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_value = None
        self.update()
        super().leaveEvent(event)
