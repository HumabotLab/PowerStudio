import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMenuBar

from app.mainwindow import MainWindow
from axpp.device import DeviceService


def test_logical_client_point_undoes_4k_scaling():
    from PySide6.QtCore import QPoint, QRect

    from app.mainwindow import _logical_client_point

    assert _logical_client_point(20, 16, 1.0) == QPoint(20, 16)
    assert _logical_client_point(30, 24, 1.5) == QPoint(20, 16)
    local = _logical_client_point(40, 32, 2.0)
    assert local == QPoint(20, 16)
    assert QRect(0, 0, 1440, 40).contains(local)


def test_window_connects_to_simulator_and_writes_voltage():
    application = QApplication.instance() or QApplication([])
    window = MainWindow({"output_confirm_volts": 12}, DeviceService())
    window.show()
    window.plot.sample_hz.setValue(40)
    assert abs(window._device._poll_interval - 0.025) < 1e-9
    window.plot.sample_hz.setValue(10)
    assert window.windowTitle() == ""
    assert window.windowIcon().isNull() is False
    menu_bar = window.findChild(QMenuBar, "menuBar")
    menus = menu_bar.actions()
    assert [action.text() for action in menus] == ["文件", "设备", "曲线", "序列", "查看", "帮助"]
    file_menu = menus[0].menu()
    file_items = {action.text(): action for action in file_menu.actions()}
    assert "新建文本文件" not in file_items
    assert not file_items["导出"].isEnabled()
    assert not file_items["保存"].isEnabled()
    assert file_items["打开…"].shortcut().toString() == "Ctrl+O"
    assert file_items["保存"].shortcut().toString() == "Ctrl+S"
    assert file_items["退出"].isEnabled() is True
    device_items = {action.text(): action for action in menus[1].menu().actions()}
    assert device_items["打开输出"].isEnabled() is False
    assert device_items["关闭输出"].isEnabled() is False
    assert window.activity.buttons["control"]._glyph == "sliders-horizontal"
    assert window.activity.buttons["protect"]._glyph == "shield-check"
    assert window.activity.buttons["sequence"]._glyph == "layers"
    assert window.activity.buttons["list"]._glyph == "list"
    assert not hasattr(window.plot, "export_button")
    view_menu = menus[4].menu()
    view_items = {action.text(): action for action in view_menu.actions()}
    view_items["设置"].trigger()
    application.processEvents()
    assert window.control.stack.currentIndex() == 4
    assert window._theme_actions["dark"].isChecked() is True
    assert "命令面板..." not in view_items
    assert "终端" not in view_items
    window.activateWindow()
    application.processEvents()
    assert window.plot._hold is False
    QTest.keyClick(window, Qt.Key.Key_F6)
    application.processEvents()
    assert window.plot._hold is True
    QTest.keyClick(window, Qt.Key.Key_F6)
    application.processEvents()
    assert window.plot._hold is False
    window.plot._toggle_y()
    assert window.plot._y_mode == "manual"
    QTest.keyClick(window, Qt.Key.Key_F7)
    application.processEvents()
    assert window.plot._y_mode == "fit"
    window.activity.buttons["control"].click()
    application.processEvents()
    left, right = window.splitter.sizes()
    window.splitter.setSizes([left + 80, max(480, right - 80)])
    application.processEvents()
    assert window.splitter.sizes()[0] > left
    window.activity.buttons["protect"].click()
    application.processEvents()
    assert window.control.stack.currentIndex() == 1
    assert window.activity.buttons["protect"].toolTip() == "保护"
    window.activity.buttons["protect"].click()
    application.processEvents()
    assert window.control.isVisible() is False
    assert window.activity.buttons["settings"].toolTip() == "设置"
    window.activity.buttons["settings"].click()
    application.processEvents()
    assert window.control.stack.currentIndex() == 4
    window.activity.buttons["control"].click()
    application.processEvents()
    assert window.control.isVisible() is True
    assert window.control.stack.currentIndex() == 0
    body = window.connection.settings.parent()
    names = [body.layout().itemAt(index).widget() for index in range(body.layout().count())]
    assert names.index(window.connection.settings) < names.index(window.control.set_box)
    assert window.connection.settings.findChild(QLabel, "section").text() == "设备连接设置"
    assert window.control.set_box.findChild(QLabel, "section").text() == "输出设定"
    device_items["连接设备"].trigger()
    deadline = time.time() + 3
    while time.time() < deadline and not (window._connected and window._output_on):
        application.processEvents()
        time.sleep(0.02)
    assert window._connected
    assert file_items["导出"].isEnabled()
    assert file_items["保存"].isEnabled()
    assert device_items["连接设备"].isEnabled() is False
    assert device_items["断开设备"].isEnabled()
    assert device_items["关闭输出"].isEnabled()
    assert abs(_reading(window) - 5) < 0.05
    assert window.connection.summary.findChildren(QLabel, "readingPill") == [
        window.connection.temperature, window.connection.sample_rate,
    ]
    assert window.feedback.input_voltage.value.text() == "19.72"
    assert "29.3" in window.connection.temperature.text()
    assert not hasattr(window.connection, "device_title")
    assert window.connection.port_name.text() == window.connection.selected_port()
    assert window.connection.mode_pill.text() == "模式 CV"
    assert not hasattr(window.feedback, "extra")
    application = QApplication.instance()
    assert "#181818" in application.styleSheet()
    assert "border-radius: 2px" in application.styleSheet()
    assert not (window.windowFlags() & Qt.WindowType.FramelessWindowHint)
    window.control.theme_combo.setCurrentText("浅色")
    application.processEvents()
    assert "#F3F3F3" in application.styleSheet()
    assert "#181818" not in application.styleSheet()
    assert "border-radius: 6px" in application.styleSheet()
    window.control.pin_combo.setCurrentText("开启")
    application.processEvents()
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert not (window.windowFlags() & Qt.WindowType.FramelessWindowHint)
    window.control.theme_combo.setCurrentText("深色")
    window.control.pin_combo.setCurrentText("关闭")
    application.processEvents()
    assert "#181818" in application.styleSheet()
    assert not (window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    assert window.connection.output_pill.text() == "输出开"
    assert window.control.output_button.text() == "关闭输出"

    window.control.set_fields[0].set_value(10, commit=False)
    assert window.control.write_set.isEnabled()
    assert device_items["写入输出设定"].isEnabled()
    device_items["写入输出设定"].trigger()
    deadline = time.time() + 3
    while time.time() < deadline and _reading(window) < 9.5:
        application.processEvents()
        time.sleep(0.02)
    assert _reading(window) > 9.5
    assert window.control.set_fields[0].is_dirty() is False
    view_items["显示侧栏"].trigger()
    assert window.control.isVisible() is False
    view_items["显示侧栏"].trigger()
    assert window.control.isVisible() is True
    window.close()
    application.processEvents()


def _reading(window: MainWindow) -> float:
    try:
        return float(window.feedback.voltage.value.text())
    except ValueError:
        return 0.0


def test_simulator_records_samples_during_ui_pause_and_offline_view(tmp_path, monkeypatch):
    from threading import Event
    from PySide6.QtWidgets import QFileDialog
    from app import curve_records as records

    app = QApplication.instance() or QApplication([])
    window = MainWindow({}, DeviceService())
    window.show()
    saved = tmp_path / "live.pslog"
    historic = tmp_path / "offline.pslog"
    records.save_samples(historic, [(0, 8, 1, 8, 19, 25, 0, 1)], Event(), lambda _p: None, 1)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(saved), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(historic), ""))

    def wait_for(predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(20)
        assert predicate()

    try:
        window.plot.start_recording()
        window.connection.link_button.click()
        wait_for(lambda: window._connected and window.plot._count > 0)
        wait_for(lambda: bool(window.status.acquisition.text()))
        assert window.connection.selected_port() in window.status.connection.text()
        assert window.status.recording.text().startswith("已记录")
        window.plot.save_file()
        wait_for(lambda: not window.plot._tasks.busy)
        assert records.open_record(saved).count >= 1
        wait_for(lambda: "数据点  0" not in window.status.points.text())
        assert not window.plot._recording.stopping
        window.plot.hold_button.click()
        window.plot.open_file()
        wait_for(lambda: window.plot._history is not None)
        frozen = window.plot._count
        # No Qt events are dispatched while the instrument thread continues polling.
        time.sleep(.55)
        assert window.plot._count == frozen
        window.plot.stop_recording()
        wait_for(lambda: window.plot._recording is None)
        assert not window.status.recording.text()
        info = records.open_record(saved)
        assert info.count >= 4 and info.complete
        assert window.plot._history.path == historic
        assert window._connected and records.query_cursors(info, (0,))[0][1]["voltage_v"] < 6
    finally:
        window.close()
        wait_for(lambda: not window.isVisible())
        window.deleteLater()
        app.processEvents()


def test_simulator_sequence_status_and_output_options():
    from app.panels.sequence_panel import KIND_OFF, KIND_WAIT
    from axpp.protocol import Command

    app = QApplication.instance() or QApplication([])
    window = MainWindow({}, DeviceService())
    window.show()

    def wait_for(predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(20)
        assert predicate()

    try:
        window.connection.link_button.click()
        wait_for(lambda: window._connected and window._output_on is True)
        sequence = window.control.sequence
        sequence.add_step(KIND_OFF)
        sequence._rows[0]["check"].setChecked(False)
        sequence.add_step(KIND_WAIT)
        sequence._rows[1]["timing"].setValue(0.23)
        sequence.stop_output_on_completion.setChecked(True)
        sequence.run_button.click()
        assert window.status.sequence.text() == "序列运行中"
        assert window.status.step.text() == "当前步骤  1/1"
        assert [step["row"] for step in window._seq_steps] == [1]
        assert window._seq_steps[0]["seconds"] == 0.23
        wait_for(lambda: not window._seq_running and window._output_on is False)
        assert window.status.message.text() == "序列已完成"
        assert not window.status.step.text()

        window._device.write_raw(Command.OUTPUT, 1, "测试开启输出")
        wait_for(lambda: window._output_on is True)
        sequence.stop_output_on_completion.setChecked(False)
        sequence.stop_on_output_loss.setChecked(True)
        sequence.clear_rows()
        sequence.add_step(KIND_OFF)
        sequence._rows[0]["timing"].setValue(0.2)
        sequence.run_button.click()
        wait_for(lambda: not window._seq_running and window._output_on is False)
        assert window.status.message.text() == "序列已完成"

        window._device.write_raw(Command.OUTPUT, 1, "测试开启输出")
        wait_for(lambda: window._output_on is True)
        sequence.clear_rows()
        sequence.add_step(KIND_WAIT)
        sequence._rows[0]["timing"].setValue(10)
        sequence.run_button.click()
        window._device.write_raw(Command.OUTPUT, 0, "测试意外关断")
        wait_for(lambda: not window._seq_running)
        assert "输出异常关闭" in window.status.message.text()
        assert not window.status.sequence.text()
    finally:
        window.close()
        app.processEvents()


def test_menu_popups_survive_theme_changes():
    application = QApplication.instance() or QApplication([])
    window = MainWindow({}, DeviceService())
    window.show()
    application.processEvents()
    menu_bar = window.findChild(QMenuBar, "menuBar")
    try:
        for theme in ("light", "dark"):
            for action in menu_bar.actions():
                menu = action.menu()
                menu.popup(menu_bar.mapToGlobal(menu_bar.actionGeometry(action).bottomLeft()))
                application.processEvents()
                menu.hide()
            window._choose_theme(theme)
            assert window._theme_actions[theme].isChecked()
            window.plot.clear()
            assert menu_bar.actions()[0].menu().actions()[1].isEnabled() is False
    finally:
        window.close()
        application.processEvents()
