"""自动化序列。表格编辑步骤，按选中行顺序执行。"""

from __future__ import annotations

import math

from PySide6.QtCore import QLocale, QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QPainter
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QToolButton,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.theme import colors
from app.icons import (ActionButton, CHECKBOX_SIZE, CONTROL_HEIGHT, StepButton,
                       button_icon, paint_checkbox, section_heading)

KIND_SET = "set"
KIND_ON = "on"
KIND_OFF = "off"

KIND_LABELS = {
    KIND_SET: "设定",
    KIND_ON: "输出开",
    KIND_OFF: "输出关",
}

# 协议：设定电压 0–30.00 V、设定电流 0–10.10 A，步进都是 0.01。
V_MAX = 30.00
I_MAX = 10.10
V_STEP = 0.01
I_STEP = 0.01
# 时长是上位机保持时间，协议没有对应字段。步进 0.1 s。
TIME_MAX = 99999.9
TIME_STEP = 0.1
ROW_MIME = "application/x-axpp-sequence-row"


class SequencePanel(QWidget):
    run_requested = Signal()
    stop_requested = Signal()
    limited = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._running = False
        self._active_row: int | None = None
        self._max_voltage = V_MAX
        self._max_current = I_MAX

        self.add_set_button = _button("添加设定", "circle-plus")
        self.add_on_button = _button("打开输出", "play", "green")
        self.add_off_button = _button("关闭输出", "square")
        self.select_all_button = _button("全选", "square-check")
        self.select_none_button = _button("取消全选", "square-dashed")
        self.delete_button = _button("删除选中", "trash")
        self.clear_button = _button("清空", "brush")
        self.run_button = ActionButton("运行选中")
        self.run_button.setObjectName("primaryAction")
        button_icon(self.run_button, "play", "white", 19)
        self.stop_button = _button("停止", "square")
        self.stop_button.setEnabled(False)
        for button in (
            self.add_set_button,
            self.add_on_button,
            self.add_off_button,
            self.select_all_button,
            self.select_none_button,
            self.delete_button,
            self.clear_button,
            self.run_button,
            self.stop_button,
        ):
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setMinimumWidth(106)

        self.loop_current = QLabel("0")
        self.loop_current.setObjectName("loopNow")
        self.loop_current.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loop_current.setMinimumWidth(70)
        self.loop_current.setFixedHeight(CONTROL_HEIGHT)
        self.loop_current.setToolTip("当前循环次数")
        self.loop_spin = LoopSpin()
        self.loop_spin.setObjectName("loopTotal")
        self.loop_spin.setRange(0, 9999)
        self.loop_spin.setSpecialValueText("∞")
        self.loop_spin.setValue(1)
        self.loop_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loop_spin.setLocale(QLocale.c())
        self.loop_spin.setToolTip("总循环次数，∞ 表示一直循环")
        self.loop_step = Stepper(self.loop_spin)
        self.loop_step.setMinimumWidth(120)
        self.loop_step.setFixedHeight(CONTROL_HEIGHT)
        slash = QLabel("/")
        slash.setObjectName("loopSlash")
        slash.setAlignment(Qt.AlignmentFlag.AlignCenter)
        slash.setFixedWidth(16)

        self.block_group = _module(
            "子序列功能块",
            [self.add_set_button, self.add_on_button],
            [self.add_off_button],
        )
        self.action_group = _module(
            "功能块操作",
            [self.select_all_button, self.select_none_button],
            [self.delete_button, self.clear_button],
        )
        self.loop_group = _module(
            "循环设定",
            [self.loop_current, slash, self.loop_step],
            [self.run_button, self.stop_button],
        )
        self.table = SequenceTable()
        self.table.setObjectName("sequenceTable")
        self.table.setHorizontalHeaderLabels(["", "序号", "类型", "电压 (V)", "电流 (A)", "时长（s）", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(190)
        self.table.horizontalHeader().setMinimumHeight(34)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header_view = self.table.horizontalHeader()
        header_view.setStretchLastSection(False)
        for index in (3, 4, 5):
            header_view.setSectionResizeMode(index, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 38)
        self.table.setColumnWidth(1, 44)
        self.table.setColumnWidth(2, 60)
        self.table.setColumnWidth(3, 112)
        self.table.setColumnWidth(4, 112)
        self.table.setColumnWidth(5, 112)
        self.table.setColumnWidth(6, 40)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.block_group)
        layout.addWidget(self.action_group)
        layout.addWidget(self.loop_group)
        layout.addWidget(self.table, 1)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.add_set_button.clicked.connect(lambda: self.add_step(KIND_SET))
        self.add_on_button.clicked.connect(lambda: self.add_step(KIND_ON))
        self.add_off_button.clicked.connect(lambda: self.add_step(KIND_OFF))
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.delete_button.clicked.connect(self.delete_checked)
        self.clear_button.clicked.connect(self.clear_rows)
        self.run_button.clicked.connect(self.run_requested.emit)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.loop_spin.valueChanged.connect(self._on_loop_edited)
        self.table.reordered.connect(self.move_step)
        self.table.horizontalHeader().toggle_requested.connect(
            lambda: self._set_all_checked(not all(data["check"].isChecked() for data in self._rows))
        )

    def add_step(self, kind: str) -> None:
        if self._running:
            return
        self._append(
            {
                "kind": kind,
                "checked": True,
                "voltage": 0.0,
                "current": 0.0,
                "seconds": 1.0,
            }
        )

    def selected_steps(self) -> list[dict]:
        steps = []
        for index, data in enumerate(self._rows):
            if not data["check"].isChecked():
                continue
            kind = data["kind"]
            step = {
                "row": index,
                "kind": kind,
                "seconds": round(max(0.0, float(data["timing"].value())), 1),
            }
            if kind == KIND_SET:
                step["voltage"] = round(min(float(data["voltage"].value()), self._max_voltage), 2)
                step["current"] = round(min(float(data["current"].value()), self._max_current), 2)
            steps.append(step)
        return steps

    def loop_count(self) -> int:
        return int(self.loop_spin.value())

    def set_loop_progress(self, current: int) -> None:
        self.loop_current.setText(str(max(0, int(current))))

    def set_limits(self, voltage: float, current: float) -> None:
        self._max_voltage = _fit_ceiling(voltage, V_STEP, V_MAX)
        self._max_current = _fit_ceiling(current, I_STEP, I_MAX)
        for data in self._rows:
            if data["kind"] != KIND_SET:
                continue
            self._apply_ceiling(data["voltage"], self._max_voltage, "电压设定不能高于保护电压")
            self._apply_ceiling(data["current"], self._max_current, "电流设定不能高于保护电流")

    def move_step(self, source: int, target: int) -> None:
        """把 source 行插到 target。target 是移动前的位置，等于行数表示放到末尾。"""
        if self._running:
            return
        count = len(self._rows)
        if source < 0 or source >= count:
            return
        target = max(0, min(int(target), count))
        if target == source or target == source + 1:
            return
        specs = self._snapshot()
        item = specs.pop(source)
        if target > source:
            target -= 1
        specs.insert(target, item)
        self._rebuild(specs)

    def set_running(self, running: bool) -> None:
        self._running = running
        self.table.set_locked(running)
        for button in (
            self.add_set_button,
            self.add_on_button,
            self.add_off_button,
            self.select_all_button,
            self.select_none_button,
            self.delete_button,
            self.clear_button,
            self.run_button,
            self.loop_step,
        ):
            button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        for data in self._rows:
            data["check"].setEnabled(not running)
            data["remove"].setEnabled(not running)
            data["timing_step"].setReadOnly(running)
            if data["kind"] == KIND_SET:
                data["voltage_step"].setReadOnly(running)
                data["current_step"].setReadOnly(running)
        if not running:
            self.set_active_row(None)

    def set_active_row(self, row: int | None) -> None:
        self._active_row = row
        palette = colors()
        for index in range(self.table.rowCount()):
            active = index == row
            for column in range(self.table.columnCount()):
                item = self.table.item(index, column)
                if item is not None:
                    item.setBackground(QBrush(QColor(palette["sequence_active"])) if active else QBrush())
                host = self.table.cellWidget(index, column)
                if host is not None:
                    host.setProperty("active", active)
                    host.style().unpolish(host)
                    host.style().polish(host)
                    host.update()

    def apply_theme(self) -> None:
        self.set_active_row(getattr(self, "_active_row", None))
        for data in self._rows:
            data["check"].update()

    def delete_checked(self) -> None:
        if self._running:
            return
        for index in range(len(self._rows) - 1, -1, -1):
            if self._rows[index]["check"].isChecked():
                self._remove_row(index)

    def clear_rows(self) -> None:
        if self._running:
            return
        while self._rows:
            self._remove_row(0)

    def _append(self, spec: dict) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        kind = spec["kind"]
        check = TickBox()
        check.setChecked(bool(spec.get("checked", True)))
        self.table.setCellWidget(row, 0, _center(check))
        number = QTableWidgetItem(str(row + 1))
        number.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        number.setFlags(Qt.ItemFlag.ItemIsEnabled)
        number.setToolTip("按住上下拖动调整顺序")
        self.table.setItem(row, 1, number)
        kind_item = QTableWidgetItem(KIND_LABELS[kind])
        kind_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        kind_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        kind_item.setToolTip("按住上下拖动调整顺序")
        self.table.setItem(row, 2, kind_item)
        if kind == KIND_SET:
            voltage = _value_spin(self._max_voltage, V_STEP, float(spec.get("voltage", 0.0)))
            current = _value_spin(self._max_current, I_STEP, float(spec.get("current", 0.0)))
            voltage_step = Stepper(voltage)
            current_step = Stepper(current)
            voltage.exceeded.connect(lambda: self.limited.emit("电压设定不能高于保护电压"))
            current.exceeded.connect(lambda: self.limited.emit("电流设定不能高于保护电流"))
        else:
            voltage = _dash()
            current = _dash()
            voltage_step = voltage
            current_step = current
        timing = _time_spin(float(spec.get("seconds", 1.0)))
        timing_step = Stepper(timing)
        self.table.setCellWidget(row, 3, _gap(voltage_step))
        self.table.setCellWidget(row, 4, _gap(current_step))
        self.table.setCellWidget(row, 5, _gap(timing_step))
        remove = _button("", "trash")
        remove.setToolTip("删除此步骤")
        remove.setAccessibleName("删除此步骤")
        remove.setObjectName("rowAction")
        remove.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.setCellWidget(row, 6, _gap(remove))
        data = {
            "kind": kind,
            "check": check,
            "voltage": voltage,
            "current": current,
            "timing": timing,
            "voltage_step": voltage_step,
            "current_step": current_step,
            "timing_step": timing_step,
            "remove": remove,
        }
        self._rows.append(data)
        check.toggled.connect(self._update_header)
        self._update_header()
        remove.clicked.connect(lambda _checked=False, item=data: self._remove_data(item))

    def _snapshot(self) -> list[dict]:
        specs = []
        for data in self._rows:
            spec = {
                "kind": data["kind"],
                "checked": data["check"].isChecked(),
                "seconds": round(max(0.0, float(data["timing"].value())), 1),
            }
            if data["kind"] == KIND_SET:
                spec["voltage"] = round(float(data["voltage"].value()), 2)
                spec["current"] = round(float(data["current"].value()), 2)
            specs.append(spec)
        return specs

    def _rebuild(self, specs: list[dict]) -> None:
        self.table.setRowCount(0)
        self._rows.clear()
        for spec in specs:
            self._append(spec)
        self._renumber()

    def _apply_ceiling(self, spin: QDoubleSpinBox, ceiling: float, message: str) -> None:
        before = float(spin.value())
        spin.setMaximum(ceiling)
        if before > ceiling + 1e-9:
            spin.setValue(ceiling)
            self.limited.emit(message)

    def _remove_data(self, data: dict) -> None:
        if self._running or data not in self._rows:
            return
        self._remove_row(self._rows.index(data))

    def _remove_row(self, index: int) -> None:
        self.table.removeRow(index)
        self._rows.pop(index)
        self._renumber()

    def _set_all_checked(self, checked: bool) -> None:
        if self._running:
            return
        for data in self._rows:
            data["check"].setChecked(checked)

    def _renumber(self) -> None:
        for index in range(self.table.rowCount()):
            item = self.table.item(index, 1)
            if item is not None:
                item.setText(str(index + 1))
                item.setToolTip("按住上下拖动调整顺序")
            kind_item = self.table.item(index, 2)
            if kind_item is not None:
                kind_item.setToolTip("按住上下拖动调整顺序")
        self._update_header()

    def _update_header(self) -> None:
        checked = sum(data["check"].isChecked() for data in self._rows)
        header = self.table.horizontalHeader()
        header.checked = bool(self._rows) and checked == len(self._rows)
        header.partial = 0 < checked < len(self._rows)
        header.viewport().update()

    def _on_loop_edited(self) -> None:
        if not self._running:
            self.set_loop_progress(0)


class SelectionHeader(QHeaderView):
    toggle_requested = Signal()

    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.checked = False
        self.partial = False

    def paintSection(self, painter, rect, index) -> None:
        painter.save()
        super().paintSection(painter, rect, index)
        painter.restore()
        if index == 0:
            paint_checkbox(painter, rect, self.checked, self.partial)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.logicalIndexAt(event.position().toPoint()) == 0:
            self.toggle_requested.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class SequenceTable(QTableWidget):
    """序号列按住后上下拖动，松手时发出插入位置。"""

    reordered = Signal(int, int)

    def __init__(self) -> None:
        super().__init__(0, 7)
        self.setHorizontalHeader(SelectionHeader())
        self._press_row = -1
        self._press_pos = QPoint()
        self._locked = False
        self.setDragEnabled(False)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setMouseTracking(True)

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        if locked:
            self.viewport().unsetCursor()

    def mousePressEvent(self, event) -> None:
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        self._press_row = index.row() if index.column() in (1, 2) else -1
        self._press_pos = pos
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._press_row = -1
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if not self._locked and not (event.buttons() & Qt.MouseButton.LeftButton):
            index = self.indexAt(pos)
            if index.column() in (1, 2) and index.row() >= 0:
                self.viewport().setCursor(Qt.CursorShape.SizeVerCursor)
            else:
                self.viewport().unsetCursor()
        if (
            not self._locked
            and self._press_row >= 0
            and event.buttons() & Qt.MouseButton.LeftButton
            and (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance()
        ):
            row = self._press_row
            self._press_row = -1
            self._drag_row(row)
            return
        super().mouseMoveEvent(event)

    def _drag_row(self, row: int) -> None:
        mime = QMimeData()
        mime.setData(ROW_MIME, str(row).encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        rect = self.visualRect(self.model().index(row, 0))
        rect.setX(0)
        rect.setWidth(self.viewport().width())
        if rect.height() > 0 and rect.width() > 0:
            drag.setPixmap(self.viewport().grab(rect))
            drag.setHotSpot(QPoint(16, rect.height() // 2))
        drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event) -> None:
        if self._locked or not event.mimeData().hasFormat(ROW_MIME):
            event.ignore()
            return
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._locked or not event.mimeData().hasFormat(ROW_MIME):
            event.ignore()
            return
        event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if self._locked or not event.mimeData().hasFormat(ROW_MIME):
            event.ignore()
            return
        source = int(bytes(event.mimeData().data(ROW_MIME)).decode("ascii"))
        target = self._insert_at(event.position().toPoint())
        event.acceptProposedAction()
        self.reordered.emit(source, target)

    def _insert_at(self, pos: QPoint) -> int:
        index = self.indexAt(pos)
        if index.row() < 0:
            return self.rowCount()
        rect = self.visualRect(index)
        if pos.y() > rect.center().y():
            return index.row() + 1
        return index.row()


class TickBox(QCheckBox):
    """带边框的方框，勾选状态能直接看出来。"""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(CHECKBOX_SIZE, CHECKBOX_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_checkbox(painter, self.rect(), self.isChecked())
        painter.end()


class Stepper(QFrame):
    """一格里的 − 数值 +，对应 VS Code 的紧凑数字框。"""

    def __init__(self, spin: QAbstractSpinBox) -> None:
        super().__init__()
        self.setObjectName("stepper")
        self.setFixedHeight(32)
        self.spin = spin
        spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        spin.setFrame(False)
        spin.setMinimumWidth(0)
        self._minus = _step_button("−")
        self._plus = _step_button("+")
        self._minus.clicked.connect(spin.stepDown)
        self._plus.clicked.connect(spin.stepUp)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._minus)
        row.addWidget(spin, 1)
        row.addWidget(self._plus)

    def setReadOnly(self, locked: bool) -> None:
        self.spin.setReadOnly(locked)
        self._minus.setEnabled(not locked)
        self._plus.setEnabled(not locked)


def _step_button(text: str) -> QToolButton:
    button = StepButton()
    button.setObjectName("stepperButton")
    button_icon(button, "minus" if text == "−" else "plus", size=14)
    button.setAccessibleName("减小" if text == "−" else "增大")
    button.setAutoRepeat(True)
    button.setAutoRaise(True)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return button


class PrecisionBox(QDoubleSpinBox):
    """步进固定。输入超过上限时发出 exceeded，数值仍会被夹住。"""

    exceeded = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._over = False
        self.setLocale(QLocale.c())
        self.setGroupSeparatorShown(False)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.lineEdit().textChanged.connect(self._watch)
        self.editingFinished.connect(self._report)

    def _watch(self, text: str) -> None:
        try:
            number = float(text.strip())
        except ValueError:
            return
        self._over = number > self.maximum() + 10 ** (-self.decimals()) / 2

    def _report(self) -> None:
        if self._over:
            self._over = False
            self.exceeded.emit()


class LoopSpin(QSpinBox):
    """到 9999 再加一次，就回到 ∞。"""

    def stepBy(self, steps: int) -> None:
        if steps > 0 and self.value() >= self.maximum():
            self.setValue(self.minimum())
            return
        super().stepBy(steps)


def _module(title: str, *rows: list[QWidget]) -> QFrame:
    frame = QFrame()
    frame.setObjectName("group")
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    outer = QVBoxLayout(frame)
    outer.setContentsMargins(12, 6, 12, 12)
    outer.setSpacing(10)
    icon = {"子序列功能块": "sliders-horizontal", "功能块操作": "settings", "循环设定": "scan"}[title]
    outer.addWidget(section_heading(title, icon))
    for widgets in rows:
        row = QHBoxLayout()
        row.setSpacing(10)
        for widget in widgets:
            row.addWidget(widget, 0 if widget.objectName() == "loopSlash" else 1)
        if len(widgets) == 1:
            row.addStretch(1)
        outer.addLayout(row)
    return frame


def _button(text: str, icon: str | None = None, tone: str = "text") -> QPushButton:
    button = ActionButton(text)
    button.setObjectName("tool")
    if icon:
        button_icon(button, icon, tone, 18)
    return button


def _value_spin(maximum: float, step: float, value: float) -> PrecisionBox:
    box = PrecisionBox()
    box.setRange(0.0, maximum)
    box.setDecimals(2)
    box.setSingleStep(step)
    box.setValue(min(max(0.0, value), maximum))
    return box


def _time_spin(value: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setLocale(QLocale.c())
    box.setGroupSeparatorShown(False)
    box.setKeyboardTracking(False)
    box.setAlignment(Qt.AlignmentFlag.AlignRight)
    box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    box.setRange(0.0, TIME_MAX)
    box.setDecimals(1)
    box.setSingleStep(TIME_STEP)
    box.setToolTip("保持时长，步进 0.1 s")
    box.setValue(min(max(0.0, value), TIME_MAX))
    return box


def _dash() -> QLabel:
    label = QLabel("—")
    label.setObjectName("minor")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


def _gap(widget: QWidget) -> QWidget:
    host = QWidget()
    host.setObjectName("sequenceCell")
    host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QHBoxLayout(host)
    layout.setContentsMargins(4, 2, 4, 2)
    layout.setSpacing(0)
    layout.addWidget(widget)
    return host


def _center(widget: QWidget) -> QWidget:
    host = QWidget()
    host.setObjectName("sequenceCell")
    host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QHBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(widget)
    return host


def _fit_ceiling(value: float, step: float, hard_max: float) -> float:
    capped = min(max(0.0, float(value)), hard_max)
    steps = math.floor(capped / step + 1e-9)
    return round(steps * step, 2)
