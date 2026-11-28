"""连接操作放在控制页，顶栏只保留连接状态。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from axpp.transport import SIMULATOR_PORT, list_serial_ports
from app.icons import ActionButton, IconView, LucideComboBox, button_icon, section_heading


class ConnectionBar(QFrame):
    connect_clicked = Signal()
    disconnect_clicked = Signal()
    refresh_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("connectionBar")
        self.setFixedHeight(76)
        self._connected = False

        self.port = LucideComboBox()
        self.port.setMinimumWidth(100)
        self.port.setAccessibleName("端口")
        self.baud = LucideComboBox()
        self.baud.setMinimumWidth(100)
        self.baud.setAccessibleName("波特率")
        self.baud.addItems(["9600", "115200"])
        self.baud.setCurrentText("115200")
        self.refresh_button = ActionButton("刷新")
        self.refresh_button.setObjectName("secondary")
        self.refresh_button.setFixedWidth(88)
        self.refresh_button.setToolTip("刷新端口")
        self.refresh_button.setAccessibleName("刷新端口")
        button_icon(self.refresh_button, "refresh-cw", size=19)
        self.link_button = ActionButton("连接")
        self.link_button.setObjectName("secondary")
        self.link_button.setFixedWidth(88)
        button_icon(self.link_button, "plug", size=18)

        self.link_dot = QLabel("●")
        self.link_dot.setObjectName("linkDot")
        self.link_pill = QLabel("未连接")
        self.link_pill.setObjectName("linkPill")
        self.port_name = QLabel("—")
        self.port_name.setObjectName("portName")
        self.mode_pill = QLabel("模式 —")
        self.mode_pill.setObjectName("modePill")
        self.mode_pill.setFixedHeight(34)
        self.mode_pill.setMinimumWidth(44)
        self.mode_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mode_pill.setToolTip("恒压 CV / 恒流 CC")
        self.output_pill = QLabel("输出未知")
        self.output_pill.setObjectName("outputPill")

        self.settings = QFrame()
        self.settings.setObjectName("group")
        settings_layout = QVBoxLayout(self.settings)
        settings_layout.setContentsMargins(12, 6, 12, 12)
        settings_layout.setSpacing(10)
        settings_layout.addWidget(section_heading("设备连接设置", "link"))
        settings_layout.addLayout(_field_row("端口", self.port, self.refresh_button))
        settings_layout.addLayout(_field_row("波特率", self.baud, self.link_button))

        self.input_voltage = QLabel("输入 —")
        self.input_voltage.setObjectName("readingPill")
        self.temperature = QLabel("温度 — ℃")
        self.temperature.setObjectName("readingPill")
        self.sample_rate = QLabel("频率 — Hz")
        self.sample_rate.setObjectName("readingPill")
        self.sample_rate.setToolTip("实际收到的查询频率")
        self._meter_voltage: float | None = None
        self._meter_temperature: float | None = None
        self._sample_hz: float | None = None

        self.summary = QFrame()
        self.summary.setObjectName("connectionSummary")
        summary = QHBoxLayout(self.summary)
        summary.setContentsMargins(12, 9, 12, 9)
        summary.setSpacing(10)
        self.connection_badge = QFrame()
        self.connection_badge.setObjectName("connectionBadge")
        self.connection_badge.setFixedHeight(34)
        connection_row = QHBoxLayout(self.connection_badge)
        connection_row.setContentsMargins(10, 0, 10, 0)
        connection_row.setSpacing(6)
        connection_row.addWidget(self.link_dot)
        connection_row.addWidget(self.link_pill)
        connection_row.addWidget(self.port_name)
        summary.addWidget(self.connection_badge)
        separator = QFrame()
        separator.setObjectName("statusSeparator")
        separator.setFixedSize(1, 24)
        summary.addWidget(separator)
        for label, icon in ((self.input_voltage, "zap"), (self.temperature, "thermometer"),
                            (self.sample_rate, "activity")):
            summary.addWidget(_status_badge(label, icon))
        mode_badge = _status_badge(self.mode_pill, "sliders-horizontal", "modeBadge")
        mode_badge.setToolTip(self.mode_pill.toolTip())
        summary.addWidget(mode_badge)
        summary.addWidget(_status_badge(self.output_pill, "power", "outputBadge"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 10, 8)
        layout.setSpacing(16)
        layout.addStretch(1)
        layout.addWidget(self.summary)
        self.lock_status_widths()

        self.refresh_button.clicked.connect(self.refresh_clicked.emit)
        self.link_button.clicked.connect(self._on_link_clicked)
        self.reload_ports()
        self._set_pill(self.link_pill, "off")
        self._set_pill(self.output_pill, "unknown")
        self._set_pill(self.mode_pill, "unknown")
        self._set_pill(self.link_dot, "off")
        for label in (self.input_voltage, self.temperature, self.sample_rate):
            self._set_pill(label, "off")

    def lock_status_widths(self) -> None:
        """Reserve display space once per theme; live values never resize it."""
        self.link_dot.setFixedWidth(14)
        for label, samples in (
            (self.link_pill, ("未连接", "已连接", "连接中")),
            (self.port_name, ("COM65535", "仿真器", "—")),
            (self.input_voltage, ("输入 655.35 V", "输入 — V")),
            (self.temperature, ("温度 6553.5 ℃", "温度 -100.0 ℃", "温度 — ℃")),
            (self.sample_rate, ("频率 999 Hz", "频率 — Hz")),
            (self.mode_pill, ("模式 CV", "模式 CC", "模式 —")),
            (self.output_pill, ("输出未知", "输出开", "输出关")),
        ):
            label.ensurePolished()
            label.setFixedWidth(max(label.fontMetrics().horizontalAdvance(text) for text in samples) + 6)
            badge = label.parentWidget()
            if badge is not None and badge.property("statusBadge"):
                badge.setFixedWidth(label.width() + 46)
        self.connection_badge.setFixedWidth(self.connection_badge.layout().sizeHint().width())
        self.summary.setFixedWidth(self.summary.layout().sizeHint().width())

    def reload_ports(self) -> None:
        current = self.port.currentText() or SIMULATOR_PORT
        self.port.blockSignals(True)
        self.port.clear()
        self.port.addItem(SIMULATOR_PORT)
        for name in list_serial_ports():
            self.port.addItem(name)
        index = self.port.findText(current)
        self.port.setCurrentIndex(index if index >= 0 else 0)
        self.port.blockSignals(False)

    def selected_port(self) -> str:
        return self.port.currentText()

    def selected_baud(self) -> int:
        return int(self.baud.currentText())

    def set_connecting(self) -> None:
        self.link_button.setEnabled(False)
        self.link_button.setText("连接中")
        self._set_pill(self.connection_badge, "busy")
        self.link_pill.setText("连接中")
        self._set_pill(self.link_pill, "busy")
        self._set_pill(self.link_dot, "busy")
        self.port_name.setText(self.selected_port())
        self.port_name.setToolTip(self.selected_port())

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._set_pill(self.connection_badge, "on" if connected else "off")
        self.link_button.setEnabled(True)
        self.port.setEnabled(not connected)
        self.baud.setEnabled(not connected)
        if connected:
            self.link_button.setText("断开")
            button_icon(self.link_button, "unplug", size=18)
            self.link_pill.setText("已连接")
            self._set_pill(self.link_pill, "on")
            self._set_pill(self.link_dot, "on")
            self.port_name.setText(self.selected_port())
            self.port_name.setToolTip(self.selected_port())
        else:
            self.link_button.setText("连接")
            button_icon(self.link_button, "plug", size=18)
            self.link_pill.setText("未连接")
            self._set_pill(self.link_pill, "off")
            self._set_pill(self.link_dot, "off")
            self.port_name.setText("—")
            self.port_name.setToolTip("")
            self.mode_pill.setText("模式 —")
            self._set_pill(self.mode_pill, "unknown")
            self.set_output(None)
        self._paint_meter(self.input_voltage, "输入", self._meter_voltage, ".2f", "V", not connected)
        self._paint_meter(self.temperature, "温度", self._meter_temperature, ".1f", "℃", not connected)
        self._paint_meter(self.sample_rate, "频率", self._sample_hz, ".0f", "Hz", not connected)

    def set_mode(self, constant_current: bool) -> None:
        if constant_current:
            self.mode_pill.setText("模式 CC")
            self._set_pill(self.mode_pill, "cc")
        else:
            self.mode_pill.setText("模式 CV")
            self._set_pill(self.mode_pill, "cv")

    def set_meters(self, voltage: float | None, temperature: float | None, stale: bool = False) -> None:
        self._meter_voltage = voltage
        self._meter_temperature = temperature
        self._paint_meter(self.input_voltage, "输入", voltage, ".2f", "V", stale)
        self._paint_meter(self.temperature, "温度", temperature, ".1f", "℃", stale)

    def set_meters_stale(self, stale: bool) -> None:
        self.set_meters(self._meter_voltage, self._meter_temperature, stale)
        self.set_sample_rate(self._sample_hz, stale)

    def clear_meters(self) -> None:
        self.set_meters(None, None, False)
        self.set_sample_rate(None, False)

    def set_sample_rate(self, hertz: float | None, stale: bool = False) -> None:
        self._sample_hz = hertz
        self._paint_meter(self.sample_rate, "频率", hertz, ".0f", "Hz", stale)

    def set_output(self, output_on: bool | None) -> None:
        if output_on is None:
            self.output_pill.setText("输出未知")
            self._set_pill(self.output_pill, "unknown")
        elif output_on:
            self.output_pill.setText("输出开")
            self._set_pill(self.output_pill, "on")
        else:
            self.output_pill.setText("输出关")
            self._set_pill(self.output_pill, "off")

    def _on_link_clicked(self) -> None:
        if self._connected:
            self.disconnect_clicked.emit()
        else:
            self.connect_clicked.emit()

    def _paint_meter(self, label: QLabel, title: str, value: float | None, digits: str, unit: str, stale: bool) -> None:
        if value is None:
            label.setText(f"{title} — {unit}".strip())
        else:
            label.setText(f"{title} {format(value, digits)} {unit}".strip())
        kind = "on" if self._connected and value is not None and not stale else "off"
        self._set_pill(label, kind)

    @staticmethod
    def _set_pill(label: QWidget, kind: str) -> None:
        label.setProperty("kind", kind)
        label.style().unpolish(label)
        label.style().polish(label)
        label.update()
        badge = label.parentWidget()
        if badge is not None and badge.property("statusBadge"):
            badge.setProperty("kind", kind)
            badge.style().unpolish(badge)
            badge.style().polish(badge)
            badge.update()
            if badge.objectName() == "outputBadge":
                badge.icon_view.tone = "white" if kind == "on" else "text"
                badge.icon_view.update()
            elif badge.objectName() == "modeBadge":
                badge.icon_view.tone = {"cv": "green", "cc": "amber"}.get(kind, "muted")
                badge.icon_view.update()


def _status_badge(label: QLabel, icon: str, name: str = "metricBadge") -> QFrame:
    badge = QFrame()
    badge.setObjectName(name)
    badge.setProperty("statusBadge", True)
    badge.setFixedHeight(34)
    row = QHBoxLayout(badge)
    row.setContentsMargins(10, 0, 10, 0)
    row.setSpacing(6)
    badge.icon_view = IconView(icon, 18, "text")
    row.addWidget(badge.icon_view)
    row.addWidget(label)
    return badge


def _field_row(name: str, field: QWidget, button: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    label = QLabel(name)
    label.setFixedWidth(84)
    row.addWidget(label)
    row.addWidget(field, 1)
    row.addWidget(button)
    return row
