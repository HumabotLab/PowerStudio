"""右上只读反馈。数字只来自查询应答。"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from app.icons import IconView
from app.theme import INPUT_VOLTAGE_COLOR
from axpp.protocol import Status


_MIN_CARD_WIDTH = 230
_CARD_SPACING = 12


class _ExtremaRegion(QFrame):
    reset_requested = Signal()

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("readoutExtrema")
        self.setFixedWidth(122)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{title}：记录连接后或上次重置以来的最大值和最小值。\n双击将本项 MAX / MIN 重置为当前读数。")
        self.setAccessibleName(f"{title}历史极值，双击重置")
        self.maximum = QLabel("—")
        self.minimum = QLabel("—")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        layout.addStretch(1)
        for title, value in (("MAX", self.maximum), ("MIN", self.minimum)):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            label = QLabel(title)
            label.setObjectName("extremaTitle")
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            value.setObjectName("extremaValue")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setMinimumWidth(0)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            value.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row.addWidget(label)
            row.addWidget(value, 1)
            layout.addLayout(row)
        layout.addStretch(1)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _Readout(QFrame):
    def __init__(self, title: str, unit: str, color: str, digits: str, icon: str) -> None:
        super().__init__()
        self.setObjectName("readoutCard")
        self.setFixedHeight(120)
        self.setMinimumWidth(_MIN_CARD_WIDTH)
        self._color = color
        self._digits = digits
        self._last_value: float | None = None
        self._minimum: float | None = None
        self._maximum: float | None = None
        self._stale = False
        self._compact: bool | None = None
        self.title = QLabel(f"{title}（{unit}）")
        self.title.setObjectName("readoutTitle")
        self.title.setMinimumWidth(0)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.value = QLabel("—")
        self.value.setObjectName("readoutValue")
        self.value.setMinimumWidth(0)
        self.value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.value.installEventFilter(self)
        self._heading = QWidget()
        heading = QHBoxLayout(self._heading)
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(6)
        heading.addWidget(IconView(icon, 21, color))
        heading.addWidget(self.title, 1)
        self.extrema = _ExtremaRegion(title)
        self.extrema.reset_requested.connect(self.reset_extrema)
        self._separator = QFrame()
        self._separator.setObjectName("readoutSeparator")
        self._separator.setFixedWidth(1)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(14, 10, 12, 10)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(4)
        self._grid.setColumnStretch(0, 1)
        self._grid.addWidget(self.value, 1, 0)
        self._arrange()
        self._paint(False)

    def show_value(self, number: float, stale: bool) -> None:
        finite = math.isfinite(number)
        self.value.setText(format(number, self._digits) if finite else "—")
        if not finite:
            self._last_value = None
        elif not stale:
            self._last_value = number
            self._minimum = number if self._minimum is None else min(self._minimum, number)
            self._maximum = number if self._maximum is None else max(self._maximum, number)
            self._show_extrema()
        self._paint(stale or not finite)

    def show_blank(self) -> None:
        self.value.setText("—")
        self._last_value = self._minimum = self._maximum = None
        self._show_extrema()
        self._paint(True)

    def reset_extrema(self) -> None:
        self._minimum = self._maximum = self._last_value
        self._show_extrema()

    def _show_extrema(self) -> None:
        self.extrema.maximum.setText("—" if self._maximum is None else format(self._maximum, self._digits))
        self.extrema.minimum.setText("—" if self._minimum is None else format(self._minimum, self._digits))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        compact = self.width() < 300
        if compact == self._compact:
            return
        self._compact = compact
        for widget in (self._heading, self._separator, self.extrema):
            self._grid.removeWidget(widget)
        self._grid.addWidget(self._heading, 0, 0, 1, 3 if compact else 1)
        self._grid.addWidget(self._separator, 1 if compact else 0, 1, 1 if compact else 2, 1)
        self._grid.addWidget(self.extrema, 1 if compact else 0, 2, 1 if compact else 2, 1)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.value and event.type() == QEvent.Type.Resize:
            self._paint(self._stale)
        return super().eventFilter(watched, event)

    def _paint(self, stale: bool) -> None:
        self._stale = stale
        color = "#8B93A1" if stale else self._color
        font = QFont("Consolas")
        font.setBold(True)
        size = 46
        font.setPixelSize(size)
        while size > 18 and QFontMetrics(font).horizontalAdvance(self.value.text()) > self.value.width():
            size -= 1
            font.setPixelSize(size)
        style = (
            f"color: {color}; font-family: Consolas, 'Cascadia Mono', monospace; "
            f"font-size: {size}px; font-weight: 700;"
        )
        if self.value.styleSheet() != style:
            self.value.setStyleSheet(style)


class FeedbackPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.voltage = _Readout("输出电压", "V", "#3DDC97", ".2f", "zap")
        self.current = _Readout("输出电流", "A", "#4C9AFF", ".2f", "refresh-cw")
        self.power = _Readout("输出功率", "W", "#F5A524", ".2f", "activity")
        self.input_voltage = _Readout("输入电压", "V", INPUT_VOLTAGE_COLOR, ".2f", "zap")
        self._readouts = (self.voltage, self.current, self.power, self.input_voltage)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(_CARD_SPACING)
        self.setMinimumWidth(2 * _MIN_CARD_WIDTH + _CARD_SPACING)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._columns = 0
        self._arrange_readouts()
        self._stale = False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange_readouts()

    def _arrange_readouts(self) -> None:
        columns = 4 if self.width() >= 4 * _MIN_CARD_WIDTH + 3 * _CARD_SPACING else 2
        if columns == self._columns:
            return
        self._columns = columns
        for index, readout in enumerate(self._readouts):
            self._grid.removeWidget(readout)
            self._grid.addWidget(readout, index // columns, index % columns)
            self._grid.setColumnStretch(index, int(index < columns))

    def update_status(self, status: Status, stale: bool = False) -> None:
        self._stale = stale
        values = (status.voltage_v, status.current_a, status.power_w, status.input_voltage_v)
        for readout, value in zip(self._readouts, values):
            readout.show_value(value, stale)

    def set_stale(self, stale: bool) -> None:
        if stale == self._stale:
            return
        self._stale = stale
        for readout in self._readouts:
            readout._paint(stale or readout.value.text() == "—")

    def clear(self) -> None:
        self._stale = False
        for readout in self._readouts:
            readout.show_blank()
