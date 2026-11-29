"""连接、序列、采集和记录状态。"""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from app.icons import IconView


class StatusLine(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statusLine")
        self.setFixedHeight(32)
        self.message = QLabel()
        self.message.setObjectName("statusInfo")
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.latency = QLabel("")
        self.latency.setObjectName("statusInfo")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(12)

        self.link_dot = QLabel("●")
        self.link_dot.setObjectName("statusInfo")
        self.connection = QLabel("未连接")
        self.connection.setObjectName("statusDetail")
        link = QHBoxLayout()
        link.setSpacing(6)
        link.addWidget(self.link_dot)
        link.addWidget(self.connection)
        layout.addLayout(link)

        self._sequence, self.sequence = self._segment(layout, "statusSequence", "chevrons-right")
        self._step, self.step = self._segment(layout)
        self._acquisition, self.acquisition = self._segment(layout)
        self._recording, self.recording = self._segment(layout)
        self._points, self.points = self._segment(layout)
        self._message_divider = self._divider()
        self._message_divider.hide()
        layout.addWidget(self._message_divider)
        layout.addWidget(self.message, 1)
        layout.addWidget(self.latency)

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setObjectName("statusDivider")
        line.setFixedSize(1, 15)
        return line

    def _segment(self, layout, name="statusDetail", icon=None):
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        row.addWidget(self._divider())
        if icon:
            row.addWidget(IconView(icon, 16, "green"))
        label = QLabel()
        label.setObjectName(name)
        row.addWidget(label)
        layout.addWidget(host)
        host.hide()
        return host, label

    def show_connection(self, connected: bool, port: str = "") -> None:
        self.link_dot.setObjectName("statusConnected" if connected else "statusInfo")
        self.link_dot.style().unpolish(self.link_dot)
        self.link_dot.style().polish(self.link_dot)
        self.connection.setText(f"已连接  {port}" if connected else "未连接")

    def show_sequence(self, current: int = 0, total: int = 0) -> None:
        self.sequence.setText("序列运行中" if total else "")
        self.step.setText(f"当前步骤  {current}/{total}" if total else "")
        self._sequence.setVisible(bool(total))
        self._step.setVisible(bool(total))

    def show_acquisition(self, active: bool, points: int | None, rate: int | None) -> None:
        self.acquisition.setText("●  采集中" if active else "")
        self._acquisition.setVisible(active)
        rate_text = f"  ({rate} Hz)" if rate is not None else ""
        self.points.setText(f"数据点  {points:,}{rate_text}" if points is not None else "")
        self._points.setVisible(points is not None)

    def show_recording(self, duration: float | None, stopping: bool = False) -> None:
        if duration is None:
            self.recording.clear()
        elif stopping:
            self.recording.setText("正在保存记录")
        else:
            hours, seconds = divmod(int(duration), 3600)
            minutes, seconds = divmod(seconds, 60)
            self.recording.setText(f"已记录  {hours:02d}:{minutes:02d}:{seconds:02d}")
        self._recording.setVisible(duration is not None)

    def show_message(self, text: str, level: str) -> None:
        names = {"info": "statusInfo", "error": "statusError", "warn": "statusWarn"}
        self.message.setText(text)
        self.message.setToolTip(text)
        self._message_divider.setVisible(bool(text))
        self.message.setObjectName(names.get(level, "statusInfo"))
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)

    def show_latency(self, milliseconds: float | None) -> None:
        if milliseconds is None:
            self.latency.setText("")
        else:
            self.latency.setText(f"最后查询 {milliseconds:.0f} ms")
