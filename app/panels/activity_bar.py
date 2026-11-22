"""最左侧的活动栏。悬停和选中效果对齐 VS Code。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QToolButton, QVBoxLayout, QWidget

from app.theme import colors
from app.icons import paint_icon

PAGES = (
    ("control", "控制", "sliders-horizontal"),
    ("protect", "保护", "shield-check"),
    ("list", "参数列表", "list"),
    ("sequence", "序列", "layers"),
)
SETTINGS = ("settings", "设置", "settings")


class ActivityButton(QToolButton):
    def __init__(self, glyph: str, title: str) -> None:
        super().__init__()
        self.setObjectName("activityButton")
        self.setCheckable(True)
        self.setAutoExclusive(False)
        self.setToolTip(title)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(48, 48)
        self._glyph = glyph
        self.setAccessibleName(title)
        self.setMouseTracking(True)

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = colors()
        if self.underMouse():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(*palette["activity_hover"]))
            painter.drawRoundedRect(8, 6, 32, 36, 5, 5)
        if self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette["activity_mark"]))
            painter.drawRoundedRect(0, 12, 2, 24, 1, 1)
        tone = "accent" if self.isChecked() else "text" if self.underMouse() else "muted"
        paint_icon(painter, self._glyph, self.rect().adjusted(12, 12, -12, -12), tone)
        painter.end()


class ActivityBar(QFrame):
    selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("activityBar")
        self.setFixedWidth(48)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.buttons: dict[str, ActivityButton] = {}
        for page_id, title, glyph in PAGES:
            button = self._add(layout, page_id, title, glyph)
            self.buttons[page_id] = button
        layout.addStretch(1)
        page_id, title, glyph = SETTINGS
        settings = self._add(layout, page_id, title, glyph)
        self.buttons[page_id] = settings
        self.set_checked("control")

    def _add(self, layout: QVBoxLayout, page_id: str, title: str, glyph: str) -> ActivityButton:
        button = ActivityButton(glyph, title)
        button.clicked.connect(lambda _checked=False, page=page_id: self.selected.emit(page))
        layout.addWidget(button)
        return button

    def set_checked(self, page_id: str | None) -> None:
        for key, button in self.buttons.items():
            button.setChecked(key == page_id)
            button.update()

    def apply_theme(self) -> None:
        for button in self.buttons.values():
            button.update()
