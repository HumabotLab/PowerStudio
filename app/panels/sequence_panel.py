"""自动化序列。表格编辑步骤，按选中行顺序执行。"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QLocale, QMimeData, QPoint, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QPainter
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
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
from app.icons import (ActionButton, CHECKBOX_SIZE, CONTROL_HEIGHT, FilledCheckBox, IconView, LucideComboBox, StepButton,
                       button_icon, lucide_icon, paint_checkbox, section_heading)

KIND_SET = "set"
KIND_ON = "on"
KIND_OFF = "off"
KIND_WAIT = "wait"

KIND_LABELS = {
    KIND_SET: "参数设定",
    KIND_ON: "开启输出",
    KIND_OFF: "关闭输出",
    KIND_WAIT: "延时等待",
}
KIND_ICONS = {KIND_SET: ("sliders-horizontal", "accent"), KIND_ON: ("power", "green"),
              KIND_OFF: ("power", "#E5484D"), KIND_WAIT: ("clock", "amber")}

# 协议：设定电压 0–30.00 V、设定电流 0–10.10 A，步进都是 0.01。
V_MAX = 30.00
I_MAX = 10.10
V_STEP = 0.01
I_STEP = 0.01
# 时长是上位机保持时间，协议没有对应字段。
TIME_MAX = 99999.9
TIME_STEP = 0.01
ROW_MIME = "application/x-axpp-sequence-row"
SEQUENCE_CONTENT_WIDTH = 490
MAX_SEQUENCE_GROUPS = 100


class SequencePanel(QWidget):
    run_requested = Signal()
    stop_requested = Signal()
    limited = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[dict] = []
        self._running = False
        self._active_row: int | None = None
        self._selected_row: int | None = None
        self._max_voltage = V_MAX
        self._max_current = I_MAX
        self._sequence_index = 0
        self._sequences = [([], 1, False, False) for _ in range(5)]

        self.add_set_button = _button("添加设定", "circle-plus")
        self.add_on_button = _button("打开输出", "play", "green")
        self.add_off_button = _button("关闭输出", "square")
        self.select_all_button = _button("全选", "square-check")
        self.select_none_button = _button("取消全选", "square-dashed")
        self.delete_button = _button("删除", "trash")
        self.clear_button = _button("清空", "brush")
        self.run_button = _button("运行选中", "play", "white")
        self.run_button.setObjectName("sequenceRun")
        self.run_button.setToolTip("运行勾选的步骤")
        self.stop_button = _button("停止", "square", "white")
        self.stop_button.setObjectName("sequenceStop")
        self.stop_button.setEnabled(False)
        for button in (self.run_button, self.stop_button):
            button.setFixedWidth(108)
        for button in (self.add_set_button, self.add_on_button, self.add_off_button,
                       self.select_all_button, self.select_none_button, self.clear_button):
            button.setParent(self)
            button.hide()

        self.sequence_picker = LucideComboBox()
        self.sequence_picker.setPlaceholderText("暂无序列组")
        self.sequence_picker.addItems([f"序列 {index}" for index in range(len(self._sequences))])
        self.sequence_picker.setCurrentIndex(self._sequence_index)
        self.sequence_picker.setMaxVisibleItems(14)
        self.sequence_picker.setFixedWidth(128)
        self.sequence_picker.setAccessibleName("选择序列")
        self.group_button = _button("", "ellipsis-vertical")
        self.group_button.setToolTip("管理序列组（最多 100 组）")
        self.group_button.setAccessibleName("管理序列组")
        group_menu = QMenu(self.group_button)
        self.add_group_action = group_menu.addAction(lucide_icon("plus"), "添加序列组")
        self.rename_group_action = group_menu.addAction(lucide_icon("pencil"), "重命名当前组…")
        self.delete_group_action = group_menu.addAction(lucide_icon("trash"), "删除当前组…")
        self.group_button.setMenu(group_menu)
        self.add_button = _button("添加步骤", "plus")
        self.copy_button = _button("复制", "copy")
        self.up_button = _button("", "arrow-up")
        self.down_button = _button("", "arrow-down")
        for button, label in ((self.add_button, "添加步骤"),
                              (self.copy_button, "复制勾选的步骤"), (self.delete_button, "删除勾选的步骤"),
                              (self.up_button, "上移步骤（表格选中行优先）"),
                              (self.down_button, "下移步骤（表格选中行优先）")):
            button.setToolTip(label)
            button.setAccessibleName(label)
        for button in (self.group_button, self.up_button, self.down_button):
            button.setFixedWidth(32)
            button.setObjectName("sequenceIconAction")
        self.add_button.setFixedWidth(92)
        self.copy_button.setFixedWidth(66)
        self.delete_button.setFixedWidth(66)
        add_menu = QMenu(self.add_button)
        for kind, label in KIND_LABELS.items():
            icon, tone = KIND_ICONS[kind]
            action = add_menu.addAction(lucide_icon(icon, tone), label)
            action.triggered.connect(lambda _checked=False, step=kind: self.add_step(step))
        self.add_button.setMenu(add_menu)

        self.toolbar = QFrame()
        self.toolbar.setObjectName("sequenceToolbar")
        toolbar = QHBoxLayout(self.toolbar)
        toolbar.setContentsMargins(5, 6, 5, 6)
        toolbar.setSpacing(5)
        toolbar.addWidget(self.sequence_picker)
        for button in (self.group_button, self.add_button, self.copy_button,
                       self.delete_button, self.up_button, self.down_button):
            toolbar.addWidget(button)
        toolbar.addStretch()

        self.loop_current = QLabel("0")
        self.loop_current.setObjectName("loopNow")
        self.loop_current.setAlignment(Qt.AlignmentFlag.AlignCenter)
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
        for control in (self.loop_current, self.loop_step):
            control.setFixedSize(112, CONTROL_HEIGHT)
        slash = QLabel("/")
        slash.setObjectName("loopSlash")
        slash.setAlignment(Qt.AlignmentFlag.AlignCenter)
        slash.setFixedWidth(16)

        self.stop_output_on_completion = FilledCheckBox("执行完成后自动停止输出")
        self.stop_on_output_loss = FilledCheckBox("输出异常关闭后停止序列")
        self.stop_on_output_loss.setToolTip("输出从开启变为关闭且序列未主动关闭输出时停止运行")
        self.loop_group = QFrame()
        self.loop_group.setObjectName("sequenceSettings")
        settings = QVBoxLayout(self.loop_group)
        settings.setContentsMargins(12, 6, 12, 11)
        settings.setSpacing(6)
        settings.addWidget(section_heading("序列设置", "circle-check"))
        separator = QFrame()
        separator.setObjectName("sequenceDivider")
        separator.setFixedHeight(1)
        settings.addWidget(separator)
        loop = QHBoxLayout()
        loop.setSpacing(6)
        loop.addWidget(QLabel("循环次数"))
        for widget in (self.loop_current, slash, self.loop_step):
            loop.addWidget(widget)
        loop.addStretch()
        settings.addLayout(loop)
        settings.addWidget(self.stop_output_on_completion)
        settings.addWidget(self.stop_on_output_loss)
        self.table = SequenceTable()
        self.table.setObjectName("sequenceTable")
        self.table.setHorizontalHeaderLabels(["", "序号", "类型", "电压 (V)", "电流 (A)", "时间 (s)", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setMinimumHeight(34)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalScrollBar().rangeChanged.connect(lambda *_: self.table.updateGeometry())
        header_view = self.table.horizontalHeader()
        header_view.setStretchLastSection(False)
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header_view.setMinimumSectionSize(28)
        column_widths = (28, 40, 132, 62, 62, 68)
        operations_width = SEQUENCE_CONTENT_WIDTH - 2 * self.table.frameWidth() - sum(column_widths)
        for index, width in enumerate((*column_widths, operations_width)):
            self.table.setColumnWidth(index, width)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.loop_group)
        execution = QHBoxLayout()
        execution.setSpacing(8)
        execution.addWidget(self.run_button)
        execution.addWidget(self.stop_button)
        execution.addStretch()
        layout.addLayout(execution)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.table, 1, Qt.AlignmentFlag.AlignTop)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        self.add_set_button.clicked.connect(lambda: self.add_step(KIND_SET))
        self.add_on_button.clicked.connect(lambda: self.add_step(KIND_ON))
        self.add_off_button.clicked.connect(lambda: self.add_step(KIND_OFF))
        self.select_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.delete_button.clicked.connect(self.delete_checked)
        self.clear_button.clicked.connect(self.clear_rows)
        self.sequence_picker.currentIndexChanged.connect(self._switch_sequence)
        self.add_group_action.triggered.connect(self._add_sequence)
        self.rename_group_action.triggered.connect(self._rename_sequence)
        self.delete_group_action.triggered.connect(self._delete_sequence)
        self.copy_button.clicked.connect(self._copy_checked)
        self.up_button.clicked.connect(lambda: self._move_selection(-1))
        self.down_button.clicked.connect(lambda: self._move_selection(1))
        self.run_button.clicked.connect(self.run_requested.emit)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.loop_spin.valueChanged.connect(self._on_loop_edited)
        self.table.reordered.connect(self.move_step)
        self.table.itemSelectionChanged.connect(self._update_table_selection)
        self.table.horizontalHeader().toggle_requested.connect(
            lambda: self._set_all_checked(not all(data["check"].isChecked() for data in self._rows))
        )
        self._update_group_controls()
        self._update_header()

    def _switch_sequence(self, index: int) -> None:
        if self._running:
            with QSignalBlocker(self.sequence_picker):
                self.sequence_picker.setCurrentIndex(self._sequence_index)
            return
        if self._sequence_index >= 0:
            self._sequences[self._sequence_index] = (self._snapshot(), self.loop_count(),
                                                     self.stop_output_on_completion.isChecked(),
                                                     self.stop_on_output_loss.isChecked())
        self._load_sequence(index)

    def _load_sequence(self, index: int) -> None:
        self._sequence_index = index
        steps, loops, stop_output, stop_on_loss = self._sequences[index] if index >= 0 else ([], 1, False, False)
        self._rebuild(steps)
        self.loop_spin.setValue(loops)
        self.set_loop_progress(0)
        self.stop_output_on_completion.setChecked(stop_output)
        self.stop_on_output_loss.setChecked(stop_on_loss)
        self._update_group_controls()

    def _add_sequence(self) -> None:
        if self._running or len(self._sequences) >= MAX_SEQUENCE_GROUPS:
            return
        names = {self.sequence_picker.itemText(index) for index in range(self.sequence_picker.count())}
        name = next(f"序列 {number}" for number in range(MAX_SEQUENCE_GROUPS) if f"序列 {number}" not in names)
        self._sequences.append(([], 1, False, False))
        self.sequence_picker.addItem(name)
        self.sequence_picker.setCurrentIndex(len(self._sequences) - 1)

    def _rename_sequence(self) -> None:
        if self._running or self._sequence_index < 0:
            return
        name, confirmed = QInputDialog.getText(self, "重命名序列", "名称", text=self.sequence_picker.currentText())
        if confirmed and name.strip():
            self.sequence_picker.setItemText(self._sequence_index, name.strip()[:24])

    def _delete_sequence(self) -> None:
        index = self._sequence_index
        if self._running or index < 0:
            return
        name = self.sequence_picker.currentText()
        answer = QMessageBox.question(self, "删除序列组", f"删除「{name}」及其步骤和设置？",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._sequences.pop(index)
        next_index = min(index, len(self._sequences) - 1)
        with QSignalBlocker(self.sequence_picker):
            self.sequence_picker.removeItem(index)
            self.sequence_picker.setCurrentIndex(next_index)
        self._load_sequence(next_index)

    def _update_group_controls(self) -> None:
        has_group = self._sequence_index >= 0
        editable = has_group and not self._running
        for control in (self.add_set_button, self.add_on_button, self.add_off_button,
                        self.select_all_button, self.select_none_button, self.clear_button, self.run_button,
                        self.add_button, self.loop_step, self.stop_output_on_completion, self.stop_on_output_loss,
                        self.rename_group_action, self.delete_group_action):
            control.setEnabled(editable)
        self.sequence_picker.setEnabled(not self._running and bool(self._sequences))
        self.group_button.setEnabled(not self._running)
        self.add_group_action.setEnabled(not self._running and len(self._sequences) < MAX_SEQUENCE_GROUPS)

    def _copy_checked(self) -> None:
        if self._running:
            return
        specs = []
        for spec in self._snapshot():
            specs.append(spec)
            if spec["checked"]:
                specs.append(spec.copy())
        self._rebuild(specs)

    def _move_checked(self, direction: int) -> None:
        if self._running:
            return
        specs = self._snapshot()
        indices = range(1, len(specs)) if direction < 0 else range(len(specs) - 2, -1, -1)
        for index in indices:
            other = index + direction
            if specs[index]["checked"] and not specs[other]["checked"]:
                specs[index], specs[other] = specs[other], specs[index]
        self._rebuild(specs)

    def _move_selection(self, direction: int) -> None:
        if self._selected_row is None:
            self._move_checked(direction)
        else:
            self.move_step(self._selected_row, self._selected_row + (-1 if direction < 0 else 2))

    def add_step(self, kind: str) -> None:
        if self._running or self._sequence_index < 0 or kind not in KIND_LABELS:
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
                "seconds": data["timing"].value(),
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
        self.table.selectRow(target)
        self.table.scrollToItem(self.table.item(target, 1))

    def set_running(self, running: bool) -> None:
        self._running = running
        self.table.set_locked(running)
        self._update_group_controls()
        self.stop_button.setEnabled(running)
        for data in self._rows:
            for control in ("check", "remove", "copy"):
                data[control].setEnabled(not running)
            data["timing"].setReadOnly(running)
            if data["kind"] == KIND_SET:
                data["voltage"].setReadOnly(running)
                data["current"].setReadOnly(running)
        self._update_header()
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
        item = self.table.item(row, 1) if row is not None else None
        if item is not None:
            self.table.scrollToItem(item)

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
        selection = _center(check)
        selection.setProperty("sequenceMarker", True)
        self.table.setCellWidget(row, 0, selection)
        number = QTableWidgetItem(str(row + 1))
        number.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        number.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        number.setToolTip("按住上下拖动调整顺序")
        self.table.setItem(row, 1, number)
        label = KIND_LABELS[kind]
        kind_item = QTableWidgetItem()
        kind_item.setData(Qt.ItemDataRole.AccessibleTextRole, label)
        icon, tone = KIND_ICONS[kind]
        kind_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        kind_item.setToolTip("按住上下拖动调整顺序")
        self.table.setItem(row, 2, kind_item)
        kind_cell = _gap()
        kind_cell.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        kind_layout = kind_cell.layout()
        kind_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        kind_layout.setSpacing(6)
        kind_layout.addWidget(IconView(icon, 16, tone))
        kind_layout.addWidget(QLabel(label))
        self.table.setCellWidget(row, 2, kind_cell)
        if kind == KIND_SET:
            voltage = _value_spin(self._max_voltage, V_STEP, float(spec.get("voltage", 0.0)))
            current = _value_spin(self._max_current, I_STEP, float(spec.get("current", 0.0)))
            voltage.exceeded.connect(lambda: self.limited.emit("电压设定不能高于保护电压"))
            current.exceeded.connect(lambda: self.limited.emit("电流设定不能高于保护电流"))
        else:
            voltage = _dash()
            current = _dash()
        timing = _time_spin(float(spec.get("seconds", 1.0)))
        self.table.setCellWidget(row, 3, _gap(voltage))
        self.table.setCellWidget(row, 4, _gap(current))
        self.table.setCellWidget(row, 5, _gap(timing))
        actions = _gap()
        actions.setProperty("sequenceActions", True)
        copy = _row_button(actions, "copy", "复制此步骤")
        remove = _row_button(actions, "trash", "删除此步骤")
        self.table.setCellWidget(row, 6, actions)
        data = {
            "kind": kind,
            "check": check,
            "voltage": voltage,
            "current": current,
            "timing": timing,
            "copy": copy,
            "remove": remove,
        }
        self._rows.append(data)
        check.toggled.connect(self._update_header)
        self._update_header()
        copy.clicked.connect(lambda: self._copy_row(data))
        remove.clicked.connect(lambda _checked=False, item=data: self._remove_data(item))

    def _copy_row(self, data: dict) -> None:
        if self._running or data not in self._rows:
            return
        index = self._rows.index(data)
        specs = self._snapshot()
        specs.insert(index + 1, specs[index].copy())
        self._rebuild(specs)

    def _snapshot(self) -> list[dict]:
        specs = []
        for data in self._rows:
            spec = {
                "kind": data["kind"],
                "checked": data["check"].isChecked(),
                "seconds": data["timing"].value(),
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
        self._update_header()

    def _update_header(self) -> None:
        checked = sum(data["check"].isChecked() for data in self._rows)
        header = self.table.horizontalHeader()
        header.checked = bool(self._rows) and checked == len(self._rows)
        header.partial = 0 < checked < len(self._rows)
        header.viewport().update()
        for button in (self.copy_button, self.delete_button):
            button.setEnabled(bool(checked) and not self._running)
        self._update_move_buttons()
        self.table.updateGeometry()

    def _update_table_selection(self) -> None:
        rows = self.table.selectionModel().selectedRows(1)
        previous = self._selected_row
        self._selected_row = rows[0].row() if rows else None
        for row in {previous, self._selected_row}:
            if row is None or row >= self.table.rowCount():
                continue
            for column in range(self.table.columnCount()):
                host = self.table.cellWidget(row, column)
                if host is not None:
                    host.setProperty("selectedRow", row == self._selected_row)
                    host.style().unpolish(host)
                    host.style().polish(host)
                    host.update()
        self._update_move_buttons()

    def _update_move_buttons(self) -> None:
        if self._selected_row is not None:
            can_move_up = self._selected_row > 0
            can_move_down = self._selected_row < self.table.rowCount() - 1
        else:
            checked = [data["check"].isChecked() for data in self._rows]
            can_move_up = any(not above and below for above, below in zip(checked, checked[1:]))
            can_move_down = any(above and not below for above, below in zip(checked, checked[1:]))
        self.up_button.setEnabled(can_move_up and not self._running)
        self.down_button.setEnabled(can_move_down and not self._running)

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
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setDragEnabled(False)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setMouseTracking(True)
        self._insertion_line = QFrame(self.viewport())
        self._insertion_line.setObjectName("sequenceInsertionLine")
        self._insertion_line.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._insertion_line.hide()

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        if locked:
            self.clearSelection()
            self.viewport().unsetCursor()
            self._insertion_line.hide()
        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection if locked
                              else QTableWidget.SelectionMode.SingleSelection)

    def setCellWidget(self, row, column, widget) -> None:
        super().setCellWidget(row, column, widget)
        if widget is not None:
            for control in [widget, *widget.findChildren(QWidget)]:
                control.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if (event.type() == QEvent.Type.MouseButtonPress and not getattr(self, "_locked", True)
                and event.button() == Qt.MouseButton.LeftButton and isinstance(watched, QWidget)
                and self.viewport().isAncestorOf(watched)):
            row = self.rowAt(watched.mapTo(self.viewport(), event.position().toPoint()).y())
            if row >= 0:
                self.selectRow(row)
        return super().eventFilter(watched, event)

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self._height_for_rows(self.rowCount()))

    def minimumSizeHint(self) -> QSize:
        return QSize(super().minimumSizeHint().width(), self._height_for_rows(min(2, self.rowCount())))

    def _height_for_rows(self, rows: int) -> int:
        header = self.horizontalHeader()
        bar = self.horizontalScrollBar()
        return (max(header.minimumHeight(), header.sizeHint().height()) +
                rows * self.verticalHeader().defaultSectionSize() +
                (bar.sizeHint().height() if rows and bar.maximum() else 0) + 2 * self.frameWidth())

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        palette = colors()
        painter.setPen(QColor(palette["sequence_grid"]))
        row = self.rowAt(event.rect().top())
        while 0 <= row < self.rowCount():
            y = self.rowViewportPosition(row) + self.rowHeight(row) - 1
            if y > event.rect().bottom():
                break
            painter.drawLine(event.rect().left(), y, event.rect().right(), y)
            row += 1
        painter.setPen(QColor(palette["sequence_column_grid"]))
        for column in range(self.columnCount() - 1):
            x = self.columnViewportPosition(column) + self.columnWidth(column) - 1
            painter.drawLine(x, event.rect().top(), x, event.rect().bottom())
        painter.end()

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
        self._insertion_line.hide()

    def dragEnterEvent(self, event) -> None:
        if self._locked or not event.mimeData().hasFormat(ROW_MIME):
            event.ignore()
            return
        self._show_insertion_line(self._insert_at(event.position().toPoint()))
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._locked or not event.mimeData().hasFormat(ROW_MIME):
            event.ignore()
            return
        self._show_insertion_line(self._insert_at(event.position().toPoint()))
        event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._insertion_line.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._insertion_line.hide()
        if self._locked or not event.mimeData().hasFormat(ROW_MIME):
            event.ignore()
            return
        source = int(bytes(event.mimeData().data(ROW_MIME)).decode("ascii"))
        target = self._insert_at(event.position().toPoint())
        event.acceptProposedAction()
        self.reordered.emit(source, target)

    def _insert_at(self, pos: QPoint) -> int:
        row = self.rowAt(pos.y())
        if row < 0:
            return self.rowCount()
        return row + int(pos.y() - self.rowViewportPosition(row) >= self.rowHeight(row) / 2)

    def _show_insertion_line(self, target: int) -> None:
        row = min(target, self.rowCount() - 1)
        y = self.rowViewportPosition(row) if row >= 0 else 0
        if row >= 0 and target == self.rowCount():
            y += self.rowHeight(row)
        viewport = self.viewport()
        self._insertion_line.setGeometry(0, max(0, min(y - 1, viewport.height() - 3)), viewport.width(), 3)
        self._insertion_line.show()
        self._insertion_line.raise_()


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


def _button(text: str, icon: str | None = None, tone: str = "text") -> QPushButton:
    button = ActionButton(text)
    button.setObjectName("tool")
    if icon:
        button_icon(button, icon, tone, 18)
    return button


def _row_button(host: QWidget, icon: str, label: str) -> QPushButton:
    button = _button("", icon)
    button.setObjectName("rowAction")
    button.setFixedSize(22, 24)
    button.setIconSize(QSize(15, 15))
    button.setToolTip(label)
    button.setAccessibleName(label)
    host.layout().addWidget(button)
    return button


def _value_spin(maximum: float, step: float, value: float) -> PrecisionBox:
    box = PrecisionBox()
    box.setRange(0.0, maximum)
    box.setDecimals(2)
    box.setSingleStep(step)
    box.setAlignment(Qt.AlignmentFlag.AlignCenter)
    box.setValue(min(max(0.0, value), maximum))
    return box


def _time_spin(value: float) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setLocale(QLocale.c())
    box.setGroupSeparatorShown(False)
    box.setKeyboardTracking(False)
    box.setAlignment(Qt.AlignmentFlag.AlignCenter)
    box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    box.setDecimals(2)
    box.setRange(0.0, TIME_MAX)
    box.setSingleStep(TIME_STEP)
    box.setSpecialValueText("—")
    box.setToolTip(f"保持时长，步进 {TIME_STEP:g} s")
    box.setValue(min(max(0.0, value), TIME_MAX))
    return box


def _dash() -> QLabel:
    label = QLabel("—")
    label.setObjectName("minor")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return label


def _gap(widget: QWidget | None = None) -> QWidget:
    host = QWidget()
    host.setObjectName("sequenceCell")
    host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QHBoxLayout(host)
    layout.setContentsMargins(4, 2, 4, 2)
    layout.setSpacing(0)
    if widget is not None:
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
