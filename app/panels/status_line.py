"""底栏：一条操作结果，右侧是最近一次查询耗时。"""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget


class StatusLine(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statusLine")
        self.setFixedHeight(32)
        self.message = QLabel("未连接")
        self.message.setObjectName("statusInfo")
        self.latency = QLabel("")
        self.latency.setObjectName("statusInfo")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.addWidget(self.message, 1)
        layout.addWidget(self.latency)

    def show_message(self, text: str, level: str) -> None:
        names = {"info": "statusInfo", "error": "statusError", "warn": "statusWarn"}
        self.message.setText(text)
        self.message.setObjectName(names.get(level, "statusInfo"))
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)

    def show_latency(self, milliseconds: float | None) -> None:
        if milliseconds is None:
            self.latency.setText("")
        else:
            self.latency.setText(f"最后查询 {milliseconds:.0f} ms")
