"""深色样式以 theme.qss 为准。浅色只替换结构色，圆角、边框和模块不变。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QColor, QPalette
_name = "dark"

INPUT_VOLTAGE_COLOR = "#A78BFA"

# 只替换界面结构色。按钮蓝、危险红、曲线色不在这里改。
_LIGHT_HEX = (
    ("#67C9F3", "#007ACC"),
    ("#181818", "#F3F3F3"),
    ("#1F1F1F", "#FFFFFF"),
    ("#252526", "#FFFFFF"),
    ("#2A2F38", "#E8E8E8"),
    ("#313131", "#FFFFFF"),
    ("#3C3C3C", "#CECECE"),
    ("#2B2B2B", "#E5E5E5"),
    ("#4A5160", "#C8C8C8"),
    ("#04395E", "#CCE8FF"),
    ("#173028", "#E5F6EE"),
    ("#3A2E14", "#FFF4E0"),
    ("#9AA3B2", "#6E6E6E"),
    ("#8B93A1", "#8A8A8A"),
    ("#C4CAD4", "#3B3B3B"),
    ("#CCCCCC", "#3B3B3B"),
    ("#3DDC97", "#0E7A45"),
    ("#F5A524", "#B86E00"),
    ("#17191D", "#F5F7FA"),
    ("#1D2025", "#F0F3F7"),
    ("#23272D", "#FFFFFF"),
    ("#292D34", "#FAFBFD"),
    ("#373C45", "#CFD6E0"),
    ("#434953", "#D0D7E2"),
    ("#4D535E", "#AEBAC9"),
    ("#EEF1F5", "#222B36"),
    ("#AAB2BE", "#566576"),
)

_DARK = {
    "activity_icon": "#FFFFFF",
    "activity_muted": "#858585",
    "activity_mark": "#FFFFFF",
    "activity_hover": (90, 93, 94, 80),
    "plot_bg": "#181818",
    "plot_fg": "#CCCCCC",
    "axis": "#2C3340",
    "axis_text": "#9AA3B2",
    "navigator_track": "#2C3036",
    "navigator_selection": "#5D8FAC",
    "export_axis": "#969FA9",
    "cursor": "background: #22262E; color: #E8EAED; border: 1px solid #343A46; padding: 4px 8px;",
    "sequence_active": "#173028",
    "sequence_grid": "#2B2B2B",
    "sequence_column_grid": "#3C3C3C",
    "sequence_idle": "#181818",
    "tick_border": "#CCCCCC",
    "tick_fill": "#1F1F1F",
    "tick_mark": "#FFFFFF",
    "caption": 0x00181818,
    "frame": 0x002B2B2B,
    "caption_text": 0x00CCCCCC,
}

_LIGHT = {
    "activity_icon": "#1F1F1F",
    "activity_muted": "#6E6E6E",
    "activity_mark": "#3B3B3B",
    "activity_hover": (0, 0, 0, 20),
    "plot_bg": "#F3F3F3",
    "plot_fg": "#3B3B3B",
    "axis": "#D0D0D0",
    "axis_text": "#6E6E6E",
    "navigator_track": "#DDE2E8",
    "navigator_selection": "#709BBE",
    "export_axis": "#667386",
    "cursor": "background: #F3F3F3; color: #3B3B3B; border: 1px solid #CECECE; padding: 4px 8px;",
    "sequence_active": "#E5F6EE",
    "sequence_grid": "#E5E5E5",
    "sequence_column_grid": "#CECECE",
    "sequence_idle": "#F3F3F3",
    "tick_border": "#3B3B3B",
    "tick_fill": "#FFFFFF",
    "tick_mark": "#FFFFFF",
    "caption": 0x00F3F3F3,
    "frame": 0x00E5E5E5,
    "caption_text": 0x003B3B3B,
}


def name() -> str:
    return _name


def use(mode: str) -> str:
    global _name
    _name = "light" if mode == "light" else "dark"
    return _name


def colors() -> dict:
    return _LIGHT if _name == "light" else _DARK


def _qss_path() -> Path:
    sibling = Path(__file__).resolve().with_name("theme.qss")
    if sibling.exists():
        return sibling
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "app" / "theme.qss"
    return sibling


def stylesheet(mode: str | None = None) -> str:
    text = _qss_path().read_text(encoding="utf-8")
    if (mode or _name) == "light":
        for source, target in _LIGHT_HEX:
            text = text.replace(source, target)
    return text


def palette(mode: str | None = None) -> QPalette:
    light = (mode or _name) == "light"
    window = "#F3F3F3" if light else "#181818"
    text = "#3B3B3B" if light else "#CCCCCC"
    base = "#FFFFFF" if light else "#313131"
    alternate = "#F3F3F3" if light else "#1F1F1F"
    button = "#F3F3F3" if light else "#313131"
    highlight = "#CCE8FF" if light else "#04395E"
    highlighted = "#3B3B3B" if light else "#FFFFFF"
    result = QPalette()
    result.setColor(QPalette.ColorRole.Window, QColor(window))
    result.setColor(QPalette.ColorRole.WindowText, QColor(text))
    result.setColor(QPalette.ColorRole.Base, QColor(base))
    result.setColor(QPalette.ColorRole.AlternateBase, QColor(alternate))
    result.setColor(QPalette.ColorRole.Text, QColor(text))
    result.setColor(QPalette.ColorRole.Button, QColor(button))
    result.setColor(QPalette.ColorRole.ButtonText, QColor(text))
    result.setColor(QPalette.ColorRole.Highlight, QColor(highlight))
    result.setColor(QPalette.ColorRole.HighlightedText, QColor(highlighted))
    result.setColor(QPalette.ColorRole.ToolTipBase, QColor(window))
    result.setColor(QPalette.ColorRole.ToolTipText, QColor(text))
    return result
