"""Power Studio 主窗口。"""

from __future__ import annotations

import sys
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.curve_records import FEEDBACK_STALE_S
from app.menus import install_menu
from app.panels.activity_bar import ActivityBar
from app.panels.connection_bar import ConnectionBar
from app.panels.control_panel import ControlPanel
from app.panels.feedback_panel import FeedbackPanel
from app.panels.plot_panel import PlotPanel, Sample
from app.panels.status_line import StatusLine
from app.theme import palette as theme_palette
from app.theme import stylesheet as theme_stylesheet
from app.theme import use as use_theme
from axpp.device import DeviceService
from axpp.errors import ProtocolError
from axpp.protocol import Command, Status, engineering_to_raw
from axpp.simulator import Simulator
from axpp.transport import SIMULATOR_PORT

APP_TITLE = "Power Studio"
APP_VERSION = "1.0.3"


class DeviceBridge(QObject):
    """把设备线程的回调收成信号，界面槽在主线程执行。"""

    status_received = Signal(object, float, bool)
    link_changed = Signal(bool, str)
    write_done = Signal(str, bool, str)
    busy_changed = Signal(bool)
    latency_changed = Signal(float)
    notice = Signal(str, str)

    def attach(self, device: DeviceService, record_sample, record_event) -> None:
        self._record_sample = record_sample
        self._record_event = record_event
        self._feedback_lost = False
        device.on_status = self._status
        device.on_link = self._link
        device.on_write_done = self.write_done.emit
        device.on_busy = self.busy_changed.emit
        device.on_latency = self.latency_changed.emit
        device.on_notice = self._notice

    def _status(self, status: Status) -> None:
        now = time.monotonic()
        gap_before = self._feedback_lost
        if gap_before:
            self._record_event("feedback_restored", "", now)
            self._feedback_lost = False
        self._record_sample(status, now)
        self.status_received.emit(status, now, gap_before)

    def _link(self, connected: bool, message: str) -> None:
        self._feedback_lost = False
        self._record_event("connect" if connected else "disconnect", message, time.monotonic())
        self.link_changed.emit(connected, message)

    def _notice(self, text: str, level: str) -> None:
        if text == "反馈中断":
            self._feedback_lost = True
            self._record_event("feedback_lost", text, time.monotonic())
        self.notice.emit(text, level)


class MainWindow(QMainWindow):
    def __init__(self, settings: dict, device: DeviceService, settings_path: Path | None = None) -> None:
        super().__init__()
        _set_windows_app_id()
        self.setWindowTitle("")
        self.setWindowIcon(_app_icon())
        self.resize(1440, 900)
        self.setMinimumSize(1180, 760)
        self._settings = settings
        self._settings_path = settings_path
        self._device = device
        self._connected = False
        self._batch: list[tuple[int, int, str]] | None = None
        self._batch_index = 0
        self._batch_ok: list[str] = []
        self._batch_group = ""
        self._output_on: bool | None = None
        self._t0: float | None = None
        self._stamps: deque[float] = deque()
        self._last_status_at: float | None = None
        self._sticky_error = False

        self.connection = ConnectionBar()
        self.activity = ActivityBar()
        self.control = ControlPanel(self.connection.settings)
        self.control.setObjectName("sidePanel")
        self.control.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.control.set_confirm_voltage(float(settings.get("output_confirm_volts", 12)))
        self.feedback = FeedbackPanel()
        self.plot = PlotPanel()
        self.plot.setObjectName("plotHost")
        self.plot.apply_display_preferences(settings.get("plot_display"))
        self.plot.display_preferences_changed.connect(self._save_plot_display)
        self.plot.sample_hz_changed.connect(self._device.set_poll_hz)
        self._device.set_poll_hz(self.plot.sample_hz.value())
        self.status = StatusLine()
        self.plot.record_message.connect(self.status.show_message)
        self.plot.data_state_changed.connect(self._refresh_status_metrics)

        right = QVBoxLayout()
        right.setContentsMargins(10, 10, 10, 10)
        right.setSpacing(10)
        right.addWidget(self.feedback)
        right.addWidget(self.plot, 1)
        right_panel = QWidget()
        right_panel.setObjectName("workbench")
        margins = right.contentsMargins()
        right_panel.setMinimumWidth(self.feedback.minimumWidth() + margins.left() + margins.right())
        right_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        right_panel.setLayout(right)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("bodySplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(2)
        self.splitter.addWidget(self.control)
        self.splitter.addWidget(right_panel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([400, 1000])
        self.splitter.splitterMoved.connect(lambda *_args: self._align_connection_summary())
        self._side_open = True
        self._side_page = "control"
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.activity)
        row.addWidget(self.splitter, 1)
        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.connection)
        root.addLayout(row, 1)
        root.addWidget(self.status)
        central = QWidget()
        central.setObjectName("workspace")
        central.setLayout(root)
        self.setCentralWidget(central)

        self.activity.selected.connect(self._on_activity)
        self.connection.connect_clicked.connect(self._connect)
        self.connection.disconnect_clicked.connect(self._device.disconnect)
        self.connection.refresh_clicked.connect(self.connection.reload_ports)
        self.control.output_clicked.connect(self._toggle_output)
        self.control.write_set_clicked.connect(lambda: self._write("set", self.control.dirty_setpoints()))
        self.control.write_protect_clicked.connect(
            lambda: self._write("protect", self.control.dirty_protection())
        )
        self.control.write_list_clicked.connect(lambda: self._write("list", self.control.dirty_list()))
        self.control.select_list_clicked.connect(self._select_list)
        self.control.clamped.connect(lambda text: self.status.show_message(text, "warn"))
        self.control.confirm_changed.connect(self._save_confirm)
        self.control.sequence.run_requested.connect(self._seq_start)
        self.control.sequence.stop_requested.connect(self._seq_stop)
        self._seq_running = False
        self._seq_steps: list[dict] = []
        self._seq_index = 0
        self._seq_loop_i = 1
        self._seq_loop_n = 1
        self._seq_wait_write = False
        self._seq_writes: list[tuple[int, int, str]] = []
        self._seq_write_i = 0
        self._seq_after_writes = None
        self._seq_deadline = 0.0
        self._seq_expected_off = False
        self._seq_timer = QTimer(self)
        self._seq_timer.setSingleShot(True)
        self._seq_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._seq_timer.timeout.connect(self._seq_on_timer)

        self._bridge = DeviceBridge(self)
        self._bridge.attach(self._device, self.plot.record_sample, self.plot.record_event)
        self._bridge.status_received.connect(self._on_status)
        self._bridge.link_changed.connect(self._on_link)
        self._bridge.write_done.connect(self._on_write_done)
        self._bridge.busy_changed.connect(self._on_busy)
        self._bridge.latency_changed.connect(self.status.show_latency)
        self._bridge.notice.connect(self._on_notice)
        self._device.start()

        self._stale_timer = QTimer(self)
        self._stale_timer.setInterval(200)
        self._stale_timer.timeout.connect(self._check_stale)
        self._stale_timer.start()
        theme = str(settings.get("theme", "dark"))
        on_top = bool(settings.get("on_top", False))
        self._theme = theme if theme in ("dark", "light") else "dark"
        self._on_top = on_top
        self.control.set_appearance(self._theme, self._on_top)
        self.control.theme_changed.connect(self._on_theme_changed)
        self.control.on_top_changed.connect(self._on_top_changed)
        self._build_title_bar(install_menu(self))
        self._apply_theme(self._theme)
        if self._on_top:
            self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._align_connection_summary)

    def _align_connection_summary(self) -> None:
        if not hasattr(self, "feedback"):
            return
        feedback_right = self.feedback.mapTo(self, QPoint(self.feedback.width(), 0)).x()
        connection_right = self.connection.mapTo(self, QPoint(self.connection.width(), 0)).x()
        layout = self.connection.layout()
        margins = layout.contentsMargins()
        right = max(0, connection_right - feedback_right)
        if margins.right() != right:
            layout.setContentsMargins(margins.left(), margins.top(), right, margins.bottom())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() != QEvent.Type.WindowStateChange:
            return
        if hasattr(self, "_caption_buttons"):
            self._caption_buttons.update()
        QTimer.singleShot(0, self._sync_window_frame)

    def _sync_window_frame(self) -> None:
        """最大化来回切换后，让系统按新尺寸重算边框，避免右侧留下一条边。"""
        if sys.platform != "win32":
            return
        hwnd = int(self.winId())
        if not hwnd:
            return
        _round_window(hwnd)
        ctypes = __import__("ctypes")
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0037)
        self.update()

    def nativeEvent(self, eventType, message):
        try:
            if sys.platform == "win32" and eventType == b"windows_generic_MSG":
                result = _windows_hit_or_frame(self, message)
                if result is not None:
                    return True, result
        except Exception:
            return super().nativeEvent(eventType, message)
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._align_connection_summary)
        hwnd = int(self.winId())
        _use_title_bar(hwnd, self._theme == "dark")
        _round_window(hwnd)
        _hide_caption_text(hwnd)
        _set_taskbar_icon(hwnd)
        if hasattr(self, "_caption_buttons"):
            self._caption_buttons.sync_width()

    def _build_title_bar(self, menu) -> None:
        menu.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        bar = QWidget()
        bar.setObjectName("titleBar")
        bar.setFixedHeight(40)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 0, 0, 0)
        layout.setSpacing(4)
        icon = QLabel()
        icon.setObjectName("titleIcon")
        icon.setPixmap(_app_icon().pixmap(16, 16))
        icon.setFixedSize(16, 16)
        icon.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(menu, 0, Qt.AlignmentFlag.AlignVCenter)
        drag = QWidget()
        drag.setObjectName("titleDrag")
        drag.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(drag, 1)
        self._caption_buttons = CaptionButtons(self)
        layout.addWidget(self._caption_buttons, 0, Qt.AlignmentFlag.AlignTop)
        self._title_bar = bar
        self.setMenuWidget(bar)

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.plot.prepare_close():
            event.ignore()
            QTimer.singleShot(100, self, self.close)
            return
        self._device.disconnect()
        self._device.close()
        event.accept()

    def _on_activity(self, page_id: str) -> None:
        if self._side_open and self._side_page == page_id:
            self.control.hide()
            self._side_open = False
            self.activity.set_checked(None)
            return
        self._show_page(page_id)

    def _show_page(self, page_id: str) -> None:
        self.control.show()
        self.control.set_page(page_id)
        self._side_open = True
        self._side_page = page_id
        self.activity.set_checked(page_id)
        sizes = self.splitter.sizes()
        if sizes and sizes[0] < 280:
            total = sum(sizes) or 1400
            self.splitter.setSizes([400, max(480, total - 400)])

    def _choose_theme(self, theme: str) -> None:
        self.control.set_appearance(theme, self._on_top)
        self._on_theme_changed(theme)

    def _set_sidebar_visible(self, visible: bool) -> None:
        if visible:
            self._show_page(self._side_page)
        else:
            self.control.hide()
            self._side_open = False
            self.activity.set_checked(None)

    def _set_full_screen(self, enabled: bool) -> None:
        if enabled and not self.isFullScreen():
            self.showFullScreen()
        elif not enabled and self.isFullScreen():
            self.showNormal()

    def _about(self) -> None:
        QMessageBox.about(self, "关于", f"{APP_TITLE}\n版本 {APP_VERSION}")

    def _save_confirm(self, volts: float) -> None:
        self._settings["output_confirm_volts"] = volts
        self._write_settings()

    def _on_theme_changed(self, theme: str) -> None:
        if theme not in ("dark", "light") or theme == self._theme:
            return
        self._theme = theme
        self._settings["theme"] = theme
        self._apply_theme(theme)
        self._write_settings()

    def _on_top_changed(self, on_top: bool) -> None:
        if on_top == self._on_top:
            return
        self._on_top = on_top
        self._settings["on_top"] = on_top
        flags = self.windowFlags()
        hint = Qt.WindowType.WindowStaysOnTopHint
        flags = (flags | hint) if on_top else (flags & ~hint)
        self.setWindowFlags(flags)
        self.show()
        self._write_settings()

    def _apply_theme(self, theme: str) -> None:
        use_theme(theme)
        application = QApplication.instance()
        if application is not None:
            application.setPalette(theme_palette(theme))
            application.setStyleSheet(theme_stylesheet(theme))
        self.connection.lock_status_widths()
        self.activity.apply_theme()
        self.plot.apply_theme()
        self.control.sequence.apply_theme()
        actions = getattr(self, "_theme_actions", None)
        if actions is not None:
            actions[theme].setChecked(True)
        _use_title_bar(int(self.winId()), theme == "dark")
        _round_window(int(self.winId()))
        if hasattr(self, "_caption_buttons"):
            self._caption_buttons.update()

    def _write_settings(self) -> None:
        if self._settings_path is None:
            return
        import json

        self._settings_path.write_text(
            json.dumps(self._settings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _save_plot_display(self, preferences: dict) -> None:
        self._settings["plot_display"] = preferences
        try:
            self._write_settings()
        except OSError as exc:
            self.status.show_message(f"无法写入曲线显示设置：{exc}", "error")

    def _connect(self) -> None:
        self.connection.set_connecting()
        port = self.connection.selected_port()
        baud = self.connection.selected_baud()
        simulator = Simulator(live=True) if port == SIMULATOR_PORT else None
        self._device.connect(port, baud, simulator)

    def _on_link(self, connected: bool, message: str) -> None:
        self._connected = connected
        self.connection.set_connected(connected)
        self.control.set_connected(connected)
        self.status.show_connection(connected, self.connection.port_name.text())
        if not connected and self._seq_running:
            self._seq_stop()
            self.status.show_message("序列已停止：连接断开", "error")
        self._batch = None
        self.control.set_busy(False)
        if connected:
            self._sticky_error = False
            self.status.show_message("", "info")
            self._refresh_status_metrics()
            return
        self._reset_view()
        if message:
            self.status.show_message(message, "error")
        else:
            self.status.show_message("上位机已断开，设备输出状态未知", "info")

    def _on_status(self, status: Status, sampled_at: float | None = None, gap_before: bool = False) -> None:
        now = time.monotonic() if sampled_at is None else sampled_at
        if self._t0 is None:
            self._t0 = now
        self._last_status_at = now
        self._stamps.append(now)
        while self._stamps and now - self._stamps[0] > 1:
            self._stamps.popleft()
        self.connection.set_sample_rate(float(len(self._stamps)), stale=False)
        unexpected_off = (self._seq_running and self._output_on is True and not status.output_on
                          and not self._seq_expected_off and self.control.sequence.stop_on_output_loss.isChecked())
        self._output_on = status.output_on
        self.feedback.update_status(status, stale=False)
        self.connection.set_temperature(status.temperature_c)
        self.connection.set_mode(status.constant_current)
        self.connection.set_output(status.output_on)
        self.control.set_output_on(status.output_on)
        self.plot.add_sample(
            Sample(
                t=now - self._t0,
                voltage_v=status.voltage_v,
                current_a=status.current_a,
                power_w=status.power_w,
                input_voltage_v=status.input_voltage_v,
                temperature_c=status.temperature_c,
                constant_current=status.constant_current,
                output_on=status.output_on,
            ),
            sampled_at=now,
            gap_before=gap_before,
        )
        if unexpected_off:
            self._seq_fail("序列已停止：检测到输出异常关闭")
        if self._sticky_error:
            return
        if self.status.message.text() == "反馈中断":
            self.status.show_message("", "info")

    def _on_notice(self, text: str, level: str) -> None:
        if text == "反馈中断":
            self.feedback.set_stale(True)
            self.connection.set_meters_stale(True)
        self.status.show_message(text, level)

    def _on_busy(self, busy: bool) -> None:
        if self._batch is not None or self._seq_running:
            self.control.set_busy(True)
            return
        self.control.set_busy(busy)

    def _check_stale(self) -> None:
        self._refresh_status_metrics()
        if not self._connected or self._last_status_at is None or self._sticky_error:
            return
        if time.monotonic() - self._last_status_at > FEEDBACK_STALE_S:
            self.feedback.set_stale(True)
            self.connection.set_meters_stale(True)
            self.status.show_message("反馈中断", "error")

    def _refresh_status_metrics(self) -> None:
        active = (self._connected and self._last_status_at is not None
                  and time.monotonic() - self._last_status_at <= FEEDBACK_STALE_S)
        recording = self.plot.recording_progress()
        points = self.plot.live_sample_count if self._connected else None
        if recording is None:
            self.status.show_recording(None)
        else:
            duration, points, stopping = recording
            self.status.show_recording(duration, stopping)
        self.status.show_acquisition(active, points, len(self._stamps) if active else None)

    def _toggle_output(self) -> None:
        if self._output_on:
            self._device.write_raw(Command.OUTPUT, 0, "关闭输出")
            return
        volts = self.control.set_voltage()
        limit = float(self._settings.get("output_confirm_volts", 12))
        if volts > limit:
            answer = QMessageBox.question(
                self,
                APP_TITLE,
                f"即将以 {volts:.2f} V 打开输出",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._device.write_raw(Command.OUTPUT, 1, "打开输出")

    def _select_list(self) -> None:
        index = self.control.selected_list_index()
        try:
            raw = engineering_to_raw(Command.LIST_SELECT, index)
        except ProtocolError as exc:
            self.status.show_message(str(exc), "error")
            return
        self._batch = [(Command.LIST_SELECT, raw, "选用列表")]
        self._batch_index = 0
        self._batch_ok = []
        self._batch_group = "list"
        self.control.set_busy(True)
        self._send_next()

    def _write(self, group: str, items: list[tuple[int, object, str]]) -> None:
        batch = []
        for command, value, label in items:
            try:
                raw = engineering_to_raw(command, value)
            except ProtocolError as exc:
                self.control.set_group_error(group, True)
                self.status.show_message(f"{label}：{exc}", "error")
                return
            batch.append((command, raw, label))
        if not batch:
            return
        self.control.set_group_error(group, False)
        self._batch = batch
        self._batch_index = 0
        self._batch_ok = []
        self._batch_group = group
        self.control.set_busy(True)
        self._send_next()

    def _send_next(self) -> None:
        if self._batch is None:
            return
        if self._batch_index >= len(self._batch):
            names = "、".join(self._batch_ok)
            self.status.show_message(f"{names}已写入", "info")
            self._sticky_error = False
            self._batch = None
            self.control.clear_errors()
            self.control.set_busy(False)
            return
        command, raw, label = self._batch[self._batch_index]
        self._device.write_raw(command, raw, label)

    def _on_write_done(self, label: str, ok: bool, detail: str) -> None:
        if self._seq_wait_write and label == self._seq_writes[self._seq_write_i][2]:
            self._seq_on_write(label, ok, detail)
            return
        if label.startswith("序列"):
            return
        if self._batch is None:
            if ok:
                self.status.show_message(f"{label}已写入", "info")
            else:
                self._sticky_error = True
                self.status.show_message(f"{label}写入失败：{detail}", "error")
            return
        if not ok:
            self._sticky_error = True
            self.control.set_group_error(self._batch_group, True)
            self.status.show_message(f"{label}写入失败：{detail}", "error")
            self._batch = None
            self.control.set_busy(False)
            return
        command, raw, label = self._batch[self._batch_index]
        self.control.note_applied(command, raw)
        if label == "选用列表":
            self.control.mark_list_applied()
        else:
            self.control.commit(label)
        self._batch_ok.append(label)
        self._batch_index += 1
        self._send_next()

    def _seq_start(self) -> None:
        if self._seq_running:
            return
        if not self._connected:
            self.status.show_message("未连接，无法运行序列", "error")
            return
        if self._batch is not None:
            self.status.show_message("正在写入其他参数，请稍后再运行序列", "warn")
            return
        steps = self.control.sequence.selected_steps()
        if not steps:
            self.status.show_message("没有选中的步骤", "warn")
            return
        self._seq_steps = steps
        self._seq_index = 0
        self._seq_loop_i = 1
        self._seq_loop_n = self.control.sequence.loop_count()
        self._seq_running = True
        self._seq_expected_off = False
        self.status.show_message("", "info")
        self.control.set_busy(True)
        self.control.sequence.set_running(True)
        self._seq_execute()

    def _seq_stop(self, report: bool = True) -> None:
        was_running = self._seq_running or self._seq_wait_write
        self._seq_running = False
        self._seq_wait_write = False
        self._seq_after_writes = None
        self._seq_timer.stop()
        self.control.sequence.set_running(False)
        self.control.set_busy(False)
        self.status.show_sequence()
        if was_running and report:
            self.status.show_message("序列已停止", "info")

    def _seq_execute(self) -> None:
        if not self._seq_running:
            return
        if self._seq_index >= len(self._seq_steps):
            if self._seq_loop_n == 0 or self._seq_loop_i < self._seq_loop_n:
                self._seq_loop_i += 1
                self._seq_index = 0
            else:
                if self.control.sequence.stop_output_on_completion.isChecked():
                    self._seq_expected_off = True
                    self._seq_begin_writes([(Command.OUTPUT, 0, "序列完成关闭输出")], self._seq_complete)
                else:
                    self._seq_complete()
                return
        step = self._seq_steps[self._seq_index]
        self.control.sequence.set_active_row(step["row"])
        self.control.sequence.set_loop_progress(self._seq_loop_i)
        self.status.show_sequence(self._seq_index + 1, len(self._seq_steps))
        kind = step["kind"]
        if kind == "set":
            try:
                writes = [
                    (Command.VSET, engineering_to_raw(Command.VSET, step["voltage"]), "序列电压"),
                    (Command.ISET, engineering_to_raw(Command.ISET, step["current"]), "序列电流"),
                ]
            except ProtocolError as exc:
                self._seq_fail(str(exc))
                return
            self._seq_begin_writes(writes, lambda seconds=float(step["seconds"]): self._seq_hold(seconds))
        elif kind == "on":
            self._seq_expected_off = False
            self._seq_begin_writes(
                [(Command.OUTPUT, 1, "序列输出开")],
                lambda seconds=float(step["seconds"]): self._seq_hold(seconds),
            )
        elif kind == "off":
            self._seq_expected_off = True
            self._seq_begin_writes(
                [(Command.OUTPUT, 0, "序列输出关")],
                lambda seconds=float(step["seconds"]): self._seq_hold(seconds),
            )
        elif kind == "wait":
            self._seq_hold(float(step["seconds"]))
        else:
            self._seq_fail("无法识别的步骤")

    def _seq_complete(self) -> None:
        self._seq_stop(report=False)
        self.status.show_message("序列已完成", "info")

    def _seq_begin_writes(self, writes: list[tuple[int, int, str]], afterwards) -> None:
        self._seq_writes = writes
        self._seq_write_i = 0
        self._seq_after_writes = afterwards
        self._seq_wait_write = True
        self._seq_send_write()

    def _seq_send_write(self) -> None:
        command, raw, label = self._seq_writes[self._seq_write_i]
        self._device.write_raw(command, raw, label)

    def _seq_on_write(self, label: str, ok: bool, detail: str) -> None:
        if not ok:
            self._seq_fail(f"{label}写入失败：{detail}")
            return
        self._seq_write_i += 1
        if self._seq_write_i < len(self._seq_writes):
            self._seq_send_write()
            return
        self._seq_wait_write = False
        afterwards = self._seq_after_writes
        self._seq_after_writes = None
        if afterwards is not None:
            afterwards()

    def _seq_hold(self, seconds: float) -> None:
        if not self._seq_running:
            return
        self._seq_deadline = time.perf_counter() + max(0.0, seconds)
        if seconds <= 0:
            self._seq_timer.start(1)
        else:
            self._seq_arm_timer()

    def _seq_arm_timer(self) -> None:
        if not self._seq_running:
            return
        remain = self._seq_deadline - time.perf_counter()
        if remain <= 0:
            self._seq_advance()
            return
        millis = int(min(remain, 1.0) * 1000 + 0.5)
        self._seq_timer.start(max(1, millis))

    def _seq_on_timer(self) -> None:
        if self._seq_running:
            self._seq_arm_timer()

    def _seq_advance(self) -> None:
        if not self._seq_running:
            return
        self._seq_index += 1
        self._seq_execute()

    def _seq_fail(self, message: str) -> None:
        self._seq_running = False
        self._seq_wait_write = False
        self._seq_after_writes = None
        self._seq_timer.stop()
        self.control.sequence.set_running(False)
        self.control.set_busy(False)
        self.status.show_sequence()
        self._sticky_error = True
        self.status.show_message(message, "error")

    def _reset_view(self) -> None:
        self._output_on = None
        self._t0 = None
        self._stamps.clear()
        self._last_status_at = None
        self.feedback.clear()
        self.plot.clear_live()
        self.connection.set_sample_rate(None, False)
        self.status.show_latency(None)
        self.connection.set_output(None)
        self.connection.clear_meters()
        self._refresh_status_metrics()


def load_settings(path: Path) -> dict:
    import json

    settings = {"output_confirm_volts": 12}
    if not path.exists():
        return settings
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return settings
    if isinstance(loaded, dict):
        settings.update(loaded)
    return settings


def _windows_hit_or_frame(window: QMainWindow, message) -> int | None:
    import ctypes
    from ctypes import wintypes

    try:
        msg = wintypes.MSG.from_address(int(message))
    except (TypeError, ValueError):
        return None
    if msg.message == 0x0083 and msg.wParam:  # WM_NCCALCSIZE
        return _shrink_frame(msg.hWnd, msg.lParam)
    if msg.message == 0x0084:  # WM_NCHITTEST
        return _hit_caption(window, msg.lParam)
    if msg.message == 0x00A1 and msg.wParam == 2:  # 在标题栏按下左键
        hwnd = int(window.winId())
        if ctypes.windll.user32.IsZoomed(hwnd):
            _restore_for_drag(hwnd)
            return 0
    return None


def _shrink_frame(hwnd: int, lparam) -> int:
    """标题栏收进客户区。左右不留额外非客户区，避免右侧白边或还原后的黑边。"""
    import ctypes
    from ctypes import wintypes

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class WINDOWPOS(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("hwndInsertAfter", ctypes.c_void_p),
            ("x", ctypes.c_int),
            ("y", ctypes.c_int),
            ("cx", ctypes.c_int),
            ("cy", ctypes.c_int),
            ("flags", ctypes.c_uint),
        ]

    class NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", RECT * 3), ("lppos", ctypes.POINTER(WINDOWPOS))]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_ulong),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", ctypes.c_ulong),
        ]

    params = ctypes.cast(lparam, ctypes.POINTER(NCCALCSIZE_PARAMS)).contents
    left, top, right, bottom = (
        params.rgrc[0].left,
        params.rgrc[0].top,
        params.rgrc[0].right,
        params.rgrc[0].bottom,
    )
    if right - left < 50 or bottom - top < 50:
        return 0
    user32 = ctypes.windll.user32
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    monitor = user32.MonitorFromWindow(hwnd, 2)
    # 只有确实盖住屏幕时才按最大化裁切。任务栏在底部，不能拿屏幕底边来判断。
    if user32.IsZoomed(hwnd) and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        monitor_rect = info.rcMonitor
        work = info.rcWork
        covers = (
            left <= monitor_rect.left
            and top <= monitor_rect.top
            and right >= monitor_rect.right - 1
            and bottom >= work.bottom - 8
        )
        if covers:
            params.rgrc[0].left = work.left
            params.rgrc[0].top = work.top
            params.rgrc[0].right = work.right
            params.rgrc[0].bottom = work.bottom
    return 0


def _restore_for_drag(hwnd: int) -> None:
    """最大化时拖标题栏：先还原到普通尺寸，再让系统接着拖。"""
    import ctypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint),
            ("flags", ctypes.c_uint),
            ("showCmd", ctypes.c_uint),
            ("ptMinPosition", POINT),
            ("ptMaxPosition", POINT),
            ("rcNormalPosition", RECT),
        ]

    user32 = ctypes.windll.user32
    cursor = POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    placement = WINDOWPLACEMENT()
    placement.length = ctypes.sizeof(WINDOWPLACEMENT)
    user32.GetWindowPlacement(hwnd, ctypes.byref(placement))
    normal = placement.rcNormalPosition
    width = max(1, normal.right - normal.left)
    height = max(1, normal.bottom - normal.top)
    current = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(current))
    span = max(1, current.right - current.left)
    ratio = min(1.0, max(0.0, (cursor.x - current.left) / span))
    x = int(cursor.x - width * ratio)
    y = cursor.y - 18
    info_monitor = user32.MonitorFromWindow(hwnd, 2)
    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_ulong),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", ctypes.c_ulong),
        ]

    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if user32.GetMonitorInfoW(info_monitor, ctypes.byref(info)):
        work = info.rcWork
        y = max(work.top, y)
        x = min(max(work.left, x), max(work.left, work.right - width))
    user32.ShowWindow(hwnd, 9)
    user32.SetWindowPos(hwnd, 0, int(x), int(y), int(width), int(height), 0x0004 | 0x0010 | 0x0020)
    user32.RedrawWindow(hwnd, 0, 0, 0x0485)
    if not user32.IsZoomed(hwnd):
        user32.ReleaseCapture()
        user32.SendMessageW(hwnd, 0x00A1, 2, 0)


def _logical_client_point(physical_x: int, physical_y: int, ratio: float) -> QPoint:
    """把窗口客户区的物理像素换成 Qt 的逻辑像素。100% 缩放下两者相同。"""
    scale = ratio if ratio > 0 else 1.0
    return QPoint(int(round(physical_x / scale)), int(round(physical_y / scale)))


def _local_from_screen(window: QMainWindow, lparam: int) -> QPoint:
    """WM_NCHITTEST 传来的是物理屏幕坐标。4K 下缩放不是 100% 时，不能直接交给 Qt。"""
    import ctypes
    from ctypes import wintypes

    packed = int(lparam)
    x = ctypes.c_short(packed & 0xFFFF).value
    y = ctypes.c_short((packed >> 16) & 0xFFFF).value

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    point = POINT(x, y)
    user32 = ctypes.windll.user32
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    if not user32.ScreenToClient(int(window.winId()), ctypes.byref(point)):
        return window.mapFromGlobal(QPoint(x, y))
    return _logical_client_point(point.x, point.y, window.devicePixelRatioF())


def _hit_caption(window: QMainWindow, lparam) -> int | None:
    local = _local_from_screen(window, lparam)
    title = getattr(window, "_title_bar", None)
    if title is None or not title.geometry().contains(local):
        if window.isMaximized():
            return None
        border = 6
        left = local.x() < border
        right = local.x() > window.width() - border
        top = local.y() < border
        bottom = local.y() > window.height() - border
        if top and left:
            return 13
        if top and right:
            return 14
        if bottom and left:
            return 16
        if bottom and right:
            return 17
        if left:
            return 10
        if right:
            return 11
        if top:
            return 12
        if bottom:
            return 15
        return None
    buttons = getattr(window, "_caption_buttons", None)
    if buttons is not None:
        origin = buttons.mapTo(window, QPoint(0, 0))
        if QRect(origin, buttons.size()).contains(local):
            return 1
    icon = title.findChild(QLabel, "titleIcon")
    if icon is not None and icon.geometry().contains(title.mapFrom(window, local)):
        return 1
    from PySide6.QtWidgets import QMenuBar

    menu = title.findChild(QMenuBar, "menuBar")
    if menu is not None:
        menu_local = menu.mapFrom(window, local)
        if menu.rect().contains(menu_local) and menu.actionAt(menu_local) is not None:
            return 1
    return 2


class CaptionButtons(QWidget):
    """贴住右上角的最小化、最大化、关闭，形状和悬停跟系统标题按钮一致。"""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.setObjectName("captionButtons")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._window = window
        self._hot = -1
        self._down = -1
        self.sync_width()

    def sync_width(self) -> None:
        # 比菜单栏矮 1 像素，底边分界线才能从按钮下面通到窗口最右边。
        self.setFixedSize(_native_caption_buttons_width(), 39)

    def _index(self, pos) -> int:
        slot = max(1, self.width() // 3)
        return min(2, max(0, pos.x() // slot))

    def mouseMoveEvent(self, event) -> None:
        self._hot = self._index(event.pos())
        self.update()

    def leaveEvent(self, event) -> None:
        self._hot = -1
        self._down = -1
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._down = self._index(event.pos())
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        index = self._index(event.pos())
        pressed = self._down
        self._down = -1
        self.update()
        if event.button() != Qt.MouseButton.LeftButton or index != pressed:
            return
        if not self.rect().contains(event.pos()):
            return
        if index == 0:
            self._window.showMinimized()
        elif index == 1:
            self._window.showNormal() if self._window.isMaximized() else self._window.showMaximized()
        else:
            self._window.close()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = getattr(self._window, "_theme", "dark") != "light"
        base = QColor("#181818" if dark else "#F3F3F3")
        glyph = QColor("#FFFFFF" if dark else "#1A1A1A")
        hover = QColor("#383838" if dark else "#E5E5E5")
        close_hover = QColor("#C42B1C")
        slot = max(1, self.width() // 3)
        for index in range(3):
            rect = QRect(index * slot, 0, slot, self.height())
            painter.fillRect(rect, base)
            active = index in {self._hot, self._down}
            ink = glyph
            fill = base
            if active and index == 2:
                painter.fillRect(rect, close_hover)
                ink = QColor("#FFFFFF")
                fill = close_hover
            elif active:
                painter.fillRect(rect, hover)
                fill = hover
            self._draw_glyph(painter, index, rect, ink, fill)

    def _draw_glyph(self, painter: QPainter, index: int, rect: QRect, color: QColor, fill: QColor) -> None:
        pen = QPen(color, 1)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx = rect.center().x()
        cy = rect.center().y()
        if index == 0:
            painter.drawLine(cx - 5, cy, cx + 5, cy)
            return
        if index == 2:
            painter.drawLine(cx - 4, cy - 4, cx + 4, cy + 4)
            painter.drawLine(cx + 4, cy - 4, cx - 4, cy + 4)
            return
        if self._window.isMaximized():
            # 和最小化、关闭用同一像素对齐，避免叠线后显得更亮。
            back = QRectF(cx - 4, cy - 5, 8, 8)
            front = QRectF(cx - 6, cy - 3, 8, 8)
            self._round_square(painter, back, 1.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRect(front.adjusted(-1, -1, 1, 1))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            self._round_square(painter, front, 1.5)
            return
        self._round_square(painter, QRectF(cx - 5, cy - 5, 10, 10), 1.5)

    @staticmethod
    def _round_square(painter: QPainter, rect: QRectF, radius: float) -> None:
        painter.drawRoundedRect(rect, radius, radius)


def _native_caption_buttons_width() -> int:
    """三个标题按钮各 46 逻辑像素。Qt 会按显示器缩放，这里不能再乘 DPI。"""
    return 46 * 3


_window_background_brush = None


def _set_window_background(hwnd: int) -> None:
    """非客户区用窗口底色，避免右侧露出系统默认的白边。"""
    global _window_background_brush
    import ctypes
    from ctypes import wintypes

    from app.theme import colors

    try:
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        gdi32.CreateSolidBrush.restype = ctypes.c_void_p
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        user32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.SetClassLongPtrW.restype = ctypes.c_void_p
        brush = gdi32.CreateSolidBrush(colors()["caption"])
        if not brush:
            return
        user32.SetClassLongPtrW(hwnd, -10, brush)
        if _window_background_brush:
            gdi32.DeleteObject(_window_background_brush)
        _window_background_brush = brush
    except (AttributeError, OSError):
        return


def _round_window(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    try:
        dwm = ctypes.windll.dwmapi
    except AttributeError:
        return

    class MARGINS(ctypes.Structure):
        _fields_ = [
            ("cxLeftWidth", ctypes.c_int),
            ("cxRightWidth", ctypes.c_int),
            ("cyTopHeight", ctypes.c_int),
            ("cyBottomHeight", ctypes.c_int),
        ]

    rounded = ctypes.c_int(2)
    dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(rounded), ctypes.sizeof(rounded))
    # 左右边距为 0，系统才不会在右侧另画一条白边或黑边。
    dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(0, 0, 0, 0)))
    _set_window_background(hwnd)


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DigPower.PowerStudio.AXPP330S")


def _icon_file() -> Path:
    path = Path(__file__).resolve().parent / "icon.ico"
    if not path.exists() and getattr(sys, "frozen", False):
        path = Path(sys._MEIPASS) / "app" / "icon.ico"
    return path


def _app_icon() -> QIcon:
    return QIcon(str(_icon_file()))


def _set_taskbar_icon(hwnd: int) -> None:
    """任务栏和标题栏都用同一张 ico。"""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    from ctypes import wintypes

    path = _icon_file()
    if not path.exists():
        return
    user32 = ctypes.windll.user32
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    image_icon = 1
    from_file = 0x0010
    wm_seticon = 0x0080
    for size, kind in ((16, 0), (32, 1)):
        handle = user32.LoadImageW(None, str(path), image_icon, size, size, from_file)
        if handle:
            user32.SendMessageW(hwnd, wm_seticon, kind, handle)


def _hide_caption_text(hwnd: int) -> None:
    """标题栏只留左上角图标，不显示软件名。"""
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    ctypes.windll.user32.SetWindowTextW(hwnd, "")


def _use_title_bar(hwnd: int, dark: bool) -> None:
    """只改系统标题栏颜色，不改窗口边框样式。"""
    import sys

    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    from app.theme import colors

    try:
        dwm = ctypes.windll.dwmapi
    except AttributeError:
        return
    enabled = ctypes.c_int(1 if dark else 0)
    for attribute in (20, 19):
        dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(enabled), ctypes.sizeof(enabled))
    palette = colors()
    caption = ctypes.c_int(palette["caption"])
    border = ctypes.c_int(palette["frame"])
    text = ctypes.c_int(palette["caption_text"])
    dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
    dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
    dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), ctypes.sizeof(text))
