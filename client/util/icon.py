from pathlib import Path
from PySide6.QtGui import QIcon, QPixmap, QImage
import win32gui

_icon_cache: dict[str, QIcon] = {}

def get_exe_icon(exe_path: str) -> QIcon:
    if not exe_path:
        return QIcon()
    cached = _icon_cache.get(exe_path)
    if cached is not None:
        return cached
    if not Path(exe_path).exists():
        _icon_cache[exe_path] = QIcon()
        return QIcon()
    try:
        large, small = win32gui.ExtractIconEx(exe_path, 0)
        icon = QIcon()
        # 优先加入大图标（悬浮窗放大显示时更清晰），再补小图标作后备尺寸
        if large:
            icon.addPixmap(QPixmap.fromImage(QImage.fromHICON(large[0])))
            for h in large:
                win32gui.DestroyIcon(h)
        if small:
            icon.addPixmap(QPixmap.fromImage(QImage.fromHICON(small[0])))
            for h in small:
                win32gui.DestroyIcon(h)
    except Exception:
        icon = QIcon()
    _icon_cache[exe_path] = icon
    return icon
