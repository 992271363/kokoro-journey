from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

try:
    from PySide6.QtSvg import QSvgRenderer
except Exception:
    QSvgRenderer = None


_SVG = {
    "apps": """
        <rect x="3" y="3" width="7" height="7" rx="2"/>
        <rect x="14" y="3" width="7" height="7" rx="2"/>
        <rect x="3" y="14" width="7" height="7" rx="2"/>
        <rect x="14" y="14" width="7" height="7" rx="2"/>
    """,
    "chart": """
        <path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>
    """,
    "analysis": """
        <circle cx="12" cy="12" r="8"/>
        <path d="M12 4v8l6 3"/>
    """,
    "timeline": """
        <path d="M5 4v16"/>
        <circle cx="5" cy="8" r="2"/>
        <circle cx="5" cy="16" r="2"/>
        <path d="M9 8h10M9 16h7"/>
    """,
    "cloud": """
        <path d="M7 18h10a4 4 0 0 0 .7-7.94A6 6 0 0 0 6.2 9.2 3.5 3.5 0 0 0 7 18Z"/>
    """,
    "settings": """
        <circle cx="12" cy="12" r="3.2"/>
        <path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1"/>
    """,
    "plus": """
        <path d="M12 5v14M5 12h14"/>
    """,
    "search": """
        <circle cx="11" cy="11" r="7"/>
        <path d="m20 20-4-4"/>
    """,
    "pick": """
        <circle cx="12" cy="12" r="6"/>
        <path d="M12 2v4M12 18v4M2 12h4M18 12h4"/>
    """,
    "more": """
        <circle cx="5" cy="12" r="1.4" fill="currentColor" stroke="none"/>
        <circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/>
        <circle cx="19" cy="12" r="1.4" fill="currentColor" stroke="none"/>
    """,
    "user": """
        <circle cx="12" cy="8" r="4"/>
        <path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>
    """,
    "logout": """
        <path d="M10 5H5v14h5M14 8l4 4-4 4M9 12h9"/>
    """,
    "pause": """
        <path d="M8 5v14M16 5v14"/>
    """,
    "play": """
        <path d="m8 5 11 7-11 7Z"/>
    """,
    "ai": """
        <path d="m12 3 1.7 4.6L18 9.3l-4.3 1.7L12 16l-1.7-5L6 9.3l4.3-1.7Z"/>
        <path d="m18.5 16 .8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8Z"/>
    """,
    "refresh": """
        <path d="M20 12a8 8 0 1 1-2.3-5.7"/>
        <path d="M20 4v5h-5"/>
    """,
    "chevron": """
        <path d="m9 6 6 6-6 6"/>
    """,
    "columns": """
        <rect x="3" y="4" width="18" height="16" rx="2"/>
        <path d="M9 4v16M15 4v16"/>
    """,
}


def line_icon(name: str, color: str, size: int = 20) -> QIcon:
    paths = _SVG.get(name)
    if paths is None:
        return QIcon()
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" '
        f'stroke-linecap="round" stroke-linejoin="round">{paths}</svg>'
    )
    data = QByteArray(svg.encode("utf-8"))
    if QSvgRenderer is not None:
        renderer = QSvgRenderer(data)
        image = QImage(size * 2, size * 2, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
        painter.end()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(2.0)
        return QIcon(pixmap)
    image = QImage()
    if image.loadFromData(data, "SVG"):
        return QIcon(QPixmap.fromImage(image))
    return QIcon()


def dot_icon(color: str, size: int = 8) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(0, 0, size, size)
    painter.end()
    return QIcon(pixmap)
