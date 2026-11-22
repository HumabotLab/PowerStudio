"""带单位的工程值输入框。离开输入框只校正数字，不发送。"""

from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QToolButton, QWidget

from app.icons import CONTROL_HEIGHT, StepButton, button_icon
from axpp.protocol import Command, SHUTDOWN_LIMITS

NUMBER_BOX_WIDTH = 140


def _number_box(edit: QLineEdit, step) -> tuple[QFrame, QToolButton, QToolButton]:
    box = QFrame()
    box.setObjectName("fieldBox")
    row = QHBoxLayout(box)
    row.setContentsMargins(3, 0, 3, 0)
    row.setSpacing(0)
    buttons = []
    for direction, icon, title in ((-1, "minus", "减小"), (1, "plus", "增大")):
        button = StepButton()
        button.setObjectName("fieldStep")
        button_icon(button, icon, size=16)
        button.setFixedSize(26, 28)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setAutoRepeat(True)
        button.setToolTip(title)
        button.setAccessibleName(title)
        button.clicked.connect(lambda _checked=False, amount=direction: step(amount))
        buttons.append(button)
    row.addWidget(buttons[0])
    row.addWidget(edit, 1)
    row.addWidget(buttons[1])
    box.setFixedHeight(CONTROL_HEIGHT)
    box.setMinimumWidth(NUMBER_BOX_WIDTH)
    return box, *buttons


class EngineeringField(QWidget):
    edited = Signal()
    clamped = Signal(str)

    def __init__(
        self,
        label: str,
        command: int,
        minimum: float,
        maximum: float,
        decimals: int,
        step: float,
        unit: str,
        initial: float | None = 0,
        empty_ok: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.command = int(command)
        self.label_text = label
        self._minimum = minimum
        self._maximum = maximum
        self._protocol_max = maximum
        self._limit_message = "已按协议步进调整"
        self._decimals = decimals
        self._step = step
        self._empty_ok = empty_ok
        self._committed: float | None = None
        self._applying = False

        title = QLabel(label)
        title.setFixedWidth(84)
        self.edit = QLineEdit()
        self.edit.setAccessibleName(label)
        self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.edit.setFrame(False)
        self.edit.setMinimumWidth(0)
        self.box, self.minus_button, self.plus_button = _number_box(self.edit, self._step_by)
        unit_label = QLabel(unit)
        unit_label.setObjectName("unitLabel")
        unit_label.setFixedWidth(24)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(self.box, 1)
        layout.addWidget(unit_label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.edit.editingFinished.connect(self._finish)
        self.edit.textChanged.connect(self._refresh_dirty)
        if initial is not None:
            self.set_value(initial, commit=True)
        else:
            self.set_value(None, commit=True)

    def value(self) -> float | None:
        text = self.edit.text().strip()
        if not text:
            return None
        try:
            number = float(text)
            return number if math.isfinite(number) else None
        except ValueError:
            return None

    def _step_by(self, direction: int) -> None:
        self._finish()
        value = self.value()
        self.set_value(self._snap((self._minimum if value is None else value) + direction * self._step), commit=False)

    def set_value(self, value: float | None, commit: bool) -> None:
        self._applying = True
        if value is None:
            self.edit.clear()
        else:
            self.edit.setText(f"{value:.{self._decimals}f}")
        self._applying = False
        if commit:
            self._committed = value
        self._refresh_dirty()

    def commit(self) -> None:
        self._committed = self.value()
        self._refresh_dirty()

    def set_ceiling(self, ceiling: float) -> None:
        self._maximum = min(self._protocol_max, float(ceiling))
        value = self.value()
        if value is None or value <= self._maximum + 1e-9:
            return
        self.set_value(self._snap(value), commit=False)
        self.clamped.emit(self._limit_message)

    def is_dirty(self) -> bool:
        return self._format(self.value()) != self._format(self._committed)

    def _finish(self) -> None:
        if self._applying:
            return
        text = self.edit.text().strip()
        if not text:
            if self._empty_ok and self._committed is None:
                self._refresh_dirty()
                return
            self.set_value(self._committed, commit=False)
            return
        try:
            number = float(text)
        except ValueError:
            self.set_value(self._committed, commit=False)
            return
        if not math.isfinite(number):
            self.set_value(self._committed, commit=False)
            return
        snapped = self._snap(number)
        if number > self._maximum + 1e-9 and self._maximum < self._protocol_max - 1e-6:
            self.clamped.emit(self._limit_message)
        elif abs(snapped - number) > max(self._step * 0.2, 1e-9):
            self.clamped.emit("已按协议步进调整")
        self.set_value(snapped, commit=False)
        self.edited.emit()

    def _snap(self, number: float) -> float:
        clamped = min(self._maximum, max(self._minimum, number))
        steps = int(math.floor((clamped - self._minimum) / self._step + 0.5))
        snapped = self._minimum + steps * self._step
        if snapped > self._maximum:
            snapped = self._maximum
        if self._step >= 1:
            return float(int(round(snapped)))
        return round(snapped, self._decimals)

    def _refresh_dirty(self) -> None:
        if self._applying:
            return
        dirty = self.is_dirty()
        self.box.setProperty("dirty", dirty)
        self._repolish(self.box)
        self.edited.emit()

    def _format(self, value: float | None) -> str:
        if value is None:
            return ""
        return f"{value:.{self._decimals}f}"

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class ShutdownField(QWidget):
    """关断时间，单位固定为秒。"""

    edited = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._committed: tuple[int, int] | None = None
        self._applying = False
        title = QLabel("关断时间")
        title.setFixedWidth(84)
        self.edit = QLineEdit()
        self.edit.setAccessibleName("关断时间")
        self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.edit.setFrame(False)
        self.edit.setMinimumWidth(0)
        self.box, self.minus_button, self.plus_button = _number_box(self.edit, self._step_by)
        unit_label = QLabel("s")
        unit_label.setObjectName("unitLabel")
        unit_label.setFixedWidth(24)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(self.box, 1)
        layout.addWidget(unit_label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.edit.editingFinished.connect(self._finish)
        self.edit.textChanged.connect(self._refresh_dirty)
        self.set_value((0, 0), commit=True)

    def value(self) -> tuple[int, int] | None:
        text = self.edit.text().strip()
        if not text:
            return None
        try:
            return int(float(text)), 0
        except (ValueError, OverflowError):
            return None

    def _step_by(self, direction: int) -> None:
        self._finish()
        value = self.value()
        magnitude = (value[0] if value is not None else 0) + direction
        self.set_value((min(SHUTDOWN_LIMITS[0], max(0, magnitude)), 0), commit=False)

    def set_value(self, value: tuple[int, int] | None, commit: bool) -> None:
        self._applying = True
        if value is None:
            self.edit.clear()
        else:
            magnitude, _unit = value
            self.edit.setText(f"{int(magnitude):.1f}")
        self._applying = False
        if commit:
            self._committed = value
        self._refresh_dirty()

    def commit(self) -> None:
        self._committed = self.value()
        self._refresh_dirty()

    def is_dirty(self) -> bool:
        return self.value() != self._committed

    def _finish(self) -> None:
        if self._applying:
            return
        text = self.edit.text().strip()
        if not text:
            self.set_value(self._committed, commit=False)
            return
        try:
            magnitude = int(float(text))
        except (ValueError, OverflowError):
            self.set_value(self._committed, commit=False)
            return
        limit = SHUTDOWN_LIMITS[0]
        magnitude = min(limit, max(0, magnitude))
        self.set_value((magnitude, 0), commit=False)
        self.edited.emit()

    def _refresh_dirty(self) -> None:
        if self._applying:
            return
        self.box.setProperty("dirty", self.is_dirty())
        self.box.style().unpolish(self.box)
        self.box.style().polish(self.box)
        self.edited.emit()


def setpoint_fields() -> list[EngineeringField]:
    return [
        EngineeringField("设定电压", Command.VSET, 0, 30.00, 2, 0.01, "V", 0),
        EngineeringField("设定电流", Command.ISET, 0, 10.10, 2, 0.01, "A", 0),
        EngineeringField("延时输出", Command.DELAY, 0, 9999, 1, 1, "s", 0),
        EngineeringField("翻转时间", Command.REV, 0, 9999, 1, 1, "s", 0),
    ]


def protection_fields() -> list[EngineeringField]:
    return [
        EngineeringField("过压保护", Command.OVP, 0, 30.50, 2, 0.01, "V", 30.50),
        EngineeringField("过流保护", Command.OCP, 0, 10.50, 2, 0.01, "A", 10.50),
        EngineeringField("过功率保护", Command.OPP, 10, 310, 0, 10, "W", 310),
        EngineeringField("过温保护", Command.OTP, 60, 100, 0, 10, "℃", 80),
    ]


def list_value_fields() -> list[EngineeringField]:
    specs = [
        ("列表电压", Command.VSET, 0, 30.00, 2, 0.01, "V"),
        ("列表电流", Command.ISET, 0, 10.10, 2, 0.01, "A"),
        ("列表过压", Command.OVP, 0, 30.50, 2, 0.01, "V"),
        ("列表过流", Command.OCP, 0, 10.50, 2, 0.01, "A"),
        ("关断电流", Command.ISET, 0, 10.00, 2, 0.01, "A"),
    ]
    fields = []
    for label, command, low, high, decimals, step, unit in specs:
        # 关断电流上限是 10.00 A，步进仍按电流。用一个独立上限，编码时走列表偏移。
        field = EngineeringField(label, command, low, high, decimals, step, unit, 0)
        if label == "关断电流":
            field._maximum = 10.00
        fields.append(field)
    return fields
