"""左栏：输出、设定、保护和参数列表。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.panels.sequence_panel import SequencePanel
from app.icons import ActionButton, CONTROL_HEIGHT, LucideComboBox, button_icon, section_heading
from app.widgets.fields import (
    NUMBER_BOX_WIDTH,
    EngineeringField,
    ShutdownField,
    list_value_fields,
    protection_fields,
    setpoint_fields,
)
from axpp.protocol import Command, list_command

SIDEBAR_MIN_WIDTH = 360
# Content width at the narrowest sidebar: exclude frame, scrollbar and margins.
PAGE_CONTENT_WIDTH = SIDEBAR_MIN_WIDTH - 2 - 10 - 24


class ControlPanel(QWidget):
    output_clicked = Signal()
    write_set_clicked = Signal()
    write_protect_clicked = Signal()
    write_list_clicked = Signal()
    select_list_clicked = Signal()
    clamped = Signal(str)
    confirm_changed = Signal(float)
    theme_changed = Signal(str)
    on_top_changed = Signal(bool)

    def __init__(self, connection_settings: QWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("modernPanel", True)
        self._connected = False
        self._busy = False
        self._output_on: bool | None = None
        self._list_index = 0
        self._synced_list = 0
        self._loading_list = False
        self._snapshots: list[dict] = [_empty_snapshot() for _ in range(5)]

        self.output_button = ActionButton("打开输出")
        self.output_button.setObjectName("output")
        button_icon(self.output_button, "power", "white", 20)
        self._set_output_role("primary")

        self.set_box = QFrame()
        self.set_box.setObjectName("group")
        set_layout = QVBoxLayout(self.set_box)
        set_layout.setContentsMargins(12, 6, 12, 12)
        set_layout.setSpacing(10)
        set_layout.addWidget(section_heading("输出设定", "activity"))
        self.set_fields = setpoint_fields()
        for field in self.set_fields:
            set_layout.addWidget(field)
            field.edited.connect(self._refresh_buttons)
            field.clamped.connect(self.clamped.emit)
        self.write_set = _write_button("写入设定")
        set_layout.addWidget(self.write_set)
        self.actual_output, self._actual_voltage, self._actual_current = _actual_module(
            "已设定的输出参数",
            [("输出电压", "V"), ("输出电流", "A")],
        )

        self.protect_box = QFrame()
        self.protect_box.setObjectName("group")
        protect_layout = QVBoxLayout(self.protect_box)
        protect_layout.setContentsMargins(12, 6, 12, 12)
        protect_layout.setSpacing(10)
        protect_layout.addWidget(section_heading("保护参数设置", "settings"))
        self.protect_fields = protection_fields()
        for field in self.protect_fields:
            protect_layout.addWidget(field)
            field.edited.connect(self._refresh_buttons)
            field.clamped.connect(self.clamped.emit)
        self.protect_fields[0].edited.connect(self._sync_limits)
        self.protect_fields[1].edited.connect(self._sync_limits)
        self.write_protect = _write_button("写入保护")
        protect_layout.addWidget(self.write_protect)
        self.actual_protect, self._actual_ovp, self._actual_ocp = _actual_module(
            "已设定的保护参数",
            [("保护电压", "V"), ("保护电流", "A")],
        )

        self.list_box = QFrame()
        self.list_box.setObjectName("group")
        self.list_box.setProperty("plain", True)
        list_layout = QVBoxLayout(self.list_box)
        list_layout.setContentsMargins(4, 10, 4, 4)
        list_layout.setSpacing(10)
        self.list_combo = LucideComboBox()
        self.list_combo.addItems([f"列表 {index}" for index in range(5)])
        self.list_combo.setMinimumWidth(140)
        self.select_button = ActionButton("选用")
        self.select_button.setObjectName("primaryAction")
        self.select_button.setFixedWidth(82)
        button_icon(self.select_button, "check", "white")
        picker = QHBoxLayout()
        picker.setContentsMargins(0, 0, 0, 0)
        picker.setSpacing(10)
        picker.addWidget(self.list_combo, 1)
        picker.addWidget(self.select_button)
        list_layout.addLayout(picker)
        list_layout.addSpacing(6)
        self.list_fields = list_value_fields()
        self._list_offsets = {
            "列表电压": 0,
            "列表电流": 1,
            "列表过压": 2,
            "列表过流": 3,
            "关断电流": 4,
        }
        for field in self.list_fields:
            list_layout.addWidget(field)
            field.edited.connect(self._refresh_buttons)
            field.clamped.connect(self.clamped.emit)
        self.shutdown = ShutdownField()
        self.shutdown.edited.connect(self._refresh_buttons)
        list_layout.addWidget(self.shutdown)
        self.write_list = _write_button("写入本列表")
        list_layout.addSpacing(12)
        list_layout.addWidget(self.write_list)

        self.sequence = SequencePanel()
        for group in (self.sequence.block_group, self.sequence.action_group, self.sequence.loop_group):
            group.setFixedWidth(PAGE_CONTENT_WIDTH)
            self.sequence.layout().setAlignment(group, Qt.AlignmentFlag.AlignLeft)
        self.stack = QStackedWidget()
        control_widgets: list[QWidget] = [self.output_button]
        if connection_settings is not None:
            control_widgets.append(connection_settings)
        control_widgets.append(self.set_box)
        control_widgets.append(self.actual_output)
        self.stack.addWidget(_page("控制", *control_widgets, icon="sliders-horizontal"))
        self.stack.addWidget(_page("保护", self.protect_box, self.actual_protect, icon="shield-check"))
        self.stack.addWidget(_page("参数列表", self.list_box, icon="list"))
        self.stack.addWidget(_page("序列", self.sequence, fill=True, icon="layers", expand_last=True))
        self.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        self.confirm_field = EngineeringField("确认电压", Command.VSET, 0, 30, 2, 0.01, "V", 12)
        self.confirm_field.edit.editingFinished.connect(self._emit_confirm)
        note = QLabel("设定电压高于这个值时，打开输出前会再确认一次。数值保存在本机。")
        note.setObjectName("hint")
        note.setWordWrap(True)
        self.appearance_box = QFrame()
        self.appearance_box.setObjectName("group")
        appearance = QVBoxLayout(self.appearance_box)
        appearance.setContentsMargins(8, 8, 8, 8)
        appearance.setSpacing(10)
        appearance.addWidget(_section("界面"))
        self.theme_combo = LucideComboBox()
        self.theme_combo.addItem("深色", "dark")
        self.theme_combo.addItem("浅色", "light")
        self.pin_combo = LucideComboBox()
        self.pin_combo.addItem("关闭", "off")
        self.pin_combo.addItem("开启", "on")
        appearance.addLayout(_choice_row("外观", self.theme_combo))
        appearance.addLayout(_choice_row("窗口置顶", self.pin_combo))
        self.stack.addWidget(_page("设置", self.appearance_box, self.confirm_field, note))
        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)
        root.addWidget(self.stack)

        self.output_button.clicked.connect(self.output_clicked.emit)
        self.write_set.clicked.connect(self.write_set_clicked.emit)
        self.write_protect.clicked.connect(self.write_protect_clicked.emit)
        self.write_list.clicked.connect(self.write_list_clicked.emit)
        self.select_button.clicked.connect(self.select_list_clicked.emit)
        self.list_combo.currentIndexChanged.connect(self._change_list)
        self.theme_combo.currentIndexChanged.connect(
            lambda _index: self.theme_changed.emit(str(self.theme_combo.currentData()))
        )
        self.pin_combo.currentIndexChanged.connect(
            lambda _index: self.on_top_changed.emit(self.pin_combo.currentData() == "on")
        )
        self.set_fields[0]._limit_message = "电压设定不能高于保护电压"
        self.set_fields[1]._limit_message = "电流设定不能高于保护电流"
        self.list_fields[0]._limit_message = "电压设定不能高于保护电压"
        self.list_fields[1]._limit_message = "电流设定不能高于保护电流"
        self.sequence.limited.connect(self.clamped.emit)
        self._sync_limits()
        self.set_connected(False)

    def set_page(self, page_id: str) -> None:
        index = {"control": 0, "protect": 1, "list": 2, "sequence": 3, "settings": 4}[page_id]
        self.stack.setCurrentIndex(index)

    def _sync_limits(self) -> None:
        ovp = self.protect_fields[0].value()
        ocp = self.protect_fields[1].value()
        if ovp is None or ocp is None:
            return
        self.set_fields[0].set_ceiling(ovp)
        self.set_fields[1].set_ceiling(ocp)
        self.list_fields[0].set_ceiling(ovp)
        self.list_fields[1].set_ceiling(ocp)
        self.sequence.set_limits(min(ovp, 30.0), min(ocp, 10.10))

    def set_appearance(self, theme: str, on_top: bool) -> None:
        self.theme_combo.blockSignals(True)
        self.pin_combo.blockSignals(True)
        theme_index = self.theme_combo.findData(theme if theme in ("dark", "light") else "dark")
        self.theme_combo.setCurrentIndex(theme_index if theme_index >= 0 else 0)
        self.pin_combo.setCurrentIndex(1 if on_top else 0)
        self.theme_combo.blockSignals(False)
        self.pin_combo.blockSignals(False)

    def set_confirm_voltage(self, volts: float) -> None:
        self.confirm_field.set_value(volts, commit=True)

    def _emit_confirm(self) -> None:
        value = self.confirm_field.value()
        if value is None:
            return
        committed = self.confirm_field._committed
        if committed is not None and abs(value - committed) < 1e-9:
            return
        self.confirm_field.commit()
        self.confirm_changed.emit(value)

    def set_voltage(self) -> float:
        value = self.set_fields[0].value()
        return 0.0 if value is None else value

    def dirty_setpoints(self) -> list[tuple[int, float, str]]:
        return _dirty_number_fields(self.set_fields)

    def dirty_protection(self) -> list[tuple[int, float, str]]:
        return _dirty_number_fields(self.protect_fields)

    def dirty_list(self) -> list[tuple[int, object, str]]:
        index = self.list_combo.currentIndex()
        items: list[tuple[int, object, str]] = []
        for field in self.list_fields:
            if field.is_dirty() and field.value() is not None:
                command = list_command(index, self._list_offsets[field.label_text])
                items.append((command, field.value(), field.label_text))
        if self.shutdown.is_dirty() and self.shutdown.value() is not None:
            items.append((list_command(index, 5), self.shutdown.value(), "关断时间"))
        return items

    def selected_list_index(self) -> int:
        return self.list_combo.currentIndex()

    def mark_list_applied(self) -> None:
        self._synced_list = self.list_combo.currentIndex()
        self._refresh_buttons()

    def commit(self, label: str) -> None:
        for field in (*self.set_fields, *self.protect_fields, *self.list_fields):
            if field.label_text == label:
                field.commit()
                self._save_snapshot()
                self._refresh_buttons()
                return
        if label == "关断时间":
            self.shutdown.commit()
            self._save_snapshot()
            self._refresh_buttons()

    def set_group_error(self, group: str, failed: bool) -> None:
        boxes = {"set": self.set_box, "protect": self.protect_box, "list": self.list_box}
        box = boxes[group]
        box.setProperty("error", failed)
        box.style().unpolish(box)
        box.style().polish(box)

    def clear_errors(self) -> None:
        for name in ("set", "protect", "list"):
            self.set_group_error(name, False)

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        for widget in (
            *self.set_fields,
            *self.protect_fields,
            *self.list_fields,
            self.shutdown,
            self.list_combo,
        ):
            widget.setEnabled(connected)
        if connected:
            self.show_applied_settings()
        else:
            self._output_on = None
            self.clear_applied_settings()
        self._refresh_buttons()

    def show_applied_settings(self) -> None:
        """显示已经写入的设定值，不跟随实时输出。"""
        self._show_actual(self._actual_voltage, self.set_fields[0]._committed)
        self._show_actual(self._actual_current, self.set_fields[1]._committed)
        self._show_actual(self._actual_ovp, self.protect_fields[0]._committed)
        self._show_actual(self._actual_ocp, self.protect_fields[1]._committed)

    def note_applied(self, command: int, raw: int) -> None:
        """写入成功后，同步已设定的电压或电流，不采用实时测量值。"""
        value = raw / 100
        if command == Command.VSET:
            self._show_actual(self._actual_voltage, value)
        elif command == Command.ISET:
            self._show_actual(self._actual_current, value)
        elif command == Command.OVP:
            self._show_actual(self._actual_ovp, value)
        elif command == Command.OCP:
            self._show_actual(self._actual_ocp, value)

    def clear_applied_settings(self) -> None:
        for label in (self._actual_voltage, self._actual_current, self._actual_ovp, self._actual_ocp):
            self._show_actual(label, None)

    def _show_actual(self, label: QLabel, value: float | None) -> None:
        label.setText("—" if value is None else f"{value:.2f}")

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_buttons()

    def set_output_on(self, output_on: bool | None) -> None:
        self._output_on = output_on
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        self.write_set.setEnabled(self._connected and not self._busy and bool(self.dirty_setpoints()))
        self.write_protect.setEnabled(self._connected and not self._busy and bool(self.dirty_protection()))
        self.write_list.setEnabled(self._connected and not self._busy and bool(self.dirty_list()))
        list_dirty = self.list_combo.currentIndex() != self._synced_list
        self.select_button.setEnabled(self._connected and not self._busy and list_dirty)
        self.list_combo.setProperty("dirty", list_dirty)
        self.list_combo.style().unpolish(self.list_combo)
        self.list_combo.style().polish(self.list_combo)
        self.output_button.setEnabled(self._connected and not self._busy)
        if not self._connected or self._output_on is None:
            self.output_button.setText("打开输出" if not self._busy else "正在执行")
            self._set_output_role("primary")
        elif self._busy:
            self.output_button.setText("正在执行")
        elif self._output_on:
            self.output_button.setText("关闭输出")
            self._set_output_role("danger")
        else:
            self.output_button.setText("打开输出")
            self._set_output_role("primary")

    def _set_output_role(self, role: str) -> None:
        self.output_button.setProperty("role", role)
        self.output_button.style().unpolish(self.output_button)
        self.output_button.style().polish(self.output_button)

    def _change_list(self, index: int) -> None:
        if self._loading_list or index == self._list_index:
            return
        if _any_dirty(self.list_fields) or self.shutdown.is_dirty():
            answer = QMessageBox.question(
                self,
                "参数列表",
                "放弃未写入的修改？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._loading_list = True
                self.list_combo.setCurrentIndex(self._list_index)
                self._loading_list = False
                return
        self._list_index = index
        self._load_snapshot(index)
        self._refresh_buttons()

    def _save_snapshot(self) -> None:
        self._snapshots[self._list_index] = {
            "values": [field._committed for field in self.list_fields],
            "shutdown": self.shutdown._committed,
        }

    def _load_snapshot(self, index: int) -> None:
        snapshot = self._snapshots[index]
        self._loading_list = True
        for field, value in zip(self.list_fields, snapshot["values"]):
            field.set_value(value, commit=True)
        self.shutdown.set_value(snapshot["shutdown"], commit=True)
        self._loading_list = False


def _empty_snapshot() -> dict:
    return {"values": [0, 0, 0, 0, 0], "shutdown": (0, 0)}


def _page(title: str, *widgets: QWidget, fill: bool = False, icon: str = "settings",
          fixed_width: int | None = PAGE_CONTENT_WIDTH, expand_last: bool = False) -> QScrollArea:
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(12, 4, 12, 16)
    layout.setSpacing(10)
    heading = section_heading(title, icon, page=True)
    if fixed_width is not None:
        heading.setFixedWidth(fixed_width)
    layout.addWidget(heading, 0, Qt.AlignmentFlag.AlignLeft)
    for index, widget in enumerate(widgets):
        last = fill and index == len(widgets) - 1
        if fixed_width is not None and not (last and expand_last):
            widget.setFixedWidth(fixed_width)
            if isinstance(widget, QLabel) and widget.wordWrap():
                widget.setMinimumHeight(widget.heightForWidth(fixed_width))
        if last:
            layout.addWidget(widget, 1, Qt.AlignmentFlag(0) if expand_last else Qt.AlignmentFlag.AlignLeft)
        else:
            layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignLeft if fixed_width is not None else Qt.AlignmentFlag(0))
    if not fill:
        layout.addStretch(1)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    # Reserve the same gutter in every state, even when the page just fits.
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    bar = scroll.verticalScrollBar()
    def style_gutter(_minimum=0, maximum=0):
        bar.setStyleSheet("" if maximum else
                          "QScrollBar:vertical {background: transparent;} "
                          "QScrollBar::handle:vertical {background: transparent;}")
    bar.rangeChanged.connect(style_gutter)
    style_gutter()
    scroll.setWidget(body)
    scroll.viewport().setObjectName("sideViewport")
    return scroll
    label = QLabel(text)
    label.setObjectName("section")
    return label


def _choice_row(name: str, combo: QComboBox) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    label = QLabel(name)
    label.setFixedWidth(84)
    row.addWidget(label)
    row.addWidget(combo, 1)
    return row


def _actual_module(title: str, rows: list[tuple[str, str]]) -> tuple[QFrame, ...]:
    frame = QFrame()
    frame.setObjectName("group")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 6, 12, 12)
    layout.setSpacing(10)
    layout.addWidget(section_heading(title, "circle-check"))
    values: list[QLabel] = []
    for name, unit in rows:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)
        caption = QLabel(name)
        caption.setFixedWidth(84)
        box = QFrame()
        box.setObjectName("fieldBox")
        box.setMinimumWidth(NUMBER_BOX_WIDTH)
        box.setFixedHeight(CONTROL_HEIGHT)
        value = QLabel("—")
        value.setObjectName("actualValue")
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        box_layout = QHBoxLayout(box)
        box_layout.setContentsMargins(8, 0, 8, 0)
        box_layout.addWidget(value)
        unit_label = QLabel(unit)
        unit_label.setObjectName("unitLabel")
        unit_label.setFixedWidth(24)
        row_layout.addWidget(caption)
        row_layout.addWidget(box, 1)
        row_layout.addWidget(unit_label)
        row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(row)
        values.append(value)
    return frame, *values


def _section(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("section")
    return label


def _write_button(text: str) -> QPushButton:
    button = ActionButton(text)
    button.setObjectName("primaryAction")
    button_icon(button, "pencil", "white", 20)
    return button


def _dirty_number_fields(fields: list[EngineeringField]) -> list[tuple[int, float, str]]:
    items = []
    for field in fields:
        value = field.value()
        if field.is_dirty() and value is not None:
            items.append((field.command, value, field.label_text))
    return items


def _any_dirty(fields: list[EngineeringField]) -> bool:
    return any(field.is_dirty() for field in fields)
