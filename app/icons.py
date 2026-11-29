"""Theme-aware Lucide SVG rendering, bundled for offline use."""

from functools import lru_cache

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QStyle, QStyleOptionButton, QStyleOptionToolButton,
                               QStylePainter, QToolButton, QWidget)

from app.lucide_data import SVG_ICONS
from app.theme import name as theme_name

CONTROL_HEIGHT = 34
CHECKBOX_SIZE = 18


class _PressFeedback:
    """A short inset motion shared by push buttons and numeric step buttons."""

    def _init_feedback(self) -> None:
        self._press_amount = 0.0
        self._release_pending = False
        self._press_animation = QVariantAnimation(self)
        self._press_animation.setDuration(85)
        self._press_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._press_animation.valueChanged.connect(self._press_frame)
        self._press_animation.finished.connect(self._finish_feedback)
        self.pressed.connect(lambda: self._animate_press(1.0))
        self.released.connect(self._release_feedback)

    def _animate_press(self, target: float) -> None:
        self._release_pending = False
        self._press_animation.stop()
        self._press_animation.setStartValue(self._press_amount)
        self._press_animation.setEndValue(target)
        self._press_animation.start()

    def _release_feedback(self) -> None:
        # Let even a quick click visibly reach the inset state before returning.
        if self._press_amount < 0.99 and self._press_animation.endValue() == 1.0:
            self._release_pending = True
        else:
            self._animate_press(0.0)

    def _finish_feedback(self) -> None:
        if self._release_pending:
            self._animate_press(0.0)

    def _press_frame(self, value: float) -> None:
        self._press_amount = float(value)
        self.update()

    def _paint_feedback(self, tool: bool = False) -> None:
        option = QStyleOptionToolButton() if tool else QStyleOptionButton()
        self.initStyleOption(option)
        painter = QStylePainter(self)
        painter.translate(0, self._press_amount * 1.2)
        inset = round(self._press_amount)
        option.rect.adjust(inset, 0, -inset, -inset)
        if tool:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
        else:
            painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        painter.end()


class ActionButton(_PressFeedback, QPushButton):
    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._init_feedback()
        self.setFixedHeight(CONTROL_HEIGHT)

    def paintEvent(self, event) -> None:
        self._paint_feedback()


class StepButton(_PressFeedback, QToolButton):
    def __init__(self) -> None:
        super().__init__()
        self._init_feedback()

    def paintEvent(self, event) -> None:
        self._paint_feedback(tool=True)


def icon_color(tone: str) -> str:
    light = theme_name() == "light"
    return {
        "accent": "#007ACC" if light else "#67C9F3",
        "text": "#3B3B3B" if light else "#CCCCCC",
        "muted": "#6E6E6E" if light else "#858585",
        "white": "#FFFFFF",
        "green": "#0E7A45" if light else "#39D778",
        "amber": "#B86E00" if light else "#F5A524",
    }.get(tone, tone)


@lru_cache(maxsize=128)
def _renderer(name: str, color: str) -> QSvgRenderer:
    return QSvgRenderer(SVG_ICONS[name].replace('currentColor', color).encode())


def paint_icon(painter: QPainter, name: str, rect: QRectF, tone: str = "text") -> None:
    _renderer(name, icon_color(tone)).render(painter, QRectF(rect))


def paint_checkbox(painter: QPainter, rect, checked: bool, partial: bool = False) -> None:
    box = QRectF(rect.x() + (rect.width() - CHECKBOX_SIZE) / 2,
                 rect.y() + (rect.height() - CHECKBOX_SIZE) / 2, CHECKBOX_SIZE, CHECKBOX_SIZE)
    paint_icon(painter, "square-check" if checked else "square", box,
               "accent" if checked or partial else "text")
    if partial:
        paint_icon(painter, "minus", box.adjusted(4, 4, -4, -4), "accent")


class FilledCheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            option = QStyleOptionButton()
            self.initStyleOption(option)
            rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
            painter = QPainter(self)
            paint_icon(painter, "check", QRectF(rect).adjusted(1, 1, -1, -1), "white")
            painter.end()


class LucideEngine(QIconEngine):
    def __init__(self, name: str, tone: str) -> None:
        super().__init__()
        self.name, self.tone = name, tone

    def clone(self):
        return LucideEngine(self.name, self.tone)

    def paint(self, painter, rect, mode, state):
        paint_icon(painter, self.name, rect, "muted" if mode == QIcon.Mode.Disabled else self.tone)

    def pixmap(self, size, mode, state):
        result = QPixmap(size)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        self.paint(painter, result.rect(), mode, state)
        painter.end()
        return result


def lucide_icon(name: str, tone: str = "text") -> QIcon:
    return QIcon(LucideEngine(name, tone))


def button_icon(button: QPushButton, name: str, tone: str = "text", size: int = 18) -> None:
    button.setIcon(lucide_icon(name, tone))
    button.setIconSize(QSize(size, size))
    button.setCursor(Qt.CursorShape.PointingHandCursor)


class LucideComboBox(QComboBox):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(CONTROL_HEIGHT)
        self.setStyleSheet("QComboBox::down-arrow { image: none; }")

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        paint_icon(painter, "chevron-down", QRectF(self.width() - 26, (self.height() - 18) / 2, 18, 18),
                   "text" if self.isEnabled() else "muted")
        painter.end()


class IconView(QWidget):
    def __init__(self, name: str, size: int = 24, tone: str = "accent") -> None:
        super().__init__()
        self.name, self.tone = name, tone
        self.setFixedSize(size, size)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_icon(painter, self.name, self.rect(), self.tone)
        painter.end()


class HelpIcon(QWidget):
    """A quiet information glyph with hover help."""

    def __init__(self, title: str, instructions: str) -> None:
        super().__init__()
        self.setFixedSize(22, 22)
        self.setAccessibleName(title)
        self.setAccessibleDescription(instructions)
        self.setToolTip(f"{title}\n{instructions}")

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_icon(painter, "info", QRectF(3, 3, 16, 16), "text" if self.underMouse() else "muted")
        painter.end()


def section_heading(text: str, icon: str, *, page: bool = False) -> QFrame:
    frame = QFrame()
    frame.setObjectName("pageHeading" if page else "sectionHeader")
    row = QHBoxLayout(frame)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    row.addWidget(IconView(icon, 24 if page else 20))
    label = QLabel(text)
    label.setObjectName("pageTitle" if page else "section")
    row.addWidget(label, 1)
    frame.setFixedHeight(44 if page else 32)
    return frame
