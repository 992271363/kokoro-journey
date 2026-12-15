from util.path import _program_dir
from ui.shell_theme import build_shell_qss
from ui.theme_light import MODERN_LIGHT_QSS as _LIGHT_RAW
from ui.theme_dark import MODERN_DARK_QSS as _DARK_RAW
from ui.tokens import recolor_qss

_ICONS_DIR = _program_dir().replace("\\", "/") + "/icons"


def _build_modern(raw: str, dark: bool) -> str:
    qss = recolor_qss(raw, dark).replace("__ICONS_DIR__", _ICONS_DIR)
    return qss + build_shell_qss(dark)


def _build_classic(raw: str) -> str:
    return raw.replace("__ICONS_DIR__", _ICONS_DIR)


MODERN_LIGHT_QSS = _build_modern(_LIGHT_RAW, False)
MODERN_DARK_QSS = _build_modern(_DARK_RAW, True)
CLASSIC_LIGHT_QSS = _build_classic(_LIGHT_RAW)
CLASSIC_DARK_QSS = _build_classic(_DARK_RAW)

_QSS_BY_STYLE = {
    ("modern", False): MODERN_LIGHT_QSS,
    ("modern", True): MODERN_DARK_QSS,
    ("classic", False): CLASSIC_LIGHT_QSS,
    ("classic", True): CLASSIC_DARK_QSS,
}


def qss_for(style: str, dark: bool) -> str:
    key = ("classic" if style == "classic" else "modern", bool(dark))
    return _QSS_BY_STYLE[key]
