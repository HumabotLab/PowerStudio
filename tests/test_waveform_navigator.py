import math
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QHelpEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QToolTip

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
    for widget, expected in ((plot.canvas.viewport(), "Shift + 滚轮"), (plot.navigator.track, "双击空白处")):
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
    assert plot._master().viewRange()[0] == [590, 620]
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
    plot.load_csv()
    assert plot.navigator.track._bounds == (100, 620)
    assert plot.navigator.track._range == (100, 620)

    plot.navigator._return.click()
    assert plot.navigator.track._bounds == (0, 600)
    assert plot.navigator.track._range == pytest.approx((570, 600))
