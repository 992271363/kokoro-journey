from __future__ import annotations

import re
from typing import Dict


LIGHT: Dict[str, str] = {
    "bg": "#F7F5F3",
    "sidebar": "#F2EEEC",
    "surface": "#FFFFFF",
    "surface_alt": "#FBFAF9",
    "surface_hover": "#F6F1EF",
    "border": "#E8E2DF",
    "border_strong": "#D6CECA",
    "text": "#1F1B1C",
    "text_soft": "#5F585A",
    "muted": "#6F686A",
    "muted_soft": "#958C8E",
    "accent": "#B84C63",
    "accent_hover": "#A33F55",
    "accent_pressed": "#8F3449",
    "accent_soft": "#FBEAEE",
    "accent_text": "#B84C63",
    "accent_fg": "#FFFFFF",
    "selection": "#F5DFE5",
    "selection_strong": "#F2CBD5",
    "success": "#2F6F52",
    "warning": "#A86412",
    "danger": "#B23A3A",
    "danger_hover": "#9E3030",
    "tooltip_bg": "#241E20",
    "tooltip_text": "#F9F4F5",
}

DARK: Dict[str, str] = {
    "bg": "#141213",
    "sidebar": "#181516",
    "surface": "#1D191A",
    "surface_alt": "#221E1F",
    "surface_hover": "#2A2426",
    "border": "#332C2E",
    "border_strong": "#493F42",
    "text": "#F5F1F2",
    "text_soft": "#D8D0D2",
    "muted": "#A79FA1",
    "muted_soft": "#7C7275",
    "accent": "#B84C63",
    "accent_hover": "#C85C72",
    "accent_pressed": "#A33F55",
    "accent_soft": "#3A2328",
    "accent_text": "#E58A9C",
    "accent_fg": "#FFFFFF",
    "selection": "#3A2328",
    "selection_strong": "#4A2A31",
    "success": "#6FBF97",
    "warning": "#D9A441",
    "danger": "#E06B6B",
    "danger_hover": "#F07C7C",
    "tooltip_bg": "#2A2426",
    "tooltip_text": "#F5F1F2",
}

_LEGACY_LIGHT = {
    "#20a4f3": "#B84C63",
    "#2563eb": "#A33F55",
    "#1d4ed8": "#8F3449",
    "#dbeafe": "#F5DFE5",
    "#bfdbfe": "#F2CBD5",
    "#eff6ff": "#FBEAEE",
    "#f7f7f8": "#F7F5F3",
    "#f4f4f5": "#F3EFED",
    "#e4e4e7": "#E8E2DF",
    "#d4d4d8": "#D6CECA",
    "#a1a1aa": "#958C8E",
    "#18181b": "#1F1B1C",
    "#52525b": "#5F585A",
    "#71717a": "#6F686A",
    "#fafafa": "#FBFAF9",
    "#cbd5e1": "#A79FA1",
    "#16a34a": "#2F6F52",
    "#ef4444": "#B23A3A",
    "#dc2626": "#9E3030",
}

_LEGACY_DARK = {
    "#0f172a": "#141213",
    "#0b1220": "#141213",
    "#1e293b": "#1D191A",
    "#334155": "#332C2E",
    "#475569": "#493F42",
    "#64748b": "#7C7275",
    "#94a3b8": "#A79FA1",
    "#f1f5f9": "#F5F1F2",
    "#e2e8f0": "#D8D0D2",
    "#3b82f6": "#B84C63",
    "#2563eb": "#C85C72",
    "#1d4ed8": "#A33F55",
    "#1e3a5f": "#3A2328",
    "#a7f3d0": "#E58A9C",
    "#047857": "#8F3449",
    "#6ee7b7": "#6FBF97",
}

_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def palette_for(dark: bool) -> Dict[str, str]:
    return dict(DARK if dark else LIGHT)


def recolor_qss(qss: str, dark: bool) -> str:
    mapping = _LEGACY_DARK if dark else _LEGACY_LIGHT

    def repl(match: re.Match) -> str:
        return mapping.get(match.group(0).lower(), match.group(0))

    return _HEX.sub(repl, qss)
