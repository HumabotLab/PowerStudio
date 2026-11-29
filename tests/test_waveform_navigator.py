import csv
import math
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QHelpEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QToolTip

from app import curve_records as records

from app.panels.export_dialog import ExportDialog
from app.panels.plot_panel import PlotPanel, Sample


@pytest.fixture
def plot():
    app = QApplication.instance() or QApplication([])
    panel = PlotPanel()
    panel._timer.stop()
    panel.resize(1200, 750)
    panel.show()
    for time in range(601):
        voltage = 5 + math.sin(time / 4)
        panel.add_sample(Sample(time, voltage, 1, voltage, 19, 25, False, True))
    panel._navigate_x(120, 240)
    panel._on_frame()
    app.processEvents()
    yield panel
    panel.close()
    panel.deleteLater()
    app.processEvents()


def _track_position(track, time):
    rail = track._rail()
    first, last = track._bounds
    return QPoint(round(rail.left() + (time - first) * rail.width() / (last - first)), round(rail.center().y()))


def _drag(track, start, end):
    QTest.mousePress(track, Qt.MouseButton.LeftButton, pos=_track_position(track, start))
    QTest.mouseMove(track, _track_position(track, end))
    QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=_track_position(track, end))


@pytest.mark.parametrize("expanded", [False, True])
def test_navigator_drag_body_and_edges_updates_main_range(plot, expanded):
    navigator = plot.navigator
    if expanded:
        QTest.mouseClick(navigator._toggle, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        assert navigator.track.expanded
        assert navigator.track._paths
        assert navigator.height() > 46

    track = navigator.track
    _drag(track, 180, 300)
    assert plot._master().viewRange()[0] == pytest.approx([240, 360], abs=1)
    left, right = track._range
    _drag(track, left, 270)
    assert plot._master().viewRange()[0] == pytest.approx([270, right], abs=1)
    left, right = track._range
    _drag(track, right, 420)
    assert plot._master().viewRange()[0] == pytest.approx([left, 420], abs=1)
    assert not plot._follow_x
    assert navigator._return.isEnabled()


def test_navigator_click_jumps_and_double_click_selects_entire_recording(plot):
    track = plot.navigator.track
    QTest.mouseClick(track, Qt.MouseButton.LeftButton, pos=_track_position(track, 465))
    QTest.qWait(QApplication.doubleClickInterval() + 80)
    assert plot._master().viewRange()[0] == pytest.approx([405, 525], abs=1)

    blank = _track_position(track, 80)
    QTest.mouseClick(track, Qt.MouseButton.LeftButton, pos=blank)
    QTest.mouseDClick(track, Qt.MouseButton.LeftButton, pos=blank)
    QTest.mouseRelease(track, Qt.MouseButton.LeftButton, pos=blank)
    QTest.qWait(QApplication.doubleClickInterval() + 80)
    assert plot._master().viewRange()[0] == [0, 600]
    assert track._range == (0, 600)


@pytest.mark.parametrize("layout", [0, 1])
def test_shift_wheel_pans_and_plain_wheel_still_zooms(plot, layout):
    plot.layout_box.setCurrentIndex(layout)
    QApplication.processEvents()
    viewport = plot.canvas.viewport()
    host = plot._views[-1]
    point = plot.canvas.mapFromScene(host.sceneBoundingRect().center())

    def wheel(modifiers):
        event = QWheelEvent(
            QPointF(point), QPointF(viewport.mapToGlobal(point)), QPoint(), QPoint(0, -120),
            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(viewport, event)

    wheel(Qt.KeyboardModifier.ShiftModifier)
    assert plot._master().viewRange()[0] == pytest.approx([144, 264])
    assert plot.navigator.track._range == pytest.approx((144, 264))
    wheel(Qt.KeyboardModifier.NoModifier)
    low, high = plot._master().viewRange()[0]
    assert high - low == pytest.approx(120 / 0.85)


def test_plot_and_navigator_show_their_own_help(plot):
    assert not plot.canvas.viewport().toolTip()
    assert not plot.navigator.track.toolTip()
    for widget, expected in ((plot.help_icon, "Shift + 滚轮"), (plot.navigator.help_icon, "双击空白处")):
        pos = widget.rect().center()
        event = QHelpEvent(QEvent.Type.ToolTip, pos, widget.mapToGlobal(pos))
        QApplication.sendEvent(widget, event)
        assert expected in QToolTip.text()
        QToolTip.hideText()


def test_navigator_browses_paused_samples_and_returns_to_live(plot):
    button = plot.navigator._return
    width = button.width()
    assert button.text() == "返回实时"
    plot.hold_button.click()
    plot.add_sample(Sample(620, 5, 1, 5, 19, 25, False, True))
    plot._navigate_x(550, 620)
    plot._on_frame()
    assert plot.navigator.track._bounds == (0, 600)
    assert plot.curves["voltage_v"].xData[-1] == 600
    button.click()
    QApplication.processEvents()
    assert plot.navigator.track._bounds == (0, 620)
    assert plot._master().viewRange()[0] == [550, 620]
    assert not plot._hold
    assert plot._follow_x
    assert button.text() == "实时跟随"
    assert button.property("following") is True
    assert not button.isEnabled()
    assert button.width() == width

    plot._navigate_x(100, 130)
    assert button.text() == "返回实时"
    assert button.isEnabled()


def test_navigator_tracks_csv_extent_and_returns_to_live_recording(plot, tmp_path, monkeypatch):
    path = tmp_path / "recording.csv"
    path.write_text("时间,输出电压,输出电流\n100,5,1\n300,6,2\nnan,0,0\n620,7,3\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    plot.open_file()
    deadline = time.monotonic() + 5
    while plot._tasks.busy and time.monotonic() < deadline:
        QTest.qWait(20)
    assert plot.navigator.track._bounds == (100, 620)
    assert plot.navigator.track._range == (100, 620)
    assert plot.navigator._return.text() == "跳至末尾"
    saved = tmp_path / "converted.pslog"
    dialogs = []

    def choose_output(dialog):
        dialogs.append(dialog.path.text())
        dialog.path.setText(str(saved))
        dialog.accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.panels.plot_panel.ExportDialog.exec", choose_output)
    plot.save_file()
    deadline = time.monotonic() + 5
    while plot._tasks.busy and time.monotonic() < deadline:
        QTest.qWait(20)
    assert plot._saved_history_path == saved and saved.is_file()
    plot.save_file()
    assert len(dialogs) == 1 and Path(dialogs[0]).name.startswith("PowerStudio-") and dialogs[0].endswith(".pslog")
    plot._navigate_x(100, 200)
    plot.navigator._return.click()
    assert plot.navigator.track._range == (520, 620)
    plot._cursor_xs = [278, 500]
    plot._refresh_cursor_lines()
    deadline = time.monotonic() + 5
    while plot._tasks.busy and time.monotonic() < deadline:
        QTest.qWait(20)
    assert plot._cursor_xs == [300, 620]
    assert plot._curve_at("voltage_v", 300) == (300, 6)

    plot.show_live()
    assert plot.navigator.track._bounds == (0, 600)
    assert plot.navigator.track._range == pytest.approx((480, 600))


@pytest.mark.parametrize("suffix", [".csv", ".pslog"])
def test_live_export_uses_dialog_time_range_and_channels(plot, tmp_path, monkeypatch, suffix):
    target = tmp_path / f"subset{suffix}"

    def choose_output(dialog):
        dialog.path.setText(str(target))
        dialog.custom.setChecked(True)
        dialog.start.set_value(20_500_000)
        dialog.end.set_value(24_000_000)
        for key, (check, _color) in dialog.checks.items():
            check.setChecked(key == "voltage_v")
        dialog.accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.panels.plot_panel.ExportDialog.exec", choose_output)
    if suffix == ".csv":
        plot.export_data()
    else:
        plot.save_record()
    deadline = time.monotonic() + 5
    while plot._tasks.busy and time.monotonic() < deadline:
        QTest.qWait(20)
    assert plot._count == 601
    if suffix == ".csv":
        with target.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert [int(row["timestamp_us"]) for row in rows] == [stamp * records.US for stamp in range(21, 25)]
        assert "current_out_A" not in rows[0] and "voltage_out_V" in rows[0]
    else:
        info = records.open_record(target)
        assert (info.count, info.first, info.last) == (4, 21_000_000, 24_000_000)
        assert records.query_cursors(info, (22,))[0][1]["current_a"] is None


def test_active_recording_export_loads_waveform_while_dialog_is_open(plot, tmp_path, monkeypatch):
    recording = tmp_path / "active.pslog"
    target = tmp_path / "active-export.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(recording), ""))
    plot.start_recording()
    session = plot._recording
    assert session is not None
    for stamp in range(4):
        sample = Sample(stamp, 5 + stamp, 1, 5 + stamp, 19, 25, False, True)
        plot.record_sample(sample, session.start + stamp)

    deadline = time.monotonic() + 10
    interact = QTimer(interval=20)

    def export_when_ready():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, ExportDialog) and dialog.preview._paths:
            dialog.path.setText(str(target))
            dialog.custom.setChecked(True)
            dialog.start.set_value(1_000_000)
            dialog.end.set_value(2_000_000)
            dialog.accept()
            interact.stop()
        elif dialog is not None and time.monotonic() >= deadline:
            dialog.reject()

    try:
        interact.timeout.connect(export_when_ready)
        interact.start()
        plot.export_data()
        while not target.is_file() and time.monotonic() < deadline:
            QTest.qWait(20)
        assert target.is_file()
        with target.open(encoding="utf-8-sig", newline="") as handle:
            assert [int(row["timestamp_us"]) for row in csv.DictReader(handle)] == [1_000_000, 2_000_000]
        assert not session.stopping
    finally:
        interact.stop()
        plot.stop_recording()
        while not session.done and time.monotonic() < deadline + 5:
            QTest.qWait(20)
        plot._poll_recording()
